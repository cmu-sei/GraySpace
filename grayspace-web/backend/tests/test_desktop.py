"""Desktop credentials (services/slices/desktop.py) and the desktop proxy that sends them (routers/desktop.py)."""

import asyncio
import base64
import http
import os
import socket
import stat
import threading
import unittest
from unittest.mock import patch

import websockets
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from models.instances import InstanceRecord, SliceRef
from routers import desktop as desktop_router
from services.slices import desktop, render, store
from tests.isolation import isolate
from tests.test_slice_render import IMAGES, allocate


class Passwords(unittest.TestCase):
    def setUp(self):
        self.data = isolate(self)

    def test_stable_per_instance_and_host(self):
        first = desktop.password("i-1", "rc-desktop")
        self.assertEqual(len(first), 32)
        self.assertEqual(first, desktop.password("i-1", "rc-desktop"))
        self.assertNotEqual(first, desktop.password("i-1", "rc-other"))
        self.assertNotEqual(first, desktop.password("i-2", "rc-desktop"))

    def test_key_is_private_and_made_once(self):
        desktop.password("i-1", "h")
        key = self.data / desktop.KEY_FILE
        self.assertEqual(stat.S_IMODE(os.stat(key).st_mode), 0o600)
        before = key.read_text()
        desktop.password("i-1", "h")
        self.assertEqual(key.read_text(), before)

    def test_new_key_new_passwords(self):
        first = desktop.password("i-1", "h")
        (self.data / desktop.KEY_FILE).unlink()
        self.assertNotEqual(first, desktop.password("i-1", "h"))

    def test_authorization_is_basic(self):
        value = desktop.authorization("i-1", "h")
        self.assertTrue(value.startswith("Basic "))
        self.assertEqual(base64.b64decode(value[6:]).decode(), f"grayspace:{desktop.password('i-1', 'h')}")


class AnsibleVars(unittest.TestCase):
    def setUp(self):
        isolate(self)

    def test_only_desktop_hosts_get_a_password(self):
        _, alloc = allocate("residential-customer")
        passwords = desktop.passwords("i-1", alloc, IMAGES)
        desktops = [h.hostname for h in alloc.hosts if h.image == "grayspace-desktop"]
        self.assertTrue(desktops)
        self.assertEqual(sorted(passwords), sorted(desktops))
        hosts = render.ansible_vars(alloc, {}, [], None, {}, None, passwords)["slice_hosts"]
        for hostname, host in hosts.items():
            self.assertEqual(host.get("desktop_password"), passwords.get(hostname))

    def test_no_passwords_render_as_before(self):
        _, alloc = allocate("residential-customer")
        hosts = render.ansible_vars(alloc, {}, [], None, {})["slice_hosts"]
        self.assertFalse(any("desktop_password" in h for h in hosts.values()))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeWebsockify:
    """A websockify with BasicHTTPAuth: refuses the upgrade without the expected header, then echoes."""

    def __init__(self, expected):
        self.expected = expected
        self.port = _free_port()
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.set_event_loop(self.loop)

        async def check(path, headers):
            if self.expected is not None and headers.get("Authorization") != self.expected:
                return http.HTTPStatus.UNAUTHORIZED, [], b""
            return None

        async def echo(ws):
            async for message in ws:
                await ws.send(message)

        async def main():
            self.stop = asyncio.Event()
            async with websockets.serve(echo, "127.0.0.1", self.port, process_request=check, subprotocols=["binary"]):
                self.ready.set()
                await self.stop.wait()

        self.loop.run_until_complete(main())
        self.loop.close()

    def __enter__(self):
        self.thread.start()
        self.ready.wait(5)
        return self

    def __exit__(self, *exc):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(5)


class Proxy(unittest.TestCase):
    def setUp(self):
        isolate(self)
        _, self.alloc = allocate("residential-customer")
        self.hostname = next(h.hostname for h in self.alloc.hosts if h.image == "grayspace-desktop")
        now = store.now()
        store.save_instance(InstanceRecord(id="i-1", slice=SliceRef(slug="residential-customer", version="1"), state="ready",
                                           created=now, updated=now, allocation=self.alloc))
        for name, value in {"get_container_by_hostname": {"name": self.hostname, "status": "running"},
                            "get_container_management_ip": "127.0.0.1"}.items():
            p = patch.object(desktop_router.proxmox_client, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()
        app.include_router(desktop_router.router)
        self.client = TestClient(app)

    def connect(self, server):
        with patch.object(desktop_router, "WEBSOCKIFY_PORT", server.port):
            with self.client.websocket_connect(f"/ws/desktop/{self.hostname}") as ws:
                ws.send_bytes(b"RFB")
                return ws.receive_bytes()

    def test_sends_the_hosts_credential(self):
        with FakeWebsockify(desktop.authorization("i-1", self.hostname)) as server:
            self.assertEqual(self.connect(server), b"RFB")

    def test_rejected_credential_closes_with_its_own_code(self):
        with FakeWebsockify("Basic d3Jvbmc=") as server:
            with self.assertRaises(WebSocketDisconnect) as caught:
                self.connect(server)
        self.assertEqual(caught.exception.code, 4005)

    def test_host_outside_an_instance_gets_no_header(self):
        with store.update_instance("i-1") as r:
            r.allocation = None
        with FakeWebsockify(None) as server:
            self.assertEqual(self.connect(server), b"RFB")



class Probe(unittest.TestCase):
    def test_reports_the_upgrade_status(self):
        expected = "Basic Z3JheXNwYWNlOng="
        with FakeWebsockify(expected) as server:
            self.assertEqual(asyncio.run(desktop.probe("127.0.0.1", None, server.port)), 401)
            self.assertEqual(asyncio.run(desktop.probe("127.0.0.1", expected, server.port)), 101)
        self.assertIsNone(asyncio.run(desktop.probe("127.0.0.1", None, _free_port())))


if __name__ == "__main__":
    unittest.main()
