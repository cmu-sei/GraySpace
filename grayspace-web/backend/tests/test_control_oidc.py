"""Keycloak: its access tokens as bearer tokens, and signing in there (control/oidc.py, auth.py, accounts.py).

Keycloak is a fake behind httpx.MockTransport: a discovery document, signing keys of the test's own,
and a token endpoint that answers the code with tokens the test signed.
"""

import base64
import json
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from control import accounts, main, oidc, registry, users
from control.models import CreateDeployment
from control.settings import settings
from tests import AUTH
from tests.test_control_access import PASSWORD, Base, fake_worker

REALM = "https://keycloak.test/realms/crucible"
UI = "http://ui.test"


def _key(kid):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    return private, {**public, "kid": kid, "use": "sig", "alg": "RS256"}


KEY, JWK = _key("k1")
OTHER_KEY, OTHER_JWK = _key("k2")


class FakeKeycloak:
    def __init__(self):
        self.keys = [JWK, {**JWK, "kid": "enc", "use": "enc", "alg": "RSA-OAEP"}]
        self.tokens = None
        self.token_requests = []
        self.down = False
        self.delay = 0.0
        self.key_fetches = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.delay:
            time.sleep(self.delay)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        path = request.url.path
        if path == "/realms/crucible/.well-known/openid-configuration":
            base = f"{REALM}/protocol/openid-connect"
            return httpx.Response(200, json={"issuer": REALM, "authorization_endpoint": f"{base}/auth", "token_endpoint": f"{base}/token",
                                             "end_session_endpoint": f"{base}/logout", "jwks_uri": f"{base}/certs"})
        if path == "/realms/crucible/protocol/openid-connect/certs":
            self.key_fetches += 1
            return httpx.Response(200, json={"keys": self.keys})
        if path == "/realms/crucible/protocol/openid-connect/token":
            self.token_requests.append(parse_qs(request.content.decode()))
            if self.tokens is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json=self.tokens)
        return httpx.Response(404)


def token(username="kate", roles=(), sub=None, key=KEY, kid="k1", aud="grayspace", typ="Bearer", iss=REALM, exp=300, **extra):
    t = int(time.time())
    claims = {"iss": iss, "sub": sub or f"sub-{username}", "iat": t, "exp": t + exp, "typ": typ, "preferred_username": username,
              "realm_access": {"roles": list(roles)}, "name": username.title(), "email": f"{username}@example.test", **extra}
    if aud is not None:
        claims["aud"] = aud
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


class Keycloak(Base):
    providers = "oidc"

    def setUp(self):
        self.keycloak = FakeKeycloak()
        mock = httpx.MockTransport(self.keycloak.handle)
        for p in (patch.object(settings, "oidc_authority", REALM), patch.object(settings, "auth_providers", self.providers),
                  patch.object(settings, "public_url", UI), patch.object(settings, "oidc_adopt_local", False),
                  patch.object(oidc, "transport", mock), patch.object(oidc, "async_transport", mock)):
            p.start()
            self.addCleanup(p.stop)
        oidc.reset()
        self.addCleanup(oidc.reset)
        accounts.oidc_throttle.clear()
        super().setUp()
        oidc.refresh()  # what startup's warm() does in the background

    def wait_for_keys(self):
        deadline = time.monotonic() + 5
        while oidc._refreshing.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)

    def me(self, headers):
        r = self.client.get("/api/v1/me", headers=headers)
        return r.status_code, (r.json() if r.status_code == 200 else None)


