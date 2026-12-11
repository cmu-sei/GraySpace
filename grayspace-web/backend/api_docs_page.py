"""The contract's Swagger page, for whichever app serves it: the control plane at /api/docs, from
the committed contract (control/main.py), and a deployment's worker (routers/api_docs.py). No
settings of either: they pass theirs.
"""
import copy

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse

SPEC_URL = "/api/openapi.json"
CDN = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5"


def served_spec(spec: dict, base_path: str) -> dict:
    """The contract with its servers under the base path, where the browser reaches them (nginx strips it)."""
    if not base_path:
        return spec
    served = copy.deepcopy(spec)

    def prefixed(servers):
        return [{**s, "url": base_path + s["url"].rstrip("/")} if s["url"].startswith("/") else s for s in servers]

    served["servers"] = prefixed(served.get("servers", []))
    for item in served.get("paths", {}).values():
        if "servers" in item:
            item["servers"] = prefixed(item["servers"])
    return served


def page(spec: dict, base_path: str, assets_url: str, writes: bool) -> HTMLResponse:
    """The page. assets_url: where Swagger UI's files are, under the base path (or the CDN). Try it
    out sends only GET requests unless writes: the page documents deploy and destroy too."""
    parameters = {
        "persistAuthorization": True,
        "displayRequestDuration": True,
        "docExpansion": "none",
        "tryItOutEnabled": False,
    }
    if not writes:
        parameters["supportedSubmitMethods"] = ["get"]
    return get_swagger_ui_html(
        openapi_url=base_path + SPEC_URL,
        title=f"{spec['info']['title']} {spec['info']['version']}",
        swagger_js_url=f"{assets_url}/swagger-ui-bundle.js",
        swagger_css_url=f"{assets_url}/swagger-ui.css",
        swagger_favicon_url=f"{assets_url}/favicon-32x32.png",
        swagger_ui_parameters=parameters,
    )
