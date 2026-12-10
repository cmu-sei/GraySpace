"""The credential of an enclave's desktop hosts (catalog images with the `desktop` feature).

websockify on a desktop listens on :6080 over management and, once configured, answers only
clients that send this host's HTTP Basic credential (ansible/roles/grayspace-host/tasks/desktop.yml).
The web UI's desktop proxy (routers/desktop.py) sends it, so the browser never sees it.

Passwords are derived, not stored: an HMAC of the instance ID and hostname under a key of the
deployment's, kept in its data directory (desktop.key, 0600, made on first use). Replacing the key
changes every desktop's password at its next configure.
"""

import base64
import hashlib
import hmac
import os
import secrets
from typing import Dict, Iterable, Optional

from models.capabilities import Image
from models.instances import Allocation
from services.slices import store

FEATURE = "desktop"
USER = "grayspace"
KEY_FILE = "desktop.key"


def _key() -> bytes:
    path = store.data_dir() / KEY_FILE
    try:
        return bytes.fromhex(path.read_text().strip())
    except FileNotFoundError:
        pass
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return bytes.fromhex(path.read_text().strip())
    key = secrets.token_bytes(32)
    with os.fdopen(fd, "w") as f:
        f.write(key.hex() + "\n")
    return key


def password(instance_id: str, hostname: str) -> str:
    """32 URL-safe characters, stable for the instance and host."""
    digest = hmac.new(_key(), f"grayspace-desktop/v1\0{instance_id}\0{hostname}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode()[:32]


def authorization(instance_id: str, hostname: str) -> str:
    """The Authorization header value websockify expects."""
    pair = f"{USER}:{password(instance_id, hostname)}".encode()
    return "Basic " + base64.b64encode(pair).decode()


def desktop_hosts(alloc: Allocation, images: Dict[str, Image]) -> Iterable[str]:
    for h in alloc.hosts:
        image = images.get(h.image)
        if h.managed and image is not None and FEATURE in image.features:
            yield h.hostname


def passwords(instance_id: str, alloc: Allocation, images: Dict[str, Image]) -> Dict[str, str]:
    """{hostname: password} for the instance's desktop hosts, for the Ansible vars."""
    return {h: password(instance_id, h) for h in desktop_hosts(alloc, images)}


def instance_of(hostname: str) -> Optional[str]:
    """The ID of the live instance a host belongs to, if any."""
    for record in store.live_instances():
        if record.allocation and any(h.hostname == hostname for h in record.allocation.hosts):
            return record.id
    return None


async def probe(ip: str, header: Optional[str], port: int = 6080) -> Optional[int]:
    """The HTTP status websockify answers a WebSocket upgrade with (101 when it connects), or None
    when nothing answers."""
    import websockets

    from services import mgmt_net

    try:
        sock = await mgmt_net.connect_async(ip, port, 10)
        async with websockets.connect(f"ws://{ip}:{port}", subprotocols=["binary"], open_timeout=10, sock=sock,
                                      extra_headers={"Authorization": header} if header else {}):
            return 101
    except websockets.InvalidStatusCode as e:
        return e.status_code
    except Exception:
        return None
