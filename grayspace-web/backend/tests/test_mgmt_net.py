"""Reaching guests through a Proxmox connection's management proxy (services/mgmt_net.py): the
SOCKS5 client, and each of the server's connections to guests through it (SSH, Prometheus, desktops,
the wait for SSH) or directly without one."""
import asyncio
import json
import socket
import socketserver
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

from config import settings
from services import mgmt_net


def _recv(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


class Socks5(socketserver.ThreadingTCPServer):
    """A SOCKS5 proxy without authentication, as wstunnel's client is: it connects before it replies,
    and refuses the ports in refused (as its rules would) with reply 2."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, refused=(), want_auth=False):
        self.requests, self.refused, self.want_auth = [], set(refused), want_auth
        super().__init__(("127.0.0.1", 0), Socks5Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"socks5://127.0.0.1:{self.server_address[1]}"


class Socks5Handler(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        _, count = _recv(s, 2)
        methods = _recv(s, count)
        if self.server.want_auth or 0 not in methods:
            s.sendall(b"\x05\xff")
            return
        s.sendall(b"\x05\x00")
        _, cmd, _, kind = _recv(s, 4)
        if kind == 1:
            host = socket.inet_ntoa(_recv(s, 4))
        elif kind == 3:
            host = _recv(s, _recv(s, 1)[0]).decode()
        else:
            host = socket.inet_ntop(socket.AF_INET6, _recv(s, 16))
        port = int.from_bytes(_recv(s, 2), "big")
        self.server.requests.append((host, port))
        if port in self.server.refused:
            s.sendall(b"\x05\x02\x00\x01" + bytes(6))
            return
        try:
            upstream = socket.create_connection(("127.0.0.1", port), timeout=5)
        except OSError:
            s.sendall(b"\x05\x05\x00\x01" + bytes(6))
            return
        s.sendall(b"\x05\x00\x00\x01" + bytes(6))
        upstream.settimeout(None)

        def pump(a, b):
            try:
                while True:
                    data = a.recv(65536)
                    if not data:
                        break
                    b.sendall(data)
            except OSError:
                pass
            finally:
                for x in (a, b):
                    try:
                        x.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        t = threading.Thread(target=pump, args=(upstream, s), daemon=True)
        t.start()
        pump(s, upstream)
        t.join(5)
        upstream.close()


class Echo(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, greeting=b""):
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    if greeting:
                        self.request.sendall(greeting)
                    while data := self.request.recv(1024):
                        self.request.sendall(data)
                except OSError:  # a probe that only connects
                    pass

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self):
        return self.server_address[1]


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Case(unittest.TestCase):
    def proxied(self, url):
        p = patch.object(settings, "mgmt_proxy", url)
        p.start()
        self.addCleanup(p.stop)

    def server(self, server):
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server


class Parse(unittest.TestCase):
    def test_socks5_host_and_port_only(self):
        self.assertEqual(mgmt_net.parse("socks5://127.0.0.1:1080"), ("127.0.0.1", 1080))
        self.assertEqual(mgmt_net.parse(" socks5://tunnel.local:1080/ "), ("tunnel.local", 1080))
        for bad in ("http://127.0.0.1:1080", "socks5://127.0.0.1", "socks4://h:1", "socks5://u:p@h:1080", "socks5://h:1080/x",
                    "127.0.0.1:1080", "socks5://h:99999", ""):
            with self.assertRaises(ValueError, msg=bad):
                mgmt_net.parse(bad)

    def test_unset_is_direct(self):
        with patch.object(settings, "mgmt_proxy", None):
            self.assertIsNone(mgmt_net.proxy())
            self.assertIsNone(mgmt_net.httpx_proxy())
            self.assertEqual(mgmt_net.describe(), "directly")
        with patch.object(settings, "mgmt_proxy", "  "):
            self.assertIsNone(mgmt_net.proxy())


class Connect(Case):
    def test_through_the_proxy(self):
        echo, proxy = self.server(Echo(b"SSH-2.0-test\r\n")), self.server(Socks5())
        self.proxied(proxy.url)
        with mgmt_net.connect("127.0.0.1", echo.port, 5) as sock:
            self.assertEqual(_recv(sock, 14), b"SSH-2.0-test\r\n")
            sock.sendall(b"ping")
            self.assertEqual(_recv(sock, 4), b"ping")
            self.assertIsNone(sock.gettimeout())
        self.assertEqual(proxy.requests, [("127.0.0.1", echo.port)])
        self.assertEqual(mgmt_net.httpx_proxy(), proxy.url)
        self.assertIn("SOCKS5 proxy 127.0.0.1", mgmt_net.describe())

    def test_a_host_name_goes_to_the_proxy(self):
        echo, proxy = self.server(Echo()), self.server(Socks5())
        self.proxied(proxy.url)
        mgmt_net.connect("localhost", echo.port, 5).close()
        self.assertEqual(proxy.requests, [("localhost", echo.port)])

    def test_directly_without_one(self):
        echo = self.server(Echo(b"hi"))
        self.proxied(None)
        with mgmt_net.connect("127.0.0.1", echo.port, 5) as sock:
            self.assertEqual(_recv(sock, 2), b"hi")

    def test_the_proxys_refusal_is_an_oserror(self):
        proxy = self.server(Socks5(refused={9}))
        self.proxied(proxy.url)
        with self.assertRaisesRegex(OSError, "not allowed by the proxy's rules"):
            mgmt_net.connect("127.0.0.1", 9, 5)
        with self.assertRaisesRegex(OSError, "connection refused"):
            mgmt_net.connect("127.0.0.1", closed_port(), 5)

    def test_a_proxy_that_wants_authentication(self):
        proxy = self.server(Socks5(want_auth=True))
        self.proxied(proxy.url)
        with self.assertRaisesRegex(OSError, "wants authentication"):
            mgmt_net.connect("127.0.0.1", 22, 5)

    def test_no_proxy_listening(self):
        self.proxied(f"socks5://127.0.0.1:{closed_port()}")
        with self.assertRaises(OSError):
            mgmt_net.connect("127.0.0.1", 22, 5)

    def test_answers(self):
        echo, proxy = self.server(Echo()), self.server(Socks5())
        self.proxied(proxy.url)
        self.assertTrue(asyncio.run(mgmt_net.answers("127.0.0.1", echo.port, 2)))
        self.assertFalse(asyncio.run(mgmt_net.answers("127.0.0.1", closed_port(), 2)))
        self.proxied(None)
        self.assertTrue(asyncio.run(mgmt_net.answers("127.0.0.1", echo.port, 2)))
        self.assertFalse(asyncio.run(mgmt_net.answers("127.0.0.1", closed_port(), 2)))

    def test_check_proxy(self):
        proxy = self.server(Socks5())
        self.assertEqual(asyncio.run(mgmt_net.check_proxy(proxy.url)), (True, f"The management proxy 127.0.0.1:{proxy.server_address[1]} answers SOCKS5"))
        ok, message = asyncio.run(mgmt_net.check_proxy(f"socks5://127.0.0.1:{closed_port()}"))
        self.assertFalse(ok)
        self.assertIn("Connection refused", message)
        auth = self.server(Socks5(want_auth=True))
        self.assertEqual(asyncio.run(mgmt_net.check_proxy(auth.url))[0], False)
        echo = self.server(Echo(b"not socks"))
        ok, message = asyncio.run(mgmt_net.check_proxy(f"socks5://127.0.0.1:{echo.port}"))
        self.assertEqual((ok, "doesn't speak SOCKS5" in message), (False, True))


class Callers(Case):
    def test_ssh_connects_through_it(self):
        from services import ssh_client as module

        sock = object()
        client = MagicMock()
        stdout = MagicMock()
        stdout.channel.recv_exit_status.return_value = 0
        stdout.read.return_value = b"ok"
        client.exec_command.return_value = (None, stdout, MagicMock(read=MagicMock(return_value=b"")))
        ssh = module.SSHClient()
        with patch.object(module.paramiko, "SSHClient", return_value=client), patch.object(ssh, "_load_key", return_value="key"), \
             patch.object(module.mgmt_net, "connect", return_value=sock) as connect:
            self.assertEqual(asyncio.run(ssh.execute_command("10.0.0.5", "true", timeout=7)), (0, "ok", ""))
            session = ssh.create_interactive_session("10.0.0.6")
            asyncio.run(session.connect())
        self.assertEqual(connect.call_args_list[0].args, ("10.0.0.5", 22, 7))
        self.assertEqual(connect.call_args_list[1].args, ("10.0.0.6", 22, 30))
        self.assertTrue(all(c.kwargs["sock"] is sock for c in client.connect.call_args_list))

    def test_prometheus_through_it(self):
        class Prometheus(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"status": "success", "data": {"result": []}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        http = HTTPServer(("127.0.0.1", 0), Prometheus)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        proxy = self.server(Socks5())
        self.proxied(proxy.url)
        from services.prometheus_client import PrometheusClient

        async def query():
            with patch.object(settings, "prometheus_url", f"http://127.0.0.1:{http.server_address[1]}"):
                client = PrometheusClient()
            try:
                return await client.query("up")
            finally:
                await client.close()

        self.assertEqual(asyncio.run(query()), {"result": []})
        self.assertEqual(proxy.requests, [("127.0.0.1", http.server_address[1])])

    def test_a_desktop_through_it(self):
        import websockets

        from services.slices import desktop

        proxy = self.server(Socks5())
        self.proxied(proxy.url)

        async def run():
            async def handler(ws, *_):
                await ws.close()

            async with websockets.serve(handler, "127.0.0.1", 0, subprotocols=["binary"]) as server:
                port = server.sockets[0].getsockname()[1]
                return await desktop.probe("127.0.0.1", "Basic x", port), port

        status, port = asyncio.run(run())
        self.assertEqual(status, 101)
        self.assertEqual(proxy.requests, [("127.0.0.1", port)])
        # Nothing there: no answer, as directly
        self.assertIsNone(asyncio.run(desktop.probe("127.0.0.1", None, closed_port())))

    def test_the_wait_for_ssh_through_it(self):
        from services.slices import stages

        echo, proxy = self.server(Echo()), self.server(Socks5())
        self.proxied(proxy.url)
        self.assertTrue(asyncio.run(stages._port_open("127.0.0.1", echo.port, 2)))
        self.assertFalse(asyncio.run(stages._port_open("127.0.0.1", closed_port(), 2)))
        self.assertEqual(proxy.requests[0], ("127.0.0.1", echo.port))


if __name__ == "__main__":
    unittest.main()
