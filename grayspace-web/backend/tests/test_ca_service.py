"""services/ca_service.py: what it asks a CA, over SSH, and routers/ca.py's certificate list.

GraySpace is the admin of each CA's web app (ansible/templates/ca-web-ui.py.j2), which has its
own accounts: it lists, issues and revokes with the app's admin token, read on the CA itself.

Run from grayspace-web/backend: python -m unittest discover -s tests -t .
"""

import json
import shlex
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import ca as ca_router
from services import ca_service, request_user

TOKEN = '-H "X-GraySpace-CA-Token: $(cat /etc/step-ca/web-ui/admin.token 2>/dev/null)"'


class OnTheCa(unittest.IsolatedAsyncioTestCase):
    async def ask(self, method, *args, returns=(0, "", ""), **kwargs):
        """Call a ca_service method: (its result, the command it ran on the CA)."""
        run = AsyncMock(return_value=returns)
        with patch.object(ca_service.ssh_client, "execute_command", run), \
             patch.object(ca_service.CAService, "_get_management_ip", return_value="10.0.0.9"), \
             patch.object(ca_service.CAService, "_get_deployed_ca_hostnames", return_value=["ca-graytrust"]):
            result = await getattr(ca_service.ca_service, method)(*args, **kwargs)
        self.assertEqual(run.await_args.args[0], "10.0.0.9")
        return result, run.await_args.args[1]


class Token(OnTheCa):
    async def test_the_token_is_read_on_the_ca_and_never_sent_there(self):
        commands = [(await self.ask("get_certificates", "ca-graytrust", returns=(0, '{"certificates": []}', "")))[1],
                    (await self.ask("issue_certificate", "a.example", "ca-graytrust", returns=(0, '{"success": false}', "")))[1],
                    (await self.ask("revoke_certificate", "ca-graytrust", "42", returns=(0, '{"success": true}', "")))[1]]
        for cmd in commands:
            # The CA's shell reads the file: the command has its path, and plain HTTP stays on the host
            self.assertIn(TOKEN, cmd)
            self.assertIn(" http://localhost/api/", cmd)
            self.assertNotIn("https://localhost:8443", cmd)


class List(OnTheCa):
    async def test_lists_every_certificate_with_its_owner(self):
        certs = [{"serial": "7", "subject": "www.alice.example", "names": ["www.alice.example"], "not_before": "a", "not_after": "b",
                  "status": "revoked", "revoked_at": "2026-12-18T10:00:00Z", "owner": "alice", "note": None},
                 {"serial": "6", "subject": "www.meridian-bank.com", "names": ["www.meridian-bank.com"], "not_before": "a", "not_after": "b",
                  "status": "active", "revoked_at": None, "owner": "grayspace", "note": "enclave mb"}]
        result, cmd = await self.ask("get_certificates", "ca-graytrust", returns=(0, json.dumps({"certificates": certs}), ""))
        self.assertEqual(result, certs)
        self.assertTrue(cmd.startswith(f"curl -s {TOKEN} http://localhost/api/certificates"))

    async def test_a_ca_whose_app_has_no_accounts_yet_lists_without_owners(self):
        old = [{"serial": "1F", "subject": "old.example", "not_before": "a", "not_after": "b", "status": "active"}]
        result, _ = await self.ask("get_certificates", "ca-graytrust", returns=(0, json.dumps({"certificates": old}), ""))
        self.assertEqual(result, [{**old[0], "owner": None, "note": None}])

    async def test_a_refusal_or_no_answer_is_an_empty_list(self):
        for stdout in ('{"success": false, "error": "Wrong admin token"}', "", "<html>502</html>"):
            with self.assertLogs(ca_service.logger, "WARNING"):
                result, _ = await self.ask("get_certificates", "ca-graytrust", returns=(0, stdout, ""))
            self.assertEqual(result, [])


    async def test_a_ca_that_cant_be_reached_raises(self):
        with patch.object(ca_service.ssh_client, "execute_command", AsyncMock(side_effect=OSError("No route to host"))), \
             patch.object(ca_service.CAService, "_get_management_ip", return_value="10.0.0.9"):
            with self.assertRaises(OSError):
                await ca_service.ca_service.get_certificates("ca-graytrust")
        with patch.object(ca_service.CAService, "_get_management_ip", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "management IP"):
                await ca_service.ca_service.get_certificates("ca-graytrust")


class Issue(OnTheCa):
    ISSUED = (0, json.dumps({"success": True, "certificate": "CERT", "private_key": "KEY", "owner": "grayspace"}), "")

    def body(self, cmd):
        """The JSON curl posts, as the CA's shell passes it."""
        words = shlex.split(cmd.replace(TOKEN, ""))
        return json.loads(words[words.index("-d") + 1])

    async def test_issues_as_grayspace_with_a_note(self):
        result, cmd = await self.ask("issue_certificate", "www.meridian-bank.com", "ca-graytrust", sans=["www.meridian-bank.com"],
                                     not_after="720h", note="enclave mb", returns=self.ISSUED)
        self.assertEqual((result["success"], result["certificate"], result["private_key"], result["ca_hostname"]), (True, "CERT", "KEY", "ca-graytrust"))
        self.assertTrue(cmd.startswith(f"curl -s -X POST http://localhost/api/issue {TOKEN} -H 'Content-Type: application/json' -d '"))
        self.assertEqual(self.body(cmd), {"domain": "www.meridian-bank.com", "owner": "grayspace", "sans": ["www.meridian-bank.com"],
                                          "not_after": "720h", "note": "enclave mb"})

    async def test_issues_for_an_account_and_quotes_for_the_shell(self):
        _, cmd = await self.ask("issue_certificate", "a.example", "ca-graytrust", owner="alice", note="it's alice's; $(reboot)", returns=self.ISSUED)
        self.assertEqual(self.body(cmd), {"domain": "a.example", "owner": "alice", "note": "it's alice's; $(reboot)"})

    async def test_the_apps_refusal_is_the_message(self):
        result, _ = await self.ask("issue_certificate", "a.example", "ca-graytrust", owner="mallory",
                                   returns=(0, '{"success": false, "error": "No account named \'mallory\'"}', ""))
        self.assertEqual((result["success"], result["message"]), (False, "No account named 'mallory'"))


