"""Opening a desktop through Player (control/desktop_access.py, proxy.through_player, GET
/api/v1/deployments/{id}/desktops/{hostname}): a Keycloak user on a Player team that sees a desktop
opens it, and nothing else of the deployment."""

import asyncio
import threading
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import uvicorn
from fastapi import FastAPI, WebSocket
from starlette.websockets import WebSocketDisconnect

from control import audit, desktop_access, registry, users
from control.models import CreateDeployment
from services import crucible_api
from tests.test_control_access import Base, wait_for

VIEW = {"view": "d1-grayspace", "view_id": "view-1", "team_ids": {"Blue": "team-b", "Red": "team-r"}, "guests": ["res-desktop", "lum-chi"],
        "desktops": {"res-desktop": ["team-b"]}}
CFG = {"player_api_url": "https://crucible.example/player/api", "token_url": "https://kc.example/token", "client_id": "tf", "username": "svc",
       "password": "x", "client_scopes": ""}


def player_worker(test, deployment_id: str, view):
    """A worker with a Player view (GET /api/v1/player) whose websockets say who reached them."""
    app = FastAPI()
    test.player_reads = 0

    @app.get("/api/v1/player")
    async def get_view():
        test.player_reads += 1
        return view

    @app.websocket("/{path:path}")
    async def ws(websocket: WebSocket, path: str):
        await websocket.accept()
        await websocket.send_json({"path": "/" + path, "user": websocket.headers.get("x-grayspace-user")})
        await websocket.close()

    server = uvicorn.Server(uvicorn.Config(app, uds=str(registry.socket_path(deployment_id)), log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    test.addCleanup(thread.join, 5)
    test.addCleanup(setattr, server, "should_exit", True)
    assert wait_for(lambda: server.started)


class ThroughPlayer(Base):
    def setUp(self):
        super().setUp()
        desktop_access.clear()
        self.addCleanup(desktop_access.clear)
        record = registry.create(CreateDeployment(id="d1"), owner="bob")
        registry._write(registry.directory("d1") / "deployment.json", {**record, "options": {**(record.get("options") or {}), "player": True}})
        player_worker(self, "d1", VIEW)
        users.upsert_oidc("kate", "sub-kate", "https://kc.example/realms/crucible")
        users.upsert_oidc("ted", "sub-ted", "https://kc.example/realms/crucible")
        self.teams = AsyncMock(side_effect=lambda cfg, sub, view_id: [{"id": "team-b", "name": "Blue"}] if sub == "sub-kate" else [])
        for p in (patch.object(crucible_api, "user_teams", self.teams), patch.object(crucible_api, "from_env", return_value=CFG)):
            p.start()
            self.addCleanup(p.stop)

    def token(self, username):
        return users.create_session(username)[0]

    def open(self, path, token):
        with self.client.websocket_connect(f"/deployments/d1/{path}?token={token}") as ws:
            return ws.receive_json()

    def test_a_player_team_member_opens_the_desktop_and_nothing_else(self):
        kate = self.token("kate")
        self.assertEqual(self.open("ws/desktop/res-desktop", kate), {"path": "/ws/desktop/res-desktop", "user": "kate"})
        self.teams.assert_awaited_with(CFG, "sub-kate", "view-1")
        for path in ("ws/console/res-desktop", "ws/desktop/lum-chi", "ws/desktop/res-desktop/x", "ws"):
            with self.assertRaises(WebSocketDisconnect, msg=path):
                self.open(path, kate)
        headers = {"Authorization": f"Bearer {kate}"}
        self.assertEqual(self.client.get("/deployments/d1/api/v1/core", headers=headers).status_code, 404)
        self.assertNotIn("d1", [d["id"] for d in self.client.get("/api/v1/deployments", headers=headers).json()])
        entry = audit.entries(deployment="d1", user="kate")[0]
        self.assertEqual((entry["method"], entry["path"], entry["status"]), ("WS", "/deployments/d1/ws/desktop/res-desktop", 101))

    def test_others_are_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            self.open("ws/desktop/res-desktop", self.token("ted"))  # on no team that sees it
        with self.assertRaises(WebSocketDisconnect):
            self.open("ws/desktop/res-desktop", self.token("uma"))  # a local account: Player doesn't know it
        users.update("kate", disabled=True)
        with self.assertRaises(WebSocketDisconnect):
            self.open("ws/desktop/res-desktop", self.token("kate"))

    def test_answers_are_kept_a_while_and_failures_never(self):
        kate = self.token("kate")
        self.open("ws/desktop/res-desktop", kate)
        self.open("ws/desktop/res-desktop", kate)
        self.assertEqual((self.teams.await_count, self.player_reads), (1, 1))
        desktop_access.clear()
        self.teams.side_effect = crucible_api.CrucibleError("Player is down")
        with self.assertRaises(WebSocketDisconnect):
            self.open("ws/desktop/res-desktop", kate)
        self.teams.side_effect = lambda cfg, sub, view_id: [{"id": "team-b"}]
        self.assertEqual(self.open("ws/desktop/res-desktop", kate)["user"], "kate")

    def test_without_the_player_option_nobody_gets_in_through_player(self):
        record = registry.get("d1")
        registry._write(registry.directory("d1") / "deployment.json", {**record, "options": {"player": False}})
        with self.assertRaises(WebSocketDisconnect):
            self.open("ws/desktop/res-desktop", self.token("kate"))
        self.teams.assert_not_awaited()

    def test_the_page_asks_whether_it_may_open_the_desktop(self):
        get = lambda who, host="res-desktop": self.client.get(f"/api/v1/deployments/d1/desktops/{host}",
                                                              headers={"Authorization": f"Bearer {self.token(who)}"})
        r = get("kate")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({k: r.json()[k] for k in ("deployment", "name", "hostname", "access")},
                         {"deployment": "d1", "name": "d1", "hostname": "res-desktop", "access": "player"})
        self.assertEqual(get("bob").json()["access"], "deployment")
        self.assertEqual(get("bob", "lum-chi").json()["access"], "deployment")  # whether it is a desktop is the worker's to say
        self.assertEqual(get("kate", "lum-chi").status_code, 404)
        self.assertEqual(get("ted").status_code, 404)
        self.assertEqual(self.client.get("/api/v1/deployments/nope/desktops/res-desktop",
                                         headers={"Authorization": f"Bearer {self.token('kate')}"}).status_code, 404)


class UserTeams(unittest.TestCase):
    def ask(self, status, body):
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.host == "kc.example":
                return httpx.Response(200, json={"access_token": "tok"})
            return httpx.Response(status, json=body)

        real = httpx.AsyncClient
        with patch.object(crucible_api.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), timeout=5)):
            return asyncio.run(crucible_api.user_teams(CFG, "sub-kate", "view-1")), requests

    def test_a_users_teams_in_the_view(self):
        teams, requests = self.ask(200, [{"id": "team-b", "name": "Blue"}, "junk"])
        self.assertEqual(teams, [{"id": "team-b", "name": "Blue"}])
        self.assertEqual(str(requests[-1].url), "https://crucible.example/player/api/users/sub-kate/views/view-1/teams")
        self.assertEqual(requests[-1].headers["authorization"], "Bearer tok")

    def test_a_user_player_doesnt_know_is_on_no_team_and_other_errors_raise(self):
        self.assertEqual(self.ask(404, {})[0], [])
        with self.assertRaises(crucible_api.CrucibleError):
            self.ask(500, {})