class BearerTokens(Keycloak):
    def test_an_access_token_signs_in_and_makes_the_account(self):
        status, me = self.me(bearer(token("kate", ["Content Developer"])))
        self.assertEqual(status, 200)
        self.assertEqual((me["kind"], me["role"], me["user"]["source"], me["user"]["name"], me["user"]["email"]),
                         ("user", "builder", "oidc", "Kate", "kate@example.test"))
        self.assertIsNone(users.get("kate")["password"])

    def test_roles_map_highest_first_in_any_case(self):
        self.assertEqual(self.me(bearer(token("kate", ["administrator", "Content Developer"])))[1]["role"], "admin")
        self.assertEqual(self.me(bearer(token("lou", ["CONTENT DEVELOPER"])))[1]["role"], "builder")
        self.assertEqual(self.me(bearer(token("max", ["offline_access", "Test"])))[1]["role"], "user")

    def test_bad_tokens_are_refused(self):
        hs256 = jwt.encode({"iss": REALM, "sub": "x", "iat": int(time.time()), "exp": int(time.time()) + 60, "aud": "grayspace",
                            "preferred_username": "eve"}, "a-secret-of-at-least-32-bytes-long!", algorithm="HS256", headers={"kid": "k1"})
        header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "kid": "k1"}).encode()).rstrip(b"=").decode()
        body = base64.urlsafe_b64encode(json.dumps({"iss": REALM, "sub": "x", "aud": "grayspace", "preferred_username": "eve",
                                                    "iat": int(time.time()), "exp": int(time.time()) + 60}).encode()).rstrip(b"=").decode()
        cases = {
            "another issuer": token(iss="https://evil.test/realms/crucible"),
            "another audience": token(aud="scenario-builder"),
            "no audience": token(aud=None),
            "expired": token(exp=-120),
            "HS256": hs256,
            "alg none": f"{header}.{body}.",
            "a key we don't have": token(key=OTHER_KEY, kid="k2"),
            "signed by another key": token(key=OTHER_KEY),
            "an ID token": token(typ="ID"),
            "a bad username": token("Eve@example"),
        }
        for name, t in cases.items():
            with self.subTest(name):
                self.assertEqual(self.me(bearer(t))[0], 401)
        self.assertEqual([u["username"] for u in users.all_users()], ["alice", "bob", "carol", "uma"])

    def test_rotated_keys_are_fetched_again_in_the_background(self):
        self.assertEqual(self.me(bearer(token("kate")))[0], 200)
        self.keycloak.keys = [OTHER_JWK]
        rotated = token("kate", key=OTHER_KEY, kid="k2")
        with patch.object(oidc, "_last_refetch", 0.0):
            self.assertEqual(self.me(bearer(rotated))[0], 401)
            self.wait_for_keys()
        self.assertEqual(self.me(bearer(rotated))[0], 200)

    def test_checking_a_token_never_waits_for_keycloak(self):
        """An unknown key, with Keycloak slow: refused at once, one fetch in the background, and no more
        fetches for each further unknown key while Keycloak is being asked or was just asked."""
        self.keycloak.delay = 1.0
        before = self.keycloak.key_fetches
        with patch.object(oidc, "_last_refetch", 0.0):
            started = time.monotonic()
            for kid in ("x1", "x2", "x3"):
                self.assertEqual(self.me(bearer(token("kate", key=OTHER_KEY, kid=kid)))[0], 401)
            self.assertLess(time.monotonic() - started, 0.5)
            self.wait_for_keys()
        self.assertEqual(self.keycloak.key_fetches - before, 1)

    def test_a_failed_fetch_still_waits_before_the_next(self):
        self.keycloak.down = True
        with patch.object(oidc, "_last_refetch", 0.0):
            oidc.refresh_soon()
            self.wait_for_keys()
        for kid in ("y1", "y2"):
            self.assertEqual(self.me(bearer(token("kate", key=OTHER_KEY, kid=kid)))[0], 401)
        self.assertFalse(oidc._refreshing.is_set())

    def test_keycloak_being_down_refuses_rather_than_fails(self):
        self.keycloak.down = True
        oidc.reset()
        self.assertEqual(self.me(bearer(token("kate")))[0], 401)
        self.wait_for_keys()
        self.keycloak.down = False
        with patch.object(oidc, "_last_refetch", 0.0):
            self.me(bearer(token("kate")))
            self.wait_for_keys()
        self.assertEqual(self.me(bearer(token("kate")))[0], 200)

    def test_a_missing_or_bad_ca_bundle_refuses_rather_than_fails(self):
        import tempfile

        bad = tempfile.NamedTemporaryFile(suffix=".crt")
        bad.write(b"not a certificate")
        bad.flush()
        self.addCleanup(bad.close)
        for bundle in ("/nonexistent/ca", bad.name):
            with self.subTest(bundle), patch.object(settings, "oidc_ca_bundle", bundle):
                oidc.reset()
                with self.assertRaises(oidc.OidcError):
                    oidc.refresh()
                self.assertEqual(self.me(bearer(token("kate")))[0], 401)

    def test_an_algorithm_the_key_doesnt_use_is_a_401_not_a_500(self):
        header = base64.urlsafe_b64encode(json.dumps({"alg": "ES256", "kid": "k1"}).encode()).rstrip(b"=").decode()
        body = base64.urlsafe_b64encode(json.dumps({"iss": REALM, "sub": "x", "aud": "grayspace"}).encode()).rstrip(b"=").decode()
        forged = f"{header}.{body}.c2ln"
        self.assertEqual(self.me(bearer(forged))[0], 401)
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=bearer(forged)).status_code, 401)
        header = base64.urlsafe_b64encode(json.dumps({"alg": "ES256"}).encode()).rstrip(b"=").decode()
        self.assertEqual(self.me(bearer(f"{header}.{body}.c2ln"))[0], 401)

    def test_a_remembered_token_isnt_another_users_after_the_name_is_reused(self):
        old = token("kate", ["Content Developer"])
        self.assertEqual(self.me(bearer(old))[0], 200)
        users.delete("kate")
        self.assertEqual(self.me(bearer(token("kate", ["Administrator"], sub="someone-else")))[1]["role"], "admin")
        self.assertEqual(self.me(bearer(old))[0], 401)

    def test_a_disabled_account_is_refused_even_with_a_checked_token(self):
        t = token("kate")
        self.assertEqual(self.me(bearer(t))[0], 200)
        users.update("kate", disabled=True)
        self.assertEqual(self.me(bearer(t))[0], 401)
        self.assertEqual(self.me(bearer(token("kate")))[0], 401)

    def test_a_role_change_rewrites_the_account_and_ends_its_sessions(self):
        self.assertEqual(self.me(bearer(token("kate")))[1]["role"], "user")
        session, _ = users.create_session("kate")
        self.assertEqual(self.me(bearer(session))[0], 200)
        self.assertEqual(self.me(bearer(token("kate", ["Content Developer"])))[1]["role"], "builder")
        self.assertEqual(self.me(bearer(session))[0], 401)

    def test_an_unchanged_account_isnt_written_or_locked(self):
        self.me(bearer(token("kate")))
        path = settings.root / "users.json"
        before = path.stat().st_mtime_ns
        oidc.principals.clear()
        with patch.object(users, "upsert_oidc", side_effect=AssertionError("locked the users file")):
            self.assertEqual(self.me(bearer(token("kate")))[0], 200)
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_a_local_accounts_name_isnt_taken(self):
        self.assertEqual(self.me(bearer(token("uma", ["Administrator"])))[0], 401)
        self.assertEqual((users.get("uma")["source"], users.get("uma")["role"]), ("local", "user"))

    def test_a_local_account_is_adopted_when_allowed(self):
        old, _ = users.create_session("bob")
        with patch.object(settings, "oidc_adopt_local", True):
            status, me = self.me(bearer(token("bob", ["Content Developer"])))
        self.assertEqual((status, me["user"]["source"]), (200, "oidc"))
        self.assertIsNone(users.authenticate("bob", PASSWORD))
        self.assertEqual(self.me(bearer(old))[0], 401)

    def test_a_development_server_can_switch_back_to_seed_users(self):
        with patch.object(settings, "oidc_adopt_local", True):
            self.assertEqual(self.me(bearer(token("bob", ["Administrator"])))[0], 200)
        with patch.object(settings, "auth_providers", "local"), patch.object(settings, "seed_users", "bob:builder"), \
                patch.object(settings, "seed_password", PASSWORD):
            users.prepare(lambda _: None)
        record = users.get("bob")
        self.assertEqual((record["source"], record["role"], "oidc_sub" in record), ("local", "builder", False))
        self.assertIsNotNone(users.authenticate("bob", PASSWORD))

    def test_another_keycloak_user_cant_take_the_name(self):
        self.assertEqual(self.me(bearer(token("kate")))[0], 200)
        self.assertEqual(self.me(bearer(token("kate", sub="someone-else")))[0], 401)

    def test_the_worker_gets_the_service_token_and_the_caller(self):
        registry.create(CreateDeployment(id="d1"), owner="kate")
        fake_worker(self, "d1")
        t = token("kate", ["Content Developer"])
        r = self.client.get("/deployments/d1/api/v1/core", headers=bearer(t))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["authorization"], r.json()["user"]), ("Bearer test-token", "kate"))
        with self.client.websocket_connect(f"/deployments/d1/ws/console/r1?token={t}") as ws:
            seen = ws.receive_json()
        self.assertEqual((seen["authorization"], seen["user"], seen["query"]), ("Bearer test-token", "kate", ""))
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/deployments/d1/ws/console/r1?token={token('kate', aud='other')}") as ws:
                ws.receive_json()

    def test_session_tokens_and_the_service_token_still_work(self):
        self.assertEqual(self.me(AUTH)[1]["kind"], "service")
        session, _ = users.create_session("alice")
        self.assertEqual(self.me(bearer(session))[1]["role"], "admin")

    def test_keycloak_users_roles_and_passwords_are_keycloaks(self):
        kate = bearer(token("kate"))
        self.me(kate)
        alice = bearer(users.create_session("alice")[0])
        self.assertEqual(self.client.patch("/api/v1/users/kate", json={"role": "admin"}, headers=alice).status_code, 409)
        self.assertEqual(self.client.patch("/api/v1/users/kate", json={"role": "user", "disabled": True}, headers=alice).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/users/kate/reset-password", headers=alice).status_code, 409)
        users.update("kate", disabled=False)
        r = self.client.post("/api/v1/auth/password", json={"current_password": "x" * 12, "new_password": "y" * 12},
                             headers=bearer(token("kate")))
        self.assertEqual(r.status_code, 400)

    def test_local_sign_in_and_new_local_accounts_are_off(self):
        r = self.client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD})
        self.assertEqual(r.status_code, 403)
        alice = bearer(users.create_session("alice")[0])
        self.assertEqual(self.client.post("/api/v1/users", json={"username": "new"}, headers=alice).status_code, 409)