class Revoke(OnTheCa):
    async def revoke(self, returns=(0, '{"success": true, "message": "Certificate 42 revoked"}', ""), reason=None):
        return await self.ask("revoke_certificate", "ca-graytrust", "42", reason, returns=returns)

    async def test_revokes_through_the_app_so_there_is_one_list(self):
        result, cmd = await self.revoke(reason="superseded")
        self.assertEqual(result, {"success": True, "message": "Certificate 42 revoked on ca-graytrust"})
        app = cmd[:cmd.index("; else ")]
        self.assertTrue(app.startswith("if [ -r /etc/step-ca/web-ui/admin.token ]; then curl -s --fail-with-body -X POST http://localhost/api/revoke "))
        self.assertIn(TOKEN, app)
        self.assertIn("""-d '{"serial": "42", "reason": "superseded"}'""", app)
        self.assertNotIn("step ", app)

    async def test_a_ca_whose_app_has_no_accounts_yet_is_asked_with_a_revocation_token(self):
        # step ca revoke has no provisioner or password flags (step 0.28): it takes a token
        result, cmd = await self.revoke(returns=(0, "Certificate with Serial Number 42 has been revoked.", ""))
        self.assertTrue(result["success"])
        step = cmd[cmd.index("; else "):]
        self.assertTrue(step.endswith("; fi"))
        self.assertIn("step ca token '42' --revoke --provisioner admin --password-file /etc/step-ca/secrets/password.txt", step)
        self.assertIn("step ca revoke '42' --token \"$token\"", step)
        self.assertNotIn("--provisioner-password-file", cmd)

    async def test_failure_reports_the_output(self):
        result, _ = await self.revoke(returns=(1, "certificate not found", ""))
        self.assertFalse(result["success"])
        self.assertIn("certificate not found", result["message"])

    async def test_the_apps_refusal_is_reported(self):
        # curl --fail-with-body: the app's JSON and exit code 22
        result, _ = await self.revoke(returns=(22, '{"success": false, "error": "connection refused"}', ""))
        self.assertEqual(result, {"success": False, "message": "Revocation failed: connection refused"})
        result, _ = await self.revoke(returns=(22, "<html>Internal Server Error</html>", ""))
        self.assertFalse(result["success"])
        result, _ = await self.revoke(returns=(7, "", ""))
        self.assertEqual(result, {"success": False, "message": "Revocation failed: no answer from ca-graytrust's web UI"})

    async def test_a_serial_or_reason_cant_leave_its_quotes(self):
        _, cmd = await self.ask("revoke_certificate", "ca-graytrust", "42'; reboot; '", "it's old", returns=(0, '{"success": true}', ""))
        self.assertIn("step ca token '42'\\''; reboot; '\\''' --revoke", cmd)
        self.assertIn("--reason 'it'\\''s old'", cmd)
        self.assertIn("""-d '{"serial": "42'\\''; reboot; '\\''", "reason": "it'\\''s old"}'""", cmd)


class Routes(unittest.TestCase):
    """GET /api/v1/ca/{hostname}/certificates and the issue route (the web UI's CA view)."""

    def setUp(self):
        app = FastAPI()
        app.add_middleware(request_user.RequestUserMiddleware)
        app.include_router(ca_router.router)
        self.client = TestClient(app)
        servers = patch.object(ca_router.topology_service, "get_ca_servers", return_value=[{"hostname": "ca-graytrust", "deployed": True}])
        servers.start()
        self.addCleanup(servers.stop)

    def test_the_list_has_each_certificates_owner(self):
        certs = [{"serial": "7", "subject": "www.alice.example", "names": ["www.alice.example"], "not_before": "a", "not_after": "b",
                  "status": "revoked", "revoked_at": "2026-12-18T10:00:00Z", "owner": "alice", "note": None},
                 {"serial": "1F", "subject": "old.example", "not_before": "a", "not_after": "b", "status": "active", "owner": None, "note": None}]
        with patch.object(ca_router.ca_service, "get_certificates", AsyncMock(return_value=certs)):
            r = self.client.get("/api/v1/ca/ca-graytrust/certificates")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"hostname": "ca-graytrust", "certificates": [
            certs[0], {**certs[1], "names": [], "revoked_at": None}]})

    def test_issuing_in_the_ca_view_notes_who_asked(self):
        issue = AsyncMock(return_value={"success": True, "message": "issued", "certificate": "", "private_key": "KEY", "ca_hostname": "ca-graytrust"})
        with patch.object(ca_router.ca_service, "issue_certificate", issue), patch("services.mutation_tracker.mutation_tracker") as tracker:
            r = self.client.post("/api/v1/ca/certificates/issue", json={"domain": "a.example", "ca_hostname": "ca-graytrust"},
                                 headers={"X-Grayspace-User": "uma"})
        self.assertEqual(r.status_code, 200)
        issue.assert_awaited_once_with("a.example", "ca-graytrust", note="by uma")
        tracker.add_certificate_issued.assert_called_once()


if __name__ == "__main__":
    unittest.main()
