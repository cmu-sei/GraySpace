"""ansible/templates/ca-web-ui.py.j2: a CA's web app, rendered from its template and driven with
Flask's test client. The step CLI and openssl are stand-ins: nothing here asks a CA.

Run from the repository root: python -m unittest discover -s tests -t .
Needs Flask and jinja2 (requirements.txt); skipped without them.
"""

import contextlib
import http.client
import importlib.util
import json
import logging
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = "templates/ca-web-ui.py.j2"
SERVICE_IP = "63.140.38.10"
CERT_TIME = "%b %d %H:%M:%S %Y GMT"


def load(directory: Path):
    """The app as the CA play deploys it, keeping its files under `directory` instead of /etc/step-ca."""
    try:
        import flask  # noqa: F401
        import jinja2
    except ImportError as e:
        raise unittest.SkipTest(f"the CA web app's tests need Flask and jinja2 (pip install -r requirements.txt): {e}")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "ansible")), keep_trailing_newline=True,
                             undefined=jinja2.StrictUndefined)
    source = env.get_template(TEMPLATE).render(ca_name="GrayTrust", service_ip=SERVICE_IP, inventory_hostname="ca-graytrust")
    steppath = 'STEPPATH = "/etc/step-ca"'
    if source.count(steppath) != 1:
        raise AssertionError(f"{TEMPLATE} no longer has the line {steppath}")
    path = directory / "ca_web_ui.py"
    path.write_text(source.replace(steppath, f"STEPPATH = {str(directory)!r}"))
    spec = importlib.util.spec_from_file_location(f"ca_web_ui_{directory.name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.log.addHandler(logging.NullHandler())  # what it logs isn't the tests' output
    return module


def done(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class FakeStep:
    """Stands in for subprocess.run: `step ca certificate|token|revoke` and `openssl x509`."""

    def __init__(self):
        self.calls = []
        self.revoked = set()
        self.number = 0x1A00
        self.refuse_validity = False
        self.down = False

    def of(self, *command):
        return [c for c in self.calls if c[:len(command)] == list(command)]

    def __call__(self, args, **kwargs):
        args = list(args)
        self.calls.append(args)
        if args[:2] == ["openssl", "x509"]:
            text = Path(args[args.index("-in") + 1]).read_text()
            return done(stdout="".join(f"{line}\n" for line in text.splitlines() if "=" in line))
        if self.down:
            return done(1, stderr="connection refused")
        if args[:3] == ["step", "ca", "certificate"]:
            hours = int(args[args.index("--not-after") + 1].rstrip("h")) if "--not-after" in args else 24
            if self.refuse_validity and "--not-after" in args:
                return done(1, stderr="requested duration is more than the authorized maximum")
            self.number += 1
            start = time.time()
            Path(args[4]).write_text(
                f"-----BEGIN CERTIFICATE-----\nserial={self.number:X}\n"
                f"notBefore={time.strftime(CERT_TIME, time.gmtime(start))}\n"
                f"notAfter={time.strftime(CERT_TIME, time.gmtime(start + hours * 3600))}\n-----END CERTIFICATE-----\n")
            Path(args[5]).write_text("-----BEGIN EC PRIVATE KEY-----\nsecret\n-----END EC PRIVATE KEY-----\n")
            return done()
        if args[:3] == ["step", "ca", "token"]:
            return done(stdout=f"token-for-{args[3]}\n", stderr="Provisioner: admin (JWK)")
        if args[:3] == ["step", "ca", "revoke"]:
            serial = args[3]
            if args[args.index("--token") + 1] != f"token-for-{serial}":
                return done(1, stderr="the token is not for this serial")
            if serial in self.revoked:
                return done(1, stderr=f"certificate with serial number '{serial}' is already revoked")
            self.revoked.add(serial)
            return done(stdout=f"Certificate with Serial Number {serial} has been revoked.")
        raise AssertionError(f"unexpected command {args}")


class Browser:
    """A browser on the simulated internet: HTTPS, its own cookies, and the page's header on
    what it posts."""

    def __init__(self, module, address="198.51.100.7", base="https://63.140.38.10:8443"):
        self.client = module.app.test_client()
        self.where = {"base_url": base, "environ_base": {"REMOTE_ADDR": address}}

    def get(self, path, headers=None):
        return self.client.get(path, headers=headers or {}, **self.where)

    def post(self, path, body=None, header=True, headers=None):
        sent = {"X-Requested-With": "ca-web-ui"} if header else {}
        return self.client.post(path, json=body or {}, headers={**sent, **(headers or {})}, **self.where)

    def register(self, name, password="correct horse"):
        return self.post("/api/register", {"username": name, "password": password})

    def issue(self, domain, **more):
        return self.post("/api/issue", {"domain": domain, **more})

    def certificates(self):
        return self.get("/api/certificates").get_json()["certificates"]


class AppCase(unittest.TestCase):
    legacy = None

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="ca-web-ui-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "certs").mkdir()
        (self.dir / "certs" / "root_ca.crt").write_text("-----BEGIN CERTIFICATE-----\nroot\n-----END CERTIFICATE-----\n")
        if self.legacy is not None:
            (self.dir / "issued_certs.json").write_text(self.legacy if isinstance(self.legacy, str) else json.dumps(self.legacy))
        self.app = load(self.dir)
        self.step = FakeStep()
        patcher = mock.patch.object(self.app.subprocess, "run", self.step)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.setup()

    def browser(self, address="198.51.100.7"):
        return Browser(self.app, address)

    def grayspace(self, token=None):
        """GraySpace's requests: curl on the CA itself, over plain HTTP, with the token of the file."""
        token = token if token is not None else (self.dir / "web-ui" / "admin.token").read_text().strip()
        admin = Browser(self.app, "127.0.0.1", "http://localhost")
        get, post = admin.get, admin.post
        admin.get = lambda path: get(path, headers={"X-GraySpace-CA-Token": token})
        admin.post = lambda path, body=None: post(path, body, header=False, headers={"X-GraySpace-CA-Token": token})
        return admin


class Accounts(AppCase):
    def test_register_sign_in_issue_and_list(self):
        alice = self.browser()
        self.assertEqual(alice.get("/api/session").status_code, 401)
        r = alice.register("Alice")
        self.assertEqual((r.status_code, r.get_json()["user"]), (201, "alice"))
        self.assertEqual(alice.get("/api/session").get_json(), {"user": "alice", "admin": False})

        issued = alice.issue("www.example.com").get_json()
        self.assertTrue(issued["success"])
        self.assertIn("BEGIN CERTIFICATE", issued["certificate"])
        self.assertIn("PRIVATE KEY", issued["private_key"])
        self.assertEqual((issued["owner"], issued["serial"]), ("alice", str(0x1A01)))
        # Still the one admin provisioner: the owner is the app's record
        command = self.step.of("step", "ca", "certificate")[0]
        self.assertEqual(command[command.index("--provisioner") + 1], "admin")
        self.assertEqual(alice.certificates(), [{
            "serial": "6657", "subject": "www.example.com", "names": ["www.example.com"], "status": "active", "revoked_at": None,
            "owner": "alice", "note": None, "not_before": mock.ANY, "not_after": mock.ANY}])

        self.assertEqual(alice.post("/api/logout").status_code, 200)
        self.assertEqual(alice.get("/api/certificates").status_code, 401)
        self.assertEqual(alice.post("/api/login", {"username": "alice", "password": "wrong horse"}).status_code, 401)
        self.assertEqual(alice.post("/api/login", {"username": "nobody", "password": "correct horse"}).status_code, 401)
        self.assertEqual(alice.post("/api/login", {"username": "alice", "password": "correct horse"}).status_code, 200)
        self.assertEqual(len(alice.certificates()), 1)

    def test_names_and_passwords(self):
        b = self.browser()
        for name in ("ab", "1abc", "a b", "a" * 33, "al/ice", "", "grayspace", "admin", "root"):
            self.assertIn(b.register(name).status_code, (400,), name)
        self.assertEqual(b.register("carol", "short").status_code, 400)
        self.assertEqual(b.register("carol", "x" * 257).status_code, 400)
        self.assertEqual(b.post("/api/register", {"username": "carol", "password": 12345678}).status_code, 400)
        self.assertEqual(b.register("carol").status_code, 201)
        self.assertEqual(self.browser().register("carol", "another password").status_code, 409)
        self.assertEqual(self.browser().register("CAROL", "another password").status_code, 409)

    def test_a_name_cant_be_a_flag_for_step(self):
        alice = self.browser()
        alice.register("alice")
        for name in ("--offline", "-x.example", "*.-x", ".example.com", "a b.example", "a" * 254):
            self.assertEqual(alice.issue(name).status_code, 400, name)
            self.assertEqual(alice.issue("www.example.com", sans=["www.example.com", name]).status_code, 400, name)
        self.assertEqual(alice.issue("www.example.com", sans=["x.example"] * 101).status_code, 400)
        self.assertEqual(alice.issue("www.example.com", sans="www.example.com").status_code, 400)
        self.assertEqual(self.step.of("step", "ca", "certificate"), [])
        for name in ("www.example.com", "*.example.com", "_dmarc.example.com", "10.1.2.3"):
            self.assertEqual(alice.issue(name).status_code, 200, name)

    def test_passwords_are_stored_as_salted_scrypt(self):
        self.browser().register("alice", "the same password")
        self.browser().register("bob", "the same password")
        with contextlib.closing(sqlite3.connect(self.dir / "web-ui" / "ca-web-ui.db")) as db:
            stored = dict(db.execute("SELECT name, password FROM users"))
        for value in stored.values():
            self.assertRegex(value, r"^scrypt\$16384\$8\$1\$[0-9a-f]{32}\$[0-9a-f]{64}$")
            self.assertNotIn("the same password", value)
        self.assertNotEqual(stored["alice"], stored["bob"])
        self.assertTrue(self.app.check_password("the same password", stored["alice"]))
        self.assertFalse(self.app.check_password("the same passwore", stored["alice"]))
        self.assertFalse(self.app.check_password("the same password", "not a hash"))

    def test_changing_the_password_ends_the_other_sessions(self):
        here, there = self.browser(), self.browser("198.51.100.8")
        here.register("alice", "first password")
        self.assertEqual(there.post("/api/login", {"username": "alice", "password": "first password"}).status_code, 200)
        wrong = here.post("/api/password", {"current_password": "not this", "new_password": "second password"})
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(here.post("/api/password", {"current_password": "first password", "new_password": "short"}).status_code, 400)
        self.assertEqual(here.post("/api/password", {"current_password": "first password", "new_password": "second password"}).status_code, 200)
        self.assertEqual(here.get("/api/session").get_json()["user"], "alice")
        self.assertEqual(there.get("/api/session").status_code, 401)
        self.assertEqual(there.post("/api/login", {"username": "alice", "password": "first password"}).status_code, 401)
        self.assertEqual(there.post("/api/login", {"username": "alice", "password": "second password"}).status_code, 200)

    def test_secrets_are_roots_alone(self):
        web = self.dir / "web-ui"
        self.assertEqual(stat.S_IMODE(web.stat().st_mode), 0o700)
        for name in ("session.key", "admin.token", "ca-web-ui.db"):
            self.assertEqual(stat.S_IMODE((web / name).stat().st_mode), 0o600, name)
        key, token = (web / "session.key").read_text(), (web / "admin.token").read_text()
        self.assertGreaterEqual(len(token.strip()), 40)
        self.assertNotEqual(key, token)
        # A restart keeps both: sessions and GraySpace's token survive it
        self.app.setup()
        self.assertEqual(((web / "session.key").read_text(), (web / "admin.token").read_text()), (key, token))

    def test_session_cookie(self):
        r = self.browser().register("alice")
        cookie = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Lax", "Secure"):
            self.assertIn(flag, cookie)
        self.assertNotIn("alice", cookie.split(";")[0].replace("YWxpY2U", ""))  # signed, and not a readable name
        # This host's own plain HTTP gets a cookie it can send back
        local = Browser(self.app, "127.0.0.1", "http://localhost")
        plain = local.post("/api/login", {"username": "alice", "password": "correct horse"}).headers["Set-Cookie"]
        self.assertIn("HttpOnly", plain)
        self.assertNotIn("Secure", plain)
        # A cookie signed with another key is nobody's
        forged = self.browser()
        forged.client.set_cookie("session", "eyJ1c2VyIjoiYWxpY2UiLCJlcG9jaCI6MH0.aaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbb", domain=SERVICE_IP)
        self.assertEqual(forged.get("/api/certificates").status_code, 401)


class Ownership(AppCase):
    def test_a_second_user_sees_and_revokes_nothing_of_the_first(self):
        alice, bob = self.browser(), self.browser("198.51.100.9")
        alice.register("alice")
        bob.register("bob")
        serial = alice.issue("alice.example").get_json()["serial"]
        self.assertEqual(bob.certificates(), [])
        r = bob.post("/api/revoke", {"serial": serial})
        self.assertEqual(r.status_code, 404)  # as for one that doesn't exist
        self.assertEqual(r.get_json(), bob.post("/api/revoke", {"serial": "123456789"}).get_json())
        self.assertEqual(self.step.of("step", "ca", "revoke"), [])
        self.assertEqual(alice.certificates()[0]["status"], "active")
        # An owner bob names for himself is ignored
        self.assertEqual(bob.issue("bob.example", owner="alice", note="mine").get_json()["owner"], "bob")
        self.assertEqual([c["subject"] for c in alice.certificates()], ["alice.example"])
        self.assertEqual([(c["subject"], c["note"]) for c in bob.certificates()], [("bob.example", None)])

    def test_revoke_is_steps_with_a_revocation_token(self):
        alice = self.browser()
        alice.register("alice")
        serial = alice.issue("alice.example").get_json()["serial"]
        r = alice.post("/api/revoke", {"serial": serial})
        self.assertEqual((r.status_code, r.get_json()["success"]), (200, True))
        token, revoke = self.step.of("step", "ca", "token")[0], self.step.of("step", "ca", "revoke")[0]
        self.assertEqual(token[3:9], [serial, "--revoke", "--provisioner", "admin", "--password-file", f"{self.dir}/secrets/password.txt"])
        self.assertEqual(revoke[3:6], [serial, "--token", f"token-for-{serial}"])
        # step ca revoke has no provisioner or password flags
        self.assertFalse({"--provisioner", "--provisioner-password-file", "--password-file"} & set(revoke))
        listed = alice.certificates()[0]
        self.assertEqual(listed["status"], "revoked")
        self.assertRegex(listed["revoked_at"], r"^\d{4}-\d\d-\d\dT")
        # Again: nothing more to do, and step isn't asked
        self.assertEqual(alice.post("/api/revoke", {"serial": serial}).status_code, 200)
        self.assertEqual(len(self.step.of("step", "ca", "revoke")), 1)

    def test_revoke_accepts_the_hexadecimal_serial_and_reports_failure(self):
        alice = self.browser()
        alice.register("alice")
        first = alice.issue("one.example").get_json()["serial"]
        second = alice.issue("two.example").get_json()["serial"]
        self.assertEqual(alice.post("/api/revoke", {"serial": f"0x{int(first):X}", "reason": "mine"}).status_code, 200)
        self.assertEqual(self.step.revoked, {first})
        self.assertNotIn("--reason", self.step.of("step", "ca", "revoke")[0])  # a user gives none
        self.assertEqual(alice.post("/api/revoke", {"serial": "12; rm -rf /"}).status_code, 400)
        self.assertEqual(alice.post("/api/revoke", {}).status_code, 400)
        self.step.down = True
        r = alice.post("/api/revoke", {"serial": second})
        self.assertEqual((r.status_code, r.get_json()["error"]), (500, "connection refused"))
        self.assertEqual({c["subject"]: c["status"] for c in alice.certificates()}, {"one.example": "revoked", "two.example": "active"})
        # Revoked at step-ca behind the app's back: the list catches up
        self.step.down = False
        self.step.revoked.add(second)
        self.assertEqual(alice.post("/api/revoke", {"serial": second}).status_code, 200)
        self.assertEqual(alice.certificates()[0]["status"], "revoked")

    def test_issue_validates_as_before_and_reports_steps_error(self):
        alice = self.browser()
        alice.register("alice")
        self.assertEqual(alice.issue("").status_code, 400)
        self.assertEqual(alice.issue("bad name.example").status_code, 400)
        self.assertEqual(alice.issue("a.example", not_after="forever").status_code, 400)
        ok = alice.issue("a.example", sans=["a.example", "*.a.example"], not_after="720h")
        self.assertEqual(ok.status_code, 200)
        command = self.step.of("step", "ca", "certificate")[0]
        self.assertEqual(command[command.index("--not-after") + 1], "720h")
        self.assertEqual([command[i + 1] for i, a in enumerate(command) if a == "--san"], ["a.example", "a.example", "*.a.example"])
        self.assertEqual(alice.certificates()[0]["names"], ["a.example", "*.a.example"])
        self.step.down = True
        r = alice.issue("b.example")
        self.assertEqual((r.status_code, r.get_json()), (500, {"success": False, "error": "connection refused"}))
        self.assertEqual(len(alice.certificates()), 1)


class Refused(AppCase):
    def test_every_api_route_but_the_root_certificate_needs_a_session(self):
        b = self.browser()
        for path in ("/api/certificates", "/api/session", "/api/nothing-here"):
            self.assertEqual(b.get(path).status_code, 401, path)
        for path in ("/api/issue", "/api/revoke", "/api/logout", "/api/password", "/api/nothing-here"):
            r = b.post(path, {"domain": "x.example", "serial": "1"})
            self.assertEqual((r.status_code, r.get_json()["error"]), (401, "Sign in"), path)
        self.assertEqual(self.step.calls, [])
        root = b.get("/api/root")
        self.assertEqual((root.status_code, root.get_data(as_text=True)), (200, "-----BEGIN CERTIFICATE-----\nroot\n-----END CERTIFICATE-----\n"))
        # Every route the app has is either public or behind the gate
        public = {"/", "/api/root", "/api/register", "/api/login"}
        for rule in self.app.app.url_map.iter_rules():
            if rule.rule not in public and rule.endpoint != "static":
                method = "POST" if "POST" in rule.methods else "GET"
                r = b.post(rule.rule) if method == "POST" else b.get(rule.rule)
                self.assertEqual(r.status_code, 401, rule.rule)

    def test_the_page_says_what_revoking_does(self):
        page = self.browser().get("/")
        text = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn("GrayTrust Certificate Authority", text)
        self.assertIn("Revoking a certificate stops this CA from renewing it. It does not stop the certificate from working", text)
        self.assertIn("'X-Requested-With': 'ca-web-ui'", text)  # what its requests carry
        self.assertEqual(page.headers["X-Frame-Options"], "DENY")

    def test_a_post_needs_the_pages_header(self):
        b = self.browser()
        for path, body in (("/api/register", {"username": "alice", "password": "correct horse"}),
                           ("/api/login", {"username": "alice", "password": "correct horse"})):
            self.assertEqual(b.post(path, body, header=False).status_code, 403, path)
        b.register("alice")
        for path in ("/api/issue", "/api/revoke", "/api/logout", "/api/password"):
            self.assertEqual(b.post(path, {"domain": "x.example", "serial": "1"}, header=False).status_code, 403, path)
        self.assertEqual(self.step.calls, [])
        self.assertEqual(b.get("/api/session").get_json()["user"], "alice")  # still signed in
        # A form post (what another site's page can send without the header) is no JSON either
        form = b.client.post("/api/issue", data={"domain": "x.example"}, headers={"X-Requested-With": "x"}, **b.where)
        self.assertEqual(form.status_code, 400)

    def test_failed_sign_ins_are_throttled_per_address(self):
        self.app.FAILURES = self.app.Throttle(3, 300)
        b = self.browser()
        b.register("alice")
        b.post("/api/logout")
        for _ in range(3):
            self.assertEqual(b.post("/api/login", {"username": "alice", "password": "wrong horse"}).status_code, 401)
        r = b.post("/api/login", {"username": "alice", "password": "correct horse"})
        self.assertEqual(r.status_code, 429)
        self.assertGreater(int(r.headers["Retry-After"]), 0)
        elsewhere = self.browser("198.51.100.200")
        self.assertEqual(elsewhere.post("/api/login", {"username": "alice", "password": "correct horse"}).status_code, 200)
        # It ends with the window
        with mock.patch.object(self.app.time, "monotonic", return_value=time.monotonic() + 301):
            self.assertEqual(b.post("/api/login", {"username": "alice", "password": "correct horse"}).status_code, 200)

    def test_registrations_are_throttled_per_address(self):
        self.app.REGISTRATIONS = self.app.Throttle(2, 3600)
        b = self.browser()
        self.assertEqual(b.register("alice").status_code, 201)
        self.assertEqual(b.register("alice").status_code, 409)  # counts too
        self.assertEqual(b.register("bob").status_code, 429)
        self.assertEqual(self.browser("198.51.100.200").register("bob").status_code, 201)

    def test_plain_http_redirects_everyone_but_this_host(self):
        far = Browser(self.app, "198.51.100.7", "http://63.140.38.10")
        r = far.get("/api/certificates?x=1")
        self.assertEqual((r.status_code, r.headers["Location"]), (308, "https://63.140.38.10:8443/api/certificates?x=1"))
        self.assertEqual(far.get("/").headers["Location"], "https://63.140.38.10:8443/")
        r = far.post("/api/login", {"username": "alice", "password": "correct horse"})
        self.assertEqual(r.status_code, 308)
        self.assertEqual(far.get("/api/root").status_code, 200)  # public, and what a client needs to trust the rest
        odd = far.client.get("/", headers={"Host": "evil.example/@x"}, environ_base={"REMOTE_ADDR": "198.51.100.7"})
        self.assertEqual(odd.headers["Location"], "https://63.140.38.10:8443/")
        near = Browser(self.app, "127.0.0.1", "http://localhost")
        self.assertEqual(near.get("/").status_code, 200)
        self.assertEqual(near.get("/api/certificates").status_code, 401)  # served, and still asked who it is


class Admin(AppCase):
    def test_the_token_sees_all_issues_for_an_owner_and_revokes_any(self):
        alice, bob, admin = self.browser(), self.browser("198.51.100.9"), self.grayspace()
        alice.register("alice")
        bob.register("bob")
        hers = alice.issue("alice.example").get_json()["serial"]
        bob.issue("bob.example")
        self.assertEqual(admin.get("/api/session").get_json(), {"user": None, "admin": True})

        ours = admin.post("/api/issue", {"domain": "www.meridian-bank.com", "sans": ["www.meridian-bank.com"], "not_after": "720h",
                                         "note": "enclave mb"}).get_json()
        self.assertEqual((ours["success"], ours["owner"]), (True, "grayspace"))
        for_alice = admin.post("/api/issue", {"domain": "gift.example", "owner": "alice"}).get_json()
        self.assertEqual(for_alice["owner"], "alice")
        unknown = admin.post("/api/issue", {"domain": "x.example", "owner": "mallory"})
        self.assertEqual(unknown.status_code, 400)  # an owner is an account, so no later account inherits it

        listed = admin.get("/api/certificates").get_json()["certificates"]
        self.assertEqual([(c["subject"], c["owner"], c["note"]) for c in listed], [
            ("gift.example", "alice", None), ("www.meridian-bank.com", "grayspace", "enclave mb"),
            ("bob.example", "bob", None), ("alice.example", "alice", None)])
        # GraySpace's are no account's
        self.assertEqual([c["subject"] for c in alice.certificates()], ["gift.example", "alice.example"])
        self.assertEqual([c["subject"] for c in bob.certificates()], ["bob.example"])

        r = admin.post("/api/revoke", {"serial": hers, "reason": "it's superseded\n"})
        self.assertEqual(r.status_code, 200)
        revoke = self.step.of("step", "ca", "revoke")[0]
        self.assertEqual(revoke[revoke.index("--reason") + 1], "it's superseded")
        self.assertEqual({c["subject"]: c["status"] for c in alice.certificates()}, {"gift.example": "active", "alice.example": "revoked"})
        # One the app never listed (issued with step on the host) is still GraySpace's to revoke
        self.assertEqual(admin.post("/api/revoke", {"serial": "424242"}).status_code, 200)
        self.assertIn("424242", self.step.revoked)

    def test_a_wrong_token_is_refused_and_throttled(self):
        self.app.FAILURES = self.app.Throttle(2, 300)
        wrong = self.grayspace(token="not-the-token")
        self.assertEqual(wrong.get("/api/certificates").status_code, 401)
        self.assertEqual(wrong.post("/api/issue", {"domain": "x.example"}).status_code, 401)
        self.assertEqual(wrong.get("/api/certificates").status_code, 429)
        self.assertEqual(self.step.calls, [])
        # A cookie doesn't stand in for the token, and the token is no account
        alice = self.browser()
        alice.register("alice")
        self.assertEqual(alice.get("/api/session").get_json()["admin"], False)
        self.assertEqual(alice.issue("x.example", owner="grayspace").get_json()["owner"], "alice")
        self.app.FAILURES = self.app.Throttle(10, 300)
        self.assertEqual(self.grayspace().post("/api/password", {"current_password": "x", "new_password": "long enough"}).status_code, 400)

    def test_the_token_works_over_https_from_elsewhere_too(self):
        token = (self.dir / "web-ui" / "admin.token").read_text().strip()
        r = self.browser().get("/api/certificates", headers={"X-GraySpace-CA-Token": token})
        self.assertEqual((r.status_code, r.get_json()), (200, {"certificates": []}))


class Migration(AppCase):
    legacy = (
        {"serial": "1F", "subject": "old.example", "not_before": "Dec  1 10:00:00 2026 GMT", "not_after": "Dec  2 10:00:00 2026 GMT", "status": "active"},
        {"serial": "20", "subject": "gone.example", "not_before": "Dec  1 10:00:00 2026 GMT", "not_after": "Dec  2 10:00:00 2026 GMT", "status": "revoked"},
        {"serial": "unknown", "subject": "odd.example", "status": "active"},
        "not a certificate",
    )

    def test_certificates_issued_before_accounts_become_grayspaces(self):
        self.assertFalse((self.dir / "issued_certs.json").exists())
        self.assertEqual(json.loads((self.dir / "issued_certs.json.migrated").read_text()), list(self.legacy))
        listed = self.grayspace().get("/api/certificates").get_json()["certificates"]
        self.assertEqual([(c["serial"], c["subject"], c["status"], c["owner"]) for c in listed], [
            ("unknown", "odd.example", "active", "grayspace"), ("32", "gone.example", "revoked", "grayspace"),
            ("31", "old.example", "active", "grayspace")])
        self.assertEqual(listed[2]["not_after"], "Dec  2 10:00:00 2026 GMT")
        self.assertIn("before this CA had accounts", listed[2]["note"])
        # No account sees them, whatever it is called, and none can revoke them
        user = self.browser()
        self.assertEqual(user.register("grayspace").status_code, 400)
        user.register("alice")
        self.assertEqual(user.certificates(), [])
        self.assertEqual(user.post("/api/revoke", {"serial": "31"}).status_code, 404)
        # GraySpace revokes one by the serial it has always used, in decimal
        self.assertEqual(self.grayspace().post("/api/revoke", {"serial": "31"}).status_code, 200)
        self.assertEqual(self.step.revoked, {"31"})

    def test_a_restart_moves_nothing_twice(self):
        self.app.setup()
        # The old app, put back by mistake, wrote its file again with one more
        (self.dir / "issued_certs.json").write_text(json.dumps(list(self.legacy[:2]) + [{"serial": "21", "subject": "late.example", "status": "active"}]))
        self.app.setup()
        listed = self.grayspace().get("/api/certificates").get_json()["certificates"]
        self.assertEqual(sorted(c["subject"] for c in listed), ["gone.example", "late.example", "odd.example", "old.example"])


class UnreadableLegacy(AppCase):
    legacy = "{not json"

    def test_a_file_that_isnt_json_is_set_aside(self):
        self.assertFalse((self.dir / "issued_certs.json").exists())
        self.assertEqual((self.dir / "issued_certs.json.unreadable").read_text(), "{not json")
        self.assertEqual(self.grayspace().get("/api/certificates").get_json(), {"certificates": []})


class OwnCertificate(AppCase):
    def test_the_ca_issues_the_apps_certificate_and_replaces_it_with_a_third_of_its_life_left(self):
        web = self.dir / "web-ui"
        self.assertTrue(self.app.ensure_tls_certificate())
        command = self.step.of("step", "ca", "certificate")[0]
        self.assertEqual(command[3:6], [SERVICE_IP, f"{web}/tls.crt.new", f"{web}/tls.key.new"])
        self.assertEqual([command[i + 1] for i, a in enumerate(command) if a == "--san"], [SERVICE_IP, "ca-graytrust"])
        self.assertEqual(command[command.index("--not-after") + 1], "720h")
        self.assertEqual(stat.S_IMODE((web / "tls.key").stat().st_mode), 0o600)
        self.assertFalse((web / "tls.crt.new").exists())
        first = (web / "tls.crt").read_text()
        # Not listed: it is the app's, not a user's or GraySpace's
        self.assertEqual(self.grayspace().get("/api/certificates").get_json(), {"certificates": []})

        self.assertFalse(self.app.ensure_tls_certificate())  # 30 days left
        day = 24 * 3600
        with mock.patch.object(self.app.time, "time", return_value=time.time() + 19 * day):
            self.assertFalse(self.app.ensure_tls_certificate())  # 11 of 30 left
        with mock.patch.object(self.app.time, "time", return_value=time.time() + 21 * day):
            self.assertTrue(self.app.ensure_tls_certificate())  # 9 left
        self.assertNotEqual((web / "tls.crt").read_text(), first)
        self.assertTrue(self.app.ensure_tls_certificate(force=True))

    def test_a_ca_that_refuses_the_validity_gives_its_default_and_one_that_is_down_raises(self):
        self.step.refuse_validity = True
        self.assertTrue(self.app.ensure_tls_certificate())
        self.assertNotIn("--not-after", self.step.of("step", "ca", "certificate")[1])
        left, life = self.app.tls_life()
        self.assertAlmostEqual(life, 24 * 3600, delta=5)
        self.assertGreater(left, 23 * 3600)
        (self.dir / "web-ui" / "tls.key").unlink()
        self.assertIsNone(self.app.tls_life())  # half a pair is no certificate
        self.step.down = True
        with self.assertRaisesRegex(RuntimeError, "connection refused"):
            self.app.ensure_tls_certificate()


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
class Listeners(unittest.TestCase):
    """The two servers over real sockets, with a self-signed certificate in the CA's place."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="ca-web-ui-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "certs").mkdir()
        (self.dir / "certs" / "root_ca.crt").write_text("ROOT\n")
        self.app = load(self.dir)
        self.app.setup()
        self.app.IO_TIMEOUT = 5
        requests = logging.getLogger("werkzeug")
        self.addCleanup(requests.setLevel, requests.level)
        requests.setLevel(logging.CRITICAL)

    def certificate(self, name):
        cert, key = self.dir / f"{name}.crt", self.dir / f"{name}.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                        "-subj", f"/CN={name}", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        return str(cert), str(key)

    def serve(self, context=None):
        server = self.app.Listener("127.0.0.1", 0, self.app.app)
        if context is not None:
            server.use_tls(context)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_https_survives_a_silent_client_and_takes_a_new_certificate_without_a_restart(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*self.certificate("first"))
        port = self.serve(context)
        # Connects and says nothing: with TLS begun by the listener, nobody else would get in
        silent = socket.create_connection(("127.0.0.1", port))
        self.addCleanup(silent.close)

        def request(method, path, body=None):
            conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=ssl._create_unverified_context())
            try:
                conn.request(method, path, body=json.dumps(body) if body is not None else None,
                             headers={"Content-Type": "application/json", "X-Requested-With": "ca-web-ui"})
                presented = conn.sock.getpeercert(binary_form=True)
                response = conn.getresponse()
                return response.status, response.read().decode(), response.getheader("Set-Cookie"), presented
            finally:
                conn.close()

        status, text, _, first = request("GET", "/api/root")
        self.assertEqual((status, text), (200, "ROOT\n"))
        # The request's scheme is https: the session cookie is Secure
        status, _, cookie, _ = request("POST", "/api/register", {"username": "alice", "password": "correct horse"})
        self.assertEqual(status, 201)
        self.assertIn("Secure", cookie)
        # What the renewal does: the next connection is given the new certificate
        context.load_cert_chain(*self.certificate("second"))
        self.assertNotEqual(request("GET", "/api/root")[3], first)
        # Plain HTTP sent to the HTTPS port is dropped, and the server goes on
        with socket.create_connection(("127.0.0.1", port)) as plain:
            plain.sendall(b"GET / HTTP/1.0\r\n\r\n")
            plain.settimeout(5)
            self.assertNotIn(b"200 OK", plain.recv(4096))
        self.assertEqual(request("GET", "/api/root")[0], 200)

    def test_http_serves_this_host(self):
        port = self.serve()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/")
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("GrayTrust Certificate Authority", response.read().decode())
        conn.request("POST", "/api/login", body=json.dumps({"username": "nobody", "password": "correct horse"}),
                     headers={"Content-Type": "application/json", "X-Requested-With": "ca-web-ui"})
        response = conn.getresponse()
        self.assertEqual(response.status, 401)
        self.assertNotIn("Secure", response.getheader("Set-Cookie") or "")
        response.read()


if __name__ == "__main__":
    unittest.main()