class SignInFlow(Keycloak):
    def start(self, return_to="/d/dev"):
        r = self.client.get("/api/v1/auth/oidc/login", params={"return_to": return_to}, follow_redirects=False)
        self.assertEqual(r.status_code, 302, r.text)
        url = urlparse(r.headers["location"])
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", f"{REALM}/protocol/openid-connect/auth")
        return {k: v[0] for k, v in parse_qs(url.query).items()}

    def issue(self, query, username="kate", roles=("Content Developer",), nonce=None, **extra):
        self.keycloak.tokens = {"access_token": token(username, roles, **extra),
                                "id_token": token(username, aud="grayspace.ui", typ="ID", nonce=nonce or query["nonce"], azp="grayspace.ui")}

    def callback(self, **params):
        r = self.client.get("/api/v1/auth/oidc/callback", params=params, follow_redirects=False)
        self.assertEqual(r.status_code, 302, r.text)
        return urlparse(r.headers["location"])

    def sign_in(self, username="kate", roles=("Content Developer",), return_to="/d/dev"):
        query = self.start(return_to)
        self.issue(query, username, roles)
        landing = self.callback(code="the-code", state=query["state"])
        self.assertEqual(f"{landing.scheme}://{landing.netloc}{landing.path}", f"{UI}/signin/sso", landing)
        fragment = {k: v[0] for k, v in parse_qs(landing.fragment).items()}
        return fragment

    def test_the_login_asks_keycloak_with_pkce(self):
        query = self.start()
        self.assertEqual((query["client_id"], query["response_type"], query["code_challenge_method"], query["redirect_uri"]),
                         ("grayspace.ui", "code", "S256", f"{UI}/api/v1/auth/oidc/callback"))
        self.assertIn("openid", query["scope"])
        self.assertTrue(query["state"] and query["nonce"] and query["code_challenge"])

    def test_signing_in_hands_the_page_a_session(self):
        fragment = self.sign_in()
        self.assertEqual(fragment["return_to"], "/d/dev")
        sent = self.keycloak.token_requests[-1]
        self.assertEqual((sent["grant_type"], sent["client_id"], sent["redirect_uri"]),
                         (["authorization_code"], ["grayspace.ui"], [f"{UI}/api/v1/auth/oidc/callback"]))
        self.assertTrue(sent["code_verifier"][0])
        r = self.client.post("/api/v1/auth/oidc/session", json={"code": fragment["code"]})
        self.assertEqual(r.status_code, 200, r.text)
        session = r.json()["token"]
        self.assertTrue(session.startswith("gss_"))
        status, me = self.me(bearer(session))
        self.assertEqual((status, me["role"], me["user"]["source"]), (200, "builder", "oidc"))
        self.assertEqual(self.client.post("/api/v1/auth/oidc/session", json={"code": fragment["code"]}).status_code, 400)
        entries = [e for e in self.client.get("/api/v1/audit", headers=AUTH).json() if e["path"] == "/api/v1/auth/oidc/callback"]
        self.assertEqual((entries[0]["user"], entries[0]["status"]), ("kate", 200))

    def test_neither_the_cookie_nor_the_url_carries_the_session(self):
        fragment = self.sign_in()
        cookie = self.client.cookies.get(accounts.HANDOFF_COOKIE)
        session = self.client.post("/api/v1/auth/oidc/session", json={"code": fragment["code"]}).json()["token"]
        self.assertNotIn(session, json.dumps(jwt.decode(cookie, options={"verify_signature": False})))
        self.assertNotIn(session, json.dumps(fragment))

    def test_failed_codes_dont_throttle_local_sign_in(self):
        self.sign_in()
        for _ in range(8):
            self.client.post("/api/v1/auth/oidc/session", json={"code": "guess"})
        self.assertEqual(self.client.post("/api/v1/auth/oidc/session", json={"code": "guess"}).status_code, 429)
        with patch.object(settings, "auth_providers", "local,oidc"):
            self.login("alice")

    def test_keycloak_answering_nonsense_is_a_sign_in_error(self):
        query = self.start()
        mock = httpx.MockTransport(lambda r: httpx.Response(200, text="<html>a proxy page</html>")
                                   if r.url.path.endswith("/token") else self.keycloak.handle(r))
        with patch.object(oidc, "async_transport", mock):
            self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "exchange")

    def test_the_code_needs_the_browser_that_signed_in(self):
        fragment = self.sign_in()
        self.client.cookies.clear()
        self.assertEqual(self.client.post("/api/v1/auth/oidc/session", json={"code": fragment["code"]}).status_code, 400)

    def test_a_wrong_code_is_refused(self):
        self.sign_in()
        self.assertEqual(self.client.post("/api/v1/auth/oidc/session", json={"code": "guess"}).status_code, 400)

    def test_return_to_stays_on_this_site(self):
        for bad in ("//evil.test/x", "https://evil.test", "/\\evil.test", "relative"):
            with self.subTest(bad):
                self.client.cookies.clear()
                self.assertEqual(self.sign_in(return_to=bad)["return_to"], "/")

    def errors(self, landing):
        self.assertEqual(f"{landing.scheme}://{landing.netloc}{landing.path}", f"{UI}/signin")
        return parse_qs(landing.query)["sso_error"][0]

    def test_a_state_that_isnt_this_browsers_is_refused(self):
        query = self.start()
        self.issue(query)
        self.assertEqual(self.errors(self.callback(code="c", state="forged")), "state")
        self.client.cookies.clear()
        self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "state")

    def test_keycloak_refusing_or_the_user_cancelling(self):
        query = self.start()
        self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "exchange")
        query = self.start()
        self.assertEqual(self.errors(self.callback(error="access_denied", state=query["state"])), "denied")

    def test_a_replayed_id_token_is_refused(self):
        query = self.start()
        self.issue(query, nonce="another-sign-ins")
        self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "token")

    def test_a_disabled_or_local_account_cant_sign_in(self):
        self.sign_in()
        users.update("kate", disabled=True)
        query = self.start()
        self.issue(query)
        self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "disabled")
        query = self.start()
        self.issue(query, "uma")
        self.assertEqual(self.errors(self.callback(code="c", state=query["state"])), "local_account")

    def test_signing_out_ends_the_session_and_keycloaks(self):
        fragment = self.sign_in()
        session = self.client.post("/api/v1/auth/oidc/session", json={"code": fragment["code"]}).json()["token"]
        r = self.client.post("/api/v1/auth/oidc/logout", headers=bearer(session))
        self.assertEqual(r.status_code, 200, r.text)
        url = urlparse(r.json()["end_session_url"])
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", f"{REALM}/protocol/openid-connect/logout")
        self.assertEqual((query["client_id"], query["post_logout_redirect_uri"]), ("grayspace.ui", f"{UI}/signin?signed_out=1"))
        self.assertTrue(query["id_token_hint"])
        self.assertEqual(self.me(bearer(session))[0], 401)

    def test_swagger_signs_in_at_keycloak(self):
        spec = self.client.get("/control/openapi.json").json()
        scheme = spec["components"]["securitySchemes"]["Keycloak"]
        self.assertEqual(scheme["flows"]["authorizationCode"]["authorizationUrl"], f"{REALM}/protocol/openid-connect/auth")
        self.assertEqual(spec["paths"]["/api/v1/me"]["get"]["security"], [{"GrayspaceToken": []}, {"Keycloak": []}])
        docs = self.client.get("/control/docs").text
        self.assertIn('"clientId": "grayspace.api"', docs)
        self.assertIn("/control/docs/oauth2-redirect", docs)
        self.assertEqual(self.client.get("/control/docs/oauth2-redirect").status_code, 200)

    def test_swagger_uses_the_shipped_files_when_there_are_some(self):
        import tempfile
        from pathlib import Path

        shipped = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, shipped, True)
        (shipped / "swagger-ui-bundle.js").write_text("// bundle")
        (shipped.parent / f"{shipped.name}-secret").write_text("not Swagger's")
        self.addCleanup((shipped.parent / f"{shipped.name}-secret").unlink)
        self.assertIn("cdn.jsdelivr.net", self.client.get("/control/docs").text)
        with patch.object(settings, "swagger_ui_path", str(shipped)):
            page = self.client.get("/control/docs").text
            bundle = self.client.get("/control/docs/assets/swagger-ui-bundle.js")
            for sneaky in ("%2E%2E", f"..%2F{shipped.name}-secret", "%2E%2E%2F%2E%2E%2Fetc%2Fpasswd", ".hidden", "%00", "a%00b"):
                self.assertEqual(self.client.get(f"/control/docs/assets/{sneaky}").status_code, 404, sneaky)
            self.assertEqual(self.client.get("/control/docs/assets/missing.js").status_code, 404)
        self.assertIn("/control/docs/assets/swagger-ui-bundle.js", page)
        self.assertNotIn("cdn.jsdelivr.net", page)
        self.assertEqual((bundle.status_code, bundle.text), (200, "// bundle"))
        self.assertEqual(self.client.get("/control/docs/assets/swagger-ui-bundle.js").status_code, 404)

    def test_the_contract_stays_without_keycloak(self):
        import contract

        self.assertNotIn("Keycloak", contract.contract_app().openapi()["components"]["securitySchemes"])


