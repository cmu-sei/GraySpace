"""A Prometheus that is down or doesn't answer (services/prometheus_client.py, services/base_service.py):
the core's health still answers in time, BGP unknown; a failure is logged once, as one line, and
queries pause for RETRY_AFTER seconds instead of each waiting for it.

Run from grayspace-web/backend: python -m unittest discover -s tests -t .
"""
import asyncio
import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import AsyncMock, patch

from config import settings
from services import base_service, prometheus_client as module
from services.prometheus_client import PrometheusClient
from tests.test_mgmt_net import Socks5, closed_port

TFVARS = {"routers": {"lum-sfr": {}, "lum-chi": {}}, "base": {"name": "grayspace/2026.11", "csv_sha256": "ab" * 32, "scope": "full"}}
RUNNING = [{"name": "lum-sfr", "status": "running"}, {"name": "lum-chi", "status": "running"}]
PEERS = {"status": "success", "data": {"result": [
    {"metric": {"instance": "lum-sfr:9342", "peer": "6.0.0.2"}, "value": [0, "1"]},
    {"metric": {"instance": "lum-chi:9342", "peer": "6.0.0.1"}, "value": [0, "1"]},
]}}


class Silent:
    """Takes connections and never answers, as a guest whose port the firewall drops, or a proxy
    that waits for one, looks to the client."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.held = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                self.held.append(self.sock.accept()[0])
            except OSError:
                return

    @property
    def url(self):
        return f"http://127.0.0.1:{self.sock.getsockname()[1]}"

    def close(self):
        self.sock.close()
        for s in self.held:
            s.close()


class Prometheus:
    def __init__(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.queries += 1
                body = json.dumps(PEERS).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.queries = 0
        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class Case(unittest.TestCase):
    def client(self, url, proxy=None):
        """A client as a worker makes it: the URL and proxy from its settings."""
        with patch.object(settings, "prometheus_url", url), patch.object(settings, "mgmt_proxy", proxy):
            return PrometheusClient()

    def core(self, client, **kwargs):
        """The core's health as GET /api/v1/core and the summary ask for it, with this client, and
        how long it took."""
        async def run():
            started = time.monotonic()
            try:
                with patch.object(base_service, "prometheus_client", client):
                    return await base_service.get_deployed_base(**kwargs), time.monotonic() - started
            finally:
                await client.close()

        with patch.object(base_service.topology_service, "tfvars_data", TFVARS), \
             patch.object(base_service.proxmox_client, "get_deployment_containers", return_value=RUNNING):
            return asyncio.run(run())


class CoreHealth(Case):
    def test_a_prometheus_that_doesnt_answer_is_unknown_in_time(self):
        silent = Silent()
        self.addCleanup(silent.close)
        with self.assertLogs("services.base_service", "INFO") as logs:
            health, took = self.core(self.client(silent.url))
        # The control plane waits 5s for the summary: well within it, routers still counted
        self.assertLess(took, base_service.BGP_WAIT + 1)
        self.assertEqual(health.status, "unknown")
        self.assertIsNone(health.bgp.total)
        self.assertEqual(health.routers.running, 2)
        self.assertIn("BGP health is unknown", logs.output[0])

    def test_one_that_answers_is_healthy(self):
        prometheus = Prometheus()
        self.addCleanup(prometheus.close)
        health, _ = self.core(self.client(prometheus.url))
        self.assertEqual((health.status, health.bgp.total, health.bgp.established), ("healthy", 2, 2))

    def test_the_deploys_check_waits_for_it(self):
        async def slow():
            await asyncio.sleep(0.3)
            return []

        client = self.client("http://127.0.0.1:1")
        with patch.object(base_service, "BGP_WAIT", 0.05), patch.object(client, "get_bgp_peer_states", side_effect=slow) as peers:
            health, took = self.core(client, bgp_wait=None)
        self.assertGreaterEqual(took, 0.3)
        self.assertEqual(peers.await_count, 1)

    def test_callers_share_the_query_that_runs(self):
        async def run():
            gate = asyncio.Event()

            async def peers():
                await gate.wait()
                return [{"router": "lum-sfr", "peer_address": "6.0.0.2", "state": "up"}]

            mock = AsyncMock(side_effect=peers)
            with patch.object(base_service.prometheus_client, "get_bgp_peer_states", mock), patch.object(base_service, "_bgp_task", None):
                first = await asyncio.gather(*(base_service._bgp_health_within(0.05) for _ in range(3)))
                # Still running after the callers gave up: the next caller gets its answer
                gate.set()
                later = await base_service._bgp_health_within(1)
            return mock.await_count, first, later

        count, first, later = asyncio.run(run())
        self.assertEqual(count, 1)
        self.assertTrue(all(b.total is None for b in first))
        self.assertEqual(later.total, 1)


class Unreachable(Case):
    def test_logged_once_without_a_traceback_and_then_paused(self):
        proxy = Socks5(refused={9090})
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        client = self.client("http://127.0.0.1:9090", proxy.url)

        async def run():
            try:
                return [await client.query("up") for _ in range(3)]
            finally:
                await client.close()

        with self.assertLogs("services.prometheus_client", "WARNING") as logs:
            self.assertEqual(asyncio.run(run()), [None, None, None])
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertIn("isn't answering", logs.output[0])
        self.assertIn("ProxyError", logs.output[0])
        # One request to the proxy: the others were answered "no data" without asking
        self.assertEqual(proxy.requests, [("127.0.0.1", 9090)])
        self.assertFalse(client.available())

    def test_asked_again_after_the_pause_or_a_reset_and_its_return_is_logged(self):
        prometheus = Prometheus()
        self.addCleanup(prometheus.close)
        client = self.client(f"http://127.0.0.1:{closed_port()}")

        async def run():
            try:
                self.assertIsNone(await client.query("up"))
                self.assertFalse(client.available())
                client.base_url = prometheus.url  # as the refresh stage does
                client.reset()
                self.assertTrue(client.available())
                with self.assertLogs("services.prometheus_client", "INFO") as logs:
                    result = await client.query("up")
                self.assertIn("answers again", logs.output[0])
                self.assertEqual(len(result["result"]), 2)

                prometheus.close()
                self.assertIsNone(await client.query("up"))
                with patch.object(module.time, "monotonic", return_value=time.monotonic() + module.RETRY_AFTER + 1):
                    self.assertTrue(client.available())
                client.reset()
                self.assertTrue(client.available())
            finally:
                await client.close()

        asyncio.run(run())
        self.assertEqual(prometheus.queries, 1)

    def test_an_error_answer_doesnt_pause_it(self):
        class Error(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(503)
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"busy")

            def log_message(self, *args):
                pass

        http = HTTPServer(("127.0.0.1", 0), Error)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        client = self.client(f"http://127.0.0.1:{http.server_address[1]}")

        async def run():
            try:
                with self.assertLogs("services.prometheus_client", "ERROR"):
                    self.assertIsNone(await client.query("up"))
                return client.available()
            finally:
                await client.close()

        self.assertTrue(asyncio.run(run()))


class ProxmoxCertificateWarning(unittest.TestCase):
    def test_not_repeated_on_every_request(self):
        import warnings

        import urllib3

        from services import proxmox_client

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("default")
            proxmox_client.quiet_unverified_warnings()
            warnings.warn("unverified", urllib3.exceptions.InsecureRequestWarning)
        self.assertEqual(caught, [])


if __name__ == "__main__":
    unittest.main()
