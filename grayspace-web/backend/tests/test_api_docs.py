"""Swagger for the contract at /api/docs: a deployment's worker's (routers/api_docs.py), and the
control plane's (control/main.py), which is what a browser reaches."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import contract
from config import settings
from routers import api_docs
from services.auth import TokenAuthMiddleware


def client():
    app = FastAPI()
    app.add_middleware(TokenAuthMiddleware)
    app.include_router(api_docs.router)
    api_docs.mount_assets(app)
    return TestClient(app)


class ApiDocs(unittest.TestCase):
    def test_the_spec_is_the_contract_and_needs_no_token(self):
        r = client().get("/api/openapi.json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), contract.contract_app().openapi())
        self.assertIn("From nothing deployed to a core and a slice", r.json()["info"]["description"])

    def test_try_it_out_sends_only_gets_by_default(self):
        html = client().get("/api/docs").text
        self.assertIn('"supportedSubmitMethods": ["get"]', html)
        self.assertIn("/api/openapi.json", html)
        self.assertIn("cdn.jsdelivr.net/npm/swagger-ui-dist@5", html)

    def test_writes_can_be_enabled(self):
        with patch.object(settings, "api_docs_writes", True):
            html = client().get("/api/docs").text
        self.assertNotIn("supportedSubmitMethods", html)

    def test_swagger_files_from_the_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "swagger-ui-bundle.js").write_text("// bundle")
            with patch.object(settings, "swagger_ui_path", tmp):
                c = client()
                html = c.get("/api/docs").text
                self.assertIn("/api/docs/assets/swagger-ui-bundle.js", html)
                self.assertEqual(c.get("/api/docs/assets/swagger-ui-bundle.js").text, "// bundle")

    def test_under_a_base_path_the_browsers_urls_are_under_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(settings, "base_path", "/grayspace"), \
                patch.object(settings, "swagger_ui_path", tmp):
            (Path(tmp) / "swagger-ui-bundle.js").write_text("// bundle")
            c = client()
            html = c.get("/api/docs").text
            served = c.get("/api/openapi.json").json()
        self.assertIn("'/grayspace/api/openapi.json'", html)
        self.assertIn("/grayspace/api/docs/assets/swagger-ui-bundle.js", html)
        self.assertEqual([s["url"] for s in served["servers"]], ["/grayspace/deployments/{deployment}", "/grayspace"])
        rooted = [item["servers"] for item in served["paths"].values() if "servers" in item]
        self.assertTrue(rooted)
        self.assertTrue(all(s == [{"url": "/grayspace", "description": "The GraySpace server"}] for s in rooted))
        # The contract itself, and the spec at the root, are unchanged
        self.assertEqual(contract.contract_app().openapi()["servers"][0]["url"], "/deployments/{deployment}")
        self.assertEqual(client().get("/api/openapi.json").json(), contract.contract_app().openapi())

    def test_the_page_is_not_in_any_spec(self):
        self.assertNotIn("/api/docs", contract.contract_app().openapi()["paths"])



class ThroughTheControlPlane(unittest.TestCase):
    """What the browser reaches: the control plane needs a session for what it forwards, so it serves the page itself."""

    def setUp(self):
        from control import main as control_main
        from control.settings import settings as control_settings
        from tests.test_control_registry import control_isolate

        control_isolate(self)
        self.settings = control_settings
        control_main._contract.cache_clear()
        self.addCleanup(control_main._contract.cache_clear)
        self.client = TestClient(control_main.app)

    def test_the_page_and_the_spec_need_no_token_nor_a_default_deployment(self):
        r = self.client.get("/api/docs")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("/api/openapi.json", r.text)
        self.assertIn('"supportedSubmitMethods": ["get"]', r.text)
        r = self.client.get("/api/openapi.json")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), contract.contract_app().openapi())
        # Everything else under /api still needs one
        self.assertEqual(self.client.get("/api/v1/deployments").status_code, 401)

    def test_writes_files_and_base_path_are_the_control_planes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.settings, "base_path", "/grayspace"), \
                patch.object(self.settings, "swagger_ui_path", tmp), patch.object(self.settings, "api_docs_writes", True):
            (Path(tmp) / "swagger-ui-bundle.js").write_text("// bundle")
            html = self.client.get("/api/docs").text
            served = self.client.get("/api/openapi.json").json()
            # The control plane's copy of Swagger UI's files, which nginx forwards
            self.assertEqual(self.client.get("/control/docs/assets/swagger-ui-bundle.js").text, "// bundle")
        self.assertIn("'/grayspace/api/openapi.json'", html)
        self.assertIn("/grayspace/control/docs/assets/swagger-ui-bundle.js", html)
        self.assertNotIn("supportedSubmitMethods", html)
        self.assertEqual([s["url"] for s in served["servers"]], ["/grayspace/deployments/{deployment}", "/grayspace"])

if __name__ == "__main__":
    unittest.main()
