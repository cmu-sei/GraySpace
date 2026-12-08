"""The path GraySpace is served under, GRAYSPACE_BASE_PATH (docs/install.md, Serving under a path).

Empty, the default, serves it at the root of its host. /grayspace serves it at https://<host>/grayspace/:
nginx strips the prefix (container/nginx.conf), so the routes stay where they are, and only what the
browser is sent (redirects, cookie paths, Swagger UI's URLs) carries it. Shared by the control plane
(control/settings.py) and the workers (config.py), which inherit it.
"""
import re

SEGMENTS = re.compile(r"^(/[A-Za-z0-9._~-]+)+$")
# The paths nginx serves at the root: a base path starting with one would strip it from the un-prefixed
# requests that still reach the container (/health, scripts calling it directly)
RESERVED = {"api", "deployments", "ws", "control", "static", "health", "index.html", "favicon.svg", "novnc.js",
            "asset-manifest.json"}


def normalize(value: str) -> str:
    """The root as an empty string, else /a/b: a leading slash added, a trailing one dropped. Refuses
    anything else, since the value goes into nginx's configuration and HTML."""
    path = (value or "").strip()
    if path in ("", "/"):
        return ""
    if not path.startswith("/"):
        path = "/" + path
    path = path.rstrip("/")
    if not SEGMENTS.match(path) or any(s in (".", "..") for s in path.split("/")):
        raise ValueError(f"GRAYSPACE_BASE_PATH is '{value}': a path such as /grayspace "
                         "(letters, digits, '.', '_', '~' and '-' between slashes)")
    if path.split("/")[1].lower() in RESERVED:
        raise ValueError(f"GRAYSPACE_BASE_PATH is '{value}', which starts with one of GraySpace's own paths "
                         f"({', '.join(sorted(RESERVED))}): choose another, such as /grayspace")
    return path