def behind_nginx(app, prefix):
    """The app as the container's nginx serves it under GRAYSPACE_BASE_PATH: the prefix stripped from each request."""
    async def asgi(scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope["path"].startswith(prefix + "/"):
            scope = {**scope, "path": scope["path"][len(prefix):], "raw_path": scope["raw_path"][len(prefix):]}
        await app(scope, receive, send)
    return asgi


class UnderABasePath(Keycloak):
    """GRAYSPACE_BASE_PATH: the routes stay where they are and nginx strips the prefix, but everything the browser
    is sent (Keycloak's redirect URI, redirects, the cookies' path, Swagger UI's URLs) is under it."""
    public = UI

    def setUp(self):
        super().setUp()
        for p in (patch.object(settings, "base_path", "/grayspace"), patch.object(settings, "public_url", self.public)):
            p.start()
            self.addCleanup(p.stop)
        # Not entered: the app already started with the client Base made
        self.client = TestClient(behind_nginx(main.app, "/grayspace"))

    def start(self, return_to="/d/dev"):
        r = self.client.get("/grayspace/api/v1/auth/oidc/login", params={"return_to": return_to}, follow_redirects=False)
        self.assertEqual(r.status_code, 302, r.text)
        self.assertIn("Path=/grayspace/api/v1/auth/oidc;", r.headers["set-cookie"])
        return {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}

    issue = SignInFlow.issue

    def test_signing_in_returns_under_the_base_path(self):
        query = self.start()
        self.assertEqual(query["redirect_uri"], f"{UI}/grayspace/api/v1/auth/oidc/callback")
        self.issue(query)
        # The browser sends the flow's cookie only under its path, where Keycloak returns it
        r = self.client.get("/grayspace/api/v1/auth/oidc/callback", params={"code": "the-code", "state": query["state"]},
                            follow_redirects=False)
        self.assertEqual(r.status_code, 302, r.text)
        landing = urlparse(r.headers["location"])
        self.assertEqual(f"{landing.scheme}://{landing.netloc}{landing.path}", f"{UI}/grayspace/signin/sso")
        fragment = {k: v[0] for k, v in parse_qs(landing.fragment).items()}
        self.assertEqual(fragment["return_to"], "/d/dev")
        self.assertEqual(self.keycloak.token_requests[-1]["redirect_uri"], [f"{UI}/grayspace/api/v1/auth/oidc/callback"])
        r = self.client.post("/grayspace/api/v1/auth/oidc/session", json={"code": fragment["code"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["token"].startswith("gss_"))
        failed = self.client.get("/grayspace/api/v1/auth/oidc/callback", params={"error": "access_denied"}, follow_redirects=False)
        self.assertTrue(failed.headers["location"].startswith(f"{UI}/grayspace/signin?sso_error="))

    def test_signing_out_returns_under_the_base_path(self):
        r = self.client.post("/grayspace/api/v1/auth/oidc/logout", headers=bearer(token("kate")))
        query = parse_qs(urlparse(r.json()["end_session_url"]).query)
        self.assertEqual(query["post_logout_redirect_uri"], [f"{UI}/grayspace/signin?signed_out=1"])

    def test_a_deployments_url_is_under_the_base_path(self):
        # GHOSTS and other clients take it as the deployment's address
        registry.create(CreateDeployment(id="abc"), owner="alice")
        listed = self.client.get("/grayspace/api/v1/deployments", headers=AUTH).json()
        self.assertEqual({d["id"]: d["url"] for d in listed}["abc"], "/grayspace/deployments/abc")
        self.assertEqual(self.client.get("/grayspace/api/v1/deployments/abc", headers=AUTH).json()["url"], "/grayspace/deployments/abc")

    def test_swagger_is_under_the_base_path(self):
        docs = self.client.get("/grayspace/control/docs").text
        self.assertIn("'/grayspace/control/openapi.json'", docs)
        self.assertIn("/grayspace/control/docs/oauth2-redirect", docs)
        spec = self.client.get("/grayspace/control/openapi.json").json()
        self.assertEqual(spec["servers"], [{"url": "/grayspace", "description": "The GraySpace server"}])
        self.assertIn("Keycloak", spec["components"]["securitySchemes"])


class UnderABasePathItNames(UnderABasePath):
    """GRAYSPACE_PUBLIC_URL may name the base path itself; it isn't added twice."""
    public = f"{UI}/grayspace/"


class BothProviders(Keycloak):
    providers = "local,oidc"

    def test_local_accounts_still_sign_in(self):
        self.assertEqual(self.client.get("/api/v1/auth/providers").json(), {"providers": ["local", "oidc"]})
        self.login("alice")


class KeycloakOff(Base):
    def test_jwts_arent_looked_at_and_the_flow_is_off(self):
        self.assertEqual(self.client.get("/api/v1/me", headers=bearer(token("kate"))).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/auth/oidc/login", follow_redirects=False).status_code, 404)
        self.assertNotIn("Keycloak", self.client.get("/control/openapi.json").json()["components"]["securitySchemes"])

    def test_oidc_alone_without_a_realm_or_address_doesnt_start(self):
        for authority, public in ((None, UI), (REALM, None)):
            with self.subTest(authority=authority, public=public), patch.object(settings, "auth_providers", "oidc"), \
                    patch.object(settings, "oidc_authority", authority), patch.object(settings, "public_url", public):
                with self.assertRaisesRegex(RuntimeError, "GRAYSPACE_OIDC_AUTHORITY"):
                    main.check_sign_in()

    def test_a_public_address_outside_the_base_path_doesnt_start(self):
        # Keycloak would return the browser where the flow's cookies (under the base path) aren't sent
        keycloak = (patch.object(settings, "auth_providers", "local,oidc"), patch.object(settings, "oidc_authority", REALM))
        for p in keycloak:
            p.start()
            self.addCleanup(p.stop)  # A no-op once stopped below
        for public, base in ((f"{UI}/grayspace", ""), (f"{UI}/other", "/grayspace"), (f"{UI}/grayspace/x", "/grayspace")):
            with self.subTest(public=public, base=base), patch.object(settings, "public_url", public), \
                    patch.object(settings, "base_path", base), self.assertRaisesRegex(RuntimeError, "GRAYSPACE_BASE_PATH"):
                main.check_sign_in()
        for public, base in ((UI, ""), (f"{UI}/", ""), (UI, "/grayspace"), (f"{UI}/grayspace/", "/grayspace"), (None, "/grayspace")):
            with self.subTest(public=public, base=base), patch.object(settings, "public_url", public), \
                    patch.object(settings, "base_path", base):
                main.check_sign_in()
        for p in keycloak:
            p.stop()
        # Without Keycloak sign-in nothing reads it: a warning, and the server starts
        with patch.object(settings, "public_url", f"{UI}/grayspace"), patch.object(settings, "auth_providers", "local"), \
                self.assertLogs("control", "WARNING") as logs:
            main.check_sign_in()
        self.assertIn("GRAYSPACE_BASE_PATH", "\n".join(logs.output))

    def test_an_older_environment_listing_oidc_still_starts_with_local(self):
        with patch.object(settings, "auth_providers", "local,oidc"), patch.object(settings, "oidc_authority", None), \
                self.assertLogs("control", "WARNING") as logged:
            main.check_sign_in()
            self.assertEqual(self.client.get("/api/v1/auth/providers").json(), {"providers": ["local"]})
        self.assertIn("left out", logged.output[0])

    def test_a_role_map_naming_an_unknown_role_doesnt_start(self):
        with patch.object(settings, "oidc_authority", REALM), patch.object(settings, "oidc_default_role", "viewer"):
            with self.assertRaisesRegex(RuntimeError, "viewer"):
                main.check_sign_in()

    def test_the_bootstrap_admin_and_seed_users_need_local_accounts(self):
        logged = []
        with patch.object(settings, "auth_providers", "oidc"), patch.object(settings, "seed_users", "zed:admin"), \
                patch.object(settings, "seed_password", PASSWORD), patch.object(settings, "bootstrap_admin", "root"):
            users.prepare(logged.append)
        self.assertIsNone(users.get("zed"))
        self.assertIsNone(users.get("root"))
        self.assertEqual(sum("local accounts are off" in line for line in logged), 2)


if __name__ == "__main__":
    unittest.main()
