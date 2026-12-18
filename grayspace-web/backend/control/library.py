"""The library of published enclaves, shared by every deployment (docs/deployments.md, The enclave library).

    <root>/library/enclaves/<slug>/index.json           who published it, and its versions, oldest first
    <root>/library/enclaves/<slug>/versions/<n>.json    version n's spec, as it was published

The control plane's alone (directories 0700, files 0600): workers never read or write it. A
deployment gets a published version as a copy in its own store (control/library_api.py), so nothing
here changes what a deployment builds. Every change is a read-modify-write under one lock, and a
file that can't be read is a StorageError (503), never an empty library.

A slug belongs to whoever published it first: only they and admins publish new versions of it or
unpublish it. Version numbers are never used twice: deployments record the number their copy came
from, so an unpublished slug keeps its index, empty, for the count.
"""
import ipaddress
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from control import store
from control.settings import settings
from models.slices import SLUG, SliceSpec

LOCK = "library"


class LibraryError(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail
        super().__init__(detail)


def root() -> Path:
    return settings.root / "library" / "enclaves"


def _dir(slug: str) -> Path:
    """The slug's directory. The slug becomes a path: only an enclave's slug ever does."""
    if not isinstance(slug, str) or not re.fullmatch(SLUG, slug):
        raise LibraryError(404, f"No published enclave '{slug}'")
    return root() / slug


def _spec_file(slug: str, number: int) -> Path:
    return _dir(slug) / "versions" / f"{int(number)}.json"


def _mkdir(path: Path) -> None:
    """With every level it makes under the deployments root at 0700 (mkdir's mode is the last level's only)."""
    try:
        missing = []
        while not path.exists() and path != settings.root:
            missing.append(path)
            path = path.parent
        for d in reversed(missing):
            d.mkdir(mode=0o700, exist_ok=True)
    except OSError as e:
        raise store.failed(path, e) from None


def _index(slug: str) -> Optional[Dict]:
    return store.read_json(_dir(slug) / "index.json")


def _live(index: Optional[Dict]) -> bool:
    return bool(index and index.get("versions"))


def _may_change(index: Dict, username: str, admin: bool) -> bool:
    return admin or (index.get("publisher") is not None and index.get("publisher") == username)


def listing() -> List[Dict]:
    """Every published enclave's index, by slug."""
    try:
        slugs = sorted(d.name for d in root().iterdir() if re.fullmatch(SLUG, d.name))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as e:
        raise store.failed(root(), e) from None
    return [index for index in map(_index, slugs) if _live(index)]


def get(slug: str) -> Dict:
    index = _index(slug)
    if not _live(index):
        raise LibraryError(404, f"No published enclave '{slug}'")
    return index


def version(slug: str, number: int) -> Tuple[Dict, Dict]:
    """(the version's entry, its spec)."""
    entry = next((v for v in get(slug)["versions"] if v["number"] == number), None)
    spec = store.read_json(_spec_file(slug, number)) if entry else None
    if spec is None:
        raise LibraryError(404, f"No version {number} of the published enclave '{slug}'")
    return entry, spec


def _next(index: Optional[Dict], slug: str, username: str, admin: bool, digest: Optional[str]) -> int:
    if _live(index):
        if not _may_change(index, username, admin):
            raise LibraryError(403, f"'{slug}' was published by {index.get('publisher') or 'the server'}: only they and admins publish new versions "
                                    "of it. Publish yours under another name")
        same = next((v for v in index["versions"] if v["version"] == digest), None)
        if same:
            raise LibraryError(409, f"This is version {same['number']} of the published '{slug}' already")
    return int((index or {}).get("next") or 1)


def next_number(slug: str, username: str, admin: bool, digest: Optional[str] = None) -> int:
    """The number the slug's next version gets. 403 when the slug is someone else's, 409 when this
    very content is one of its versions already."""
    return _next(_index(slug), slug, username, admin, digest)


def publish(spec: SliceSpec, username: str, admin: bool, note: str, core: str, scope: str, deployment: str, owned: bool = True) -> Dict:
    """Publish the spec as its slug's next version; the version's entry. owned: False for the service
    token, whose slugs are the admins' alone: an account that happens to have its name gets nothing by it."""
    slug, digest = spec.slug, spec.version()
    with store.locked(LOCK):
        index = _index(slug)
        number = _next(index, slug, username, admin, digest)
        if not _live(index):
            # New, or unpublished as a whole since: it is this publisher's now, and the count goes on
            index = {"slug": slug, "publisher": username if owned else None, "versions": []}
        entry = {"number": number, "version": digest, "published_by": username,
                 "published": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note, "core": core, "scope": scope,
                 "deployment": deployment, "description": spec.description, "sites": len(spec.sites),
                 "hosts": sum(h.count or 1 for h in spec.hosts)}
        _mkdir(_dir(slug) / "versions")
        # The spec first: an index never names a version that has no spec
        store.write_json(_spec_file(slug, number), spec.canonical())
        store.write_json(_dir(slug) / "index.json", {**index, "next": number + 1, "versions": [*index["versions"], entry]})
    return entry


def unpublish(slug: str, number: Optional[int], username: str, admin: bool) -> List[int]:
    """Remove one version, or with no number the enclave; the numbers removed. Copies in deployments stay."""
    with store.locked(LOCK):
        index = get(slug)
        if not _may_change(index, username, admin):
            raise LibraryError(403, f"'{slug}' was published by {index.get('publisher') or 'the server'}: only they and admins unpublish it")
        gone = [v["number"] for v in index["versions"] if number is None or v["number"] == number]
        if not gone:
            raise LibraryError(404, f"No version {number} of the published enclave '{slug}'")
        # The index first: a version it still names always has its spec
        store.write_json(_dir(slug) / "index.json", {**index, "versions": [v for v in index["versions"] if v["number"] not in gone]})
        try:
            if number is None:
                shutil.rmtree(_dir(slug) / "versions")
            else:
                os.unlink(_spec_file(slug, number))
        except FileNotFoundError:
            pass
        except OSError as e:
            raise store.failed(_dir(slug), e) from None
    return gone


# ----- What a spec would share -----

SECRET_NAME = re.compile(r"passw|passphrase|secret|token|key|credential", re.IGNORECASE)
URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"']+", re.IGNORECASE)
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


def _address(value: Any) -> Optional[str]:
    """The URL or IP address in a value, when it has one."""
    if not isinstance(value, str):
        return None
    found = URL.search(value)
    if found:
        return found.group(0)
    for candidate in IPV4.findall(value):
        try:
            return str(ipaddress.IPv4Address(candidate))
        except ValueError:
            continue
    try:
        return str(ipaddress.ip_interface(value.strip()).ip) if ":" in value else None  # IPv6, with or without a prefix
    except ValueError:
        return None


def _walk(value: Any, name: str = "") -> Iterator[Tuple[str, Any]]:
    """(the key a value is under, the value) for the value and everything inside it."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v, name)
    else:
        yield name, value


def sensitive(spec: Dict) -> List[Dict]:
    """The role variables (the enclave's and each host's own), container environment variables and
    login users' passwords that look like secrets (by name) or
    like addresses of the site (a URL or an IP address in the value): what a publisher should look
    at before sharing the spec with everyone who signs in. One entry per variable and kind, with
    how many values inside it look so; an address is shown, a secret never."""
    variables = [(f"role_vars.{role}.{name}", name, value) for role, values in (spec.get("role_vars") or {}).items()
                 if isinstance(values, dict) for name, value in values.items()]
    for i, host in enumerate(spec.get("hosts") or []):
        variables += [(f"hosts[{i}].env.{name}", name, value) for name, value in (host.get("env") or {}).items()]
        variables += [(f"hosts[{i}].role_vars.{role}.{name}", name, value) for role, values in (host.get("role_vars") or {}).items()
                      if isinstance(values, dict) for name, value in values.items()]
        # A login user's password, when the spec has one (without, it is the deployment's router password, which no spec holds)
        if (host.get("login") or {}).get("password"):
            variables.append((f"hosts[{i}].login.password", "password", host["login"]["password"]))
    out = []
    for path, name, value in variables:
        inside = list(_walk(value, name))
        # A variable named like a secret is one whatever is inside it; otherwise the keys inside it say
        secrets = 1 if SECRET_NAME.search(name) and value not in (None, "", [], {}) else sum(
            1 for k, v in inside if SECRET_NAME.search(k) and v not in (None, ""))
        addresses = [a for a in (_address(v) for _, v in inside) if a]
        if secrets:
            out.append({"path": path, "kind": "secret", "value": None, "count": secrets})
        if addresses:
            out.append({"path": path, "kind": "address", "value": addresses[0][:200], "count": len(addresses)})
    return out
