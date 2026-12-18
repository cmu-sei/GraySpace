"""The library of published enclaves (control/library.py, library_api.py): its files, who may do
what, publishing from a deployment and copying into one.

The deployments' workers are the real enclave routes on their sockets, each with a store of its
own, so the tests see what the control plane asks of a worker and what the worker makes of it.
"""

import copy
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI

from config import settings as worker_settings
from control import library, registry
from control.models import CreateDeployment
from control.settings import settings
from control.store import StorageError
from models.slices import SliceSpec
from routers import slices
from services.slices import service, store
from tests import AUTH, REPO
from tests.test_control_access import PASSWORD, Base, wait_for
from tests.test_slice_plan import MINIMAL

TFVARS = json.loads((REPO / "tests" / "golden" / "tfvars-full.json").read_text())
CORE = "grayspace/2026.11"
EIO = OSError(5, "Input/output error")
# The worker stores are one process's here: one request at a time has the data directory
_one_worker = threading.Lock()


def spec(**changes) -> SliceSpec:
    return SliceSpec.model_validate({**copy.deepcopy(MINIMAL), **changes})


class Worker:
    """A deployment's worker: the enclave routes over its own store, and its draft's core."""

    def __init__(self, test, deployment_id: str, core=CORE):
        self.data = Path(tempfile.mkdtemp(prefix="grayspace-library-"))
        test.addCleanup(shutil.rmtree, self.data, True)
        self.core, self.requests = core, []
        app = FastAPI()
        app.include_router(slices.router)

        @app.get("/api/v1/draft")
        async def draft():
            return {"core": {"version": self.core, "scope": "full"} if self.core else None, "enclaves": []}

        async def with_store(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            headers = {k.decode(): v.decode() for k, v in scope["headers"]}
            self.requests.append((scope["method"], scope["path"], headers.get("authorization"), headers.get("x-grayspace-user")))
            with _one_worker, patch.object(worker_settings, "data_path", str(self.data)):
                await app(scope, receive, send)

        server = uvicorn.Server(uvicorn.Config(with_store, uds=str(registry.socket_path(deployment_id)), log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        test.addCleanup(thread.join, 5)
        test.addCleanup(setattr, server, "should_exit", True)
        assert wait_for(lambda: server.started)

    def put(self, s: SliceSpec, library_ref=None) -> str:
        with _one_worker, patch.object(worker_settings, "data_path", str(self.data)):
            return store.put_slice(s, library_ref)[0]

    def enclaves(self):
        with _one_worker, patch.object(worker_settings, "data_path", str(self.data)):
            return {s.slug: s for s in store.list_slices()}


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        p = patch.object(type(settings), "root", property(lambda _: self.root))
        p.start()
        self.addCleanup(p.stop)

    def publish(self, s=None, user="bob", admin=False, note=""):
        return library.publish(s or spec(), user, admin, note, CORE, "full", "d1")

    def test_versions_are_numbered_and_a_number_is_never_used_twice(self):
        first = self.publish(note="the first")
        self.assertEqual((first["number"], first["version"], first["published_by"], first["core"], first["deployment"], first["note"]),
                         (1, spec().version(), "bob", CORE, "d1", "the first"))
        self.assertEqual((first["sites"], first["hosts"]), (1, 1))
        self.assertEqual(self.publish(spec(description="v2"))["number"], 2)
        entry, stored = library.version("test-bank", 2)
        self.assertEqual((entry["number"], SliceSpec.model_validate(stored).version()), (2, entry["version"]))
        self.assertEqual(library.unpublish("test-bank", 2, "bob", False), [2])
        self.assertEqual(self.publish(spec(description="v3"))["number"], 3)
        self.assertEqual([v["number"] for v in library.get("test-bank")["versions"]], [1, 3])
        with self.assertRaises(library.LibraryError) as e:
            library.version("test-bank", 2)
        self.assertEqual(e.exception.status, 404)
        # Unpublished as a whole, the slug is free for anyone, and its count goes on: a deployment's
        # copy of version 1 is never mistaken for a later one
        self.assertEqual(library.unpublish("test-bank", None, "bob", False), [1, 3])
        self.assertEqual(library.listing(), [])
        self.assertEqual(list((library.root() / "test-bank").iterdir()), [library.root() / "test-bank" / "index.json"])
        again = self.publish(user="carol")
        self.assertEqual((again["number"], library.get("test-bank")["publisher"]), (4, "carol"))

    def test_a_slug_is_its_publishers(self):
        self.publish()
        with self.assertRaises(library.LibraryError) as e:
            self.publish(spec(description="carol's"), user="carol")
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(library.LibraryError) as e:
            library.unpublish("test-bank", 1, "carol", False)
        self.assertEqual(e.exception.status, 403)
        # An admin's version doesn't make it the admin's
        self.assertEqual(self.publish(spec(description="alice's"), user="alice", admin=True)["number"], 2)
        self.assertEqual(library.get("test-bank")["publisher"], "bob")
        self.assertEqual(library.unpublish("test-bank", 1, "alice", True), [1])

    def test_the_same_content_isnt_published_twice(self):
        self.publish()
        with self.assertRaises(library.LibraryError) as e:
            self.publish()
        self.assertEqual((e.exception.status, "version 1" in e.exception.detail), (409, True))
        self.assertEqual(library.next_number("test-bank", "bob", False, spec(description="new").version()), 2)

    def test_nobody_else_reads_the_files(self):
        self.publish()
        slug = library.root() / "test-bank"
        for d in (self.root / "library", library.root(), slug, slug / "versions"):
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700, d)
        for f in (slug / "index.json", slug / "versions" / "1.json"):
            self.assertEqual(os.stat(f).st_mode & 0o777, 0o600, f)

    def test_a_slug_is_never_a_path(self):
        self.publish()
        (self.root / "users.json").write_text("{}")
        for bad in ("..", "../users", "test-bank/..", "Test-Bank", "", "a" * 64, "test-bank\n"):
            for fn in (library.get, lambda s: library.version(s, 1), lambda s: library.unpublish(s, None, "alice", True)):
                with self.assertRaises(library.LibraryError, msg=bad) as e:
                    fn(bad)
                self.assertEqual(e.exception.status, 404)
        self.assertTrue((self.root / "users.json").exists())
        self.assertEqual(len(library.listing()), 1)
        # A directory someone else put there isn't a published enclave
        (library.root() / "Not A Slug").mkdir()
        self.assertEqual([i["slug"] for i in library.listing()], ["test-bank"])

    def test_publishing_at_once_gives_each_its_own_number(self):
        numbers, errors = [], []

        def one(i):
            try:
                numbers.append(self.publish(spec(description=f"version {i}"))["number"])
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=one, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(numbers), list(range(1, 13)))
        index = library.get("test-bank")
        self.assertEqual(([v["number"] for v in index["versions"]], index["next"]), (list(range(1, 13)), 13))
        for v in index["versions"]:
            self.assertEqual(SliceSpec.model_validate(library.version("test-bank", v["number"])[1]).version(), v["version"])

    def test_storage_that_fails_is_an_error_never_an_empty_library(self):
        self.publish()
        with patch.object(Path, "read_text", side_effect=EIO), self.assertLogs("control.store", "ERROR"):
            for read in (library.listing, lambda: library.get("test-bank"), lambda: library.version("test-bank", 1)):
                with self.assertRaises(StorageError):
                    read()
            # Not published over an index that couldn't be read, as a first version would be
            with self.assertRaises(StorageError):
                self.publish(spec(description="v2"))
        with patch.object(Path, "iterdir", side_effect=EIO), self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            library.listing()
        (library.root() / "test-bank" / "index.json").write_text("{not json")
        with self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            library.listing()

    def test_a_failed_write_leaves_the_library_as_it_was(self):
        self.publish()
        before = library.get("test-bank")
        with patch.object(os, "replace", side_effect=EIO), self.assertLogs("control.store", "ERROR"):
            with self.assertRaises(StorageError):
                self.publish(spec(description="v2"))
            with self.assertRaises(StorageError):
                library.unpublish("test-bank", 1, "bob", False)
        self.assertEqual(library.get("test-bank"), before)
        self.assertEqual(library.version("test-bank", 1)[0]["number"], 1)
        self.assertEqual(self.publish(spec(description="v2"))["number"], 2)

    def test_what_looks_like_a_secret_or_an_address(self):
        found = library.sensitive({
            "role_vars": {
                "ghosts-client": {"client_url": "http://10.4.0.20/ghosts.tar.gz", "api_url": "https://ghosts.site.example:5000/api",
                                  "api_host": "192.0.2.20", "executable": "Ghosts.Client.Universal",
                                  "timeline": {"handlers": [{"urls": ["http://a.example", "http://b.example"], "apiToken": "abc"}]}},
                "ad-dc": {"realm": "corp.example.com", "admin_password": "hunter2", "empty_secret": "", "ssh_keys": ["k1", "k2"]},
                "web": {"listen": "fd00::1/64", "release": "v1.2.3", "workers": 4},
            },
            "hosts": [{"name": "a", "env": {}}, {"name": "db", "env": {"POSTGRES_PASSWORD": "x", "PEER": "db at 10.0.0.9:5432"}}],
        })
        self.assertEqual(found, [
            {"path": "role_vars.ghosts-client.client_url", "kind": "address", "value": "http://10.4.0.20/ghosts.tar.gz", "count": 1},
            {"path": "role_vars.ghosts-client.api_url", "kind": "address", "value": "https://ghosts.site.example:5000/api", "count": 1},
            {"path": "role_vars.ghosts-client.api_host", "kind": "address", "value": "192.0.2.20", "count": 1},
            {"path": "role_vars.ghosts-client.timeline", "kind": "secret", "value": None, "count": 1},
            {"path": "role_vars.ghosts-client.timeline", "kind": "address", "value": "http://a.example", "count": 2},
            {"path": "role_vars.ad-dc.admin_password", "kind": "secret", "value": None, "count": 1},
            {"path": "role_vars.ad-dc.ssh_keys", "kind": "secret", "value": None, "count": 1},
            {"path": "role_vars.web.listen", "kind": "address", "value": "fd00::1", "count": 1},
            {"path": "hosts[1].env.POSTGRES_PASSWORD", "kind": "secret", "value": None, "count": 1},
            {"path": "hosts[1].env.PEER", "kind": "address", "value": "10.0.0.9", "count": 1},
        ])
        self.assertNotIn("hunter2", json.dumps(found))
        self.assertEqual(library.sensitive(spec().canonical()), [])

    def test_a_hosts_own_variables_and_login_password_count(self):
        found = library.sensitive({"hosts": [
            {"name": "ws", "login": {"user": "analyst"}},
            {"name": "mx", "role_vars": {"mail": {"users": [{"name": "ann", "password": "letmein"}], "relay": "smtp://10.1.2.3"}},
             "login": {"user": "postmaster", "password": "s3cret-one"}},
        ]})
        self.assertEqual(found, [
            {"path": "hosts[1].role_vars.mail.users", "kind": "secret", "value": None, "count": 1},
            {"path": "hosts[1].role_vars.mail.relay", "kind": "address", "value": "smtp://10.1.2.3", "count": 1},
            {"path": "hosts[1].login.password", "kind": "secret", "value": None, "count": 1},
        ])
        self.assertNotIn("letmein", json.dumps(found))
        self.assertNotIn("s3cret-one", json.dumps(found))


class Api(Base):
    """bob (a builder) owns d1 and carol (a builder) d2; uma (a user) uses d1; alice is an admin."""

    def setUp(self):
        super().setUp()
        for p in (patch.object(service, "tfvars", return_value=TFVARS), patch("services.capabilities.capacity", AsyncMock(return_value=None))):
            p.start()
            self.addCleanup(p.stop)
        registry.create(CreateDeployment(id="d1"), owner="bob")
        registry.set_members("d1", [{"user": "uma", "access": "use"}])
        registry.create(CreateDeployment(id="d2"), owner="carol")
        self.d1, self.d2 = Worker(self, "d1"), Worker(self, "d2")
        self.v1 = self.d1.put(spec())
        self.bob, self.carol, self.alice, self.uma = (self.login(u) for u in ("bob", "carol", "alice", "uma"))

    URL = "/api/v1/library/enclaves"

    def publish(self, headers=None, dry_run=False, **body):
        return self.client.post(self.URL + ("?dry_run=true" if dry_run else ""), headers=headers or self.bob,
                                json={"deployment": "d1", "slug": "test-bank", **body})

    def use(self, headers=None, slug="test-bank", number=1, **body):
        return self.client.post(f"{self.URL}/{slug}/versions/{number}/use", headers=headers or self.carol, json={"deployment": "d2", **body})

    def audit(self):
        """The library's entries (not the sign-ins), oldest first."""
        return [e for e in reversed(self.client.get("/api/v1/audit", headers=AUTH).json()) if e["path"].startswith(self.URL)]

    def test_publish_reads_the_spec_from_the_deployment_and_records_its_core(self):
        r = self.publish(note="  As built for the spring exercise ")
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual((body["slug"], body["number"], body["version"], body["core"], body["scope"], body["valid"]),
                         ("test-bank", 1, self.v1, CORE, "full", True))
        published = body["published"]
        self.assertEqual((published["published_by"], published["deployment"], published["note"], published["core"]),
                         ("bob", "d1", "As built for the spring exercise", CORE))
        # The worker was asked as bob, with the server's token, and only to read and validate
        self.assertEqual({(m, a, u) for m, _, a, u in self.d1.requests}, {("GET", "Bearer test-token", "bob"), ("POST", "Bearer test-token", "bob")})
        self.assertEqual([p for m, p, _, _ in self.d1.requests if m == "POST"], ["/api/v1/enclaves/test-bank/validate"])
        self.assertEqual(self.d2.requests, [])
        # Everyone signed in sees it, and reads its spec
        for headers in (self.uma, self.carol):
            listed = self.client.get(self.URL, headers=headers).json()
            self.assertEqual([(e["slug"], e["publisher"], e["latest"], e["mine"]) for e in listed], [("test-bank", "bob", 1, False)])
            got = self.client.get(f"{self.URL}/test-bank/versions/1", headers=headers).json()
            self.assertEqual((got["spec"]["prefix"], got["version"], got["published_by"]), ("tb", self.v1, "bob"))
        self.assertTrue(self.client.get(f"{self.URL}/test-bank", headers=self.bob).json()["mine"])
        self.assertTrue(self.client.get(f"{self.URL}/test-bank", headers=self.alice).json()["mine"])
        self.assertEqual(self.client.get(self.URL).status_code, 401)
        self.assertEqual(self.client.get(f"{self.URL}/test-bank/versions/1").status_code, 401)

    def test_a_named_version_and_newest_first(self):
        v2 = self.d1.put(spec(description="second"))
        self.assertEqual(self.publish(version=self.v1).json()["version"], self.v1)
        self.assertEqual(self.publish().json()["version"], v2)  # the latest
        versions = self.client.get(f"{self.URL}/test-bank", headers=self.uma).json()["versions"]
        self.assertEqual([(v["number"], v["version"], v["description"]) for v in versions], [(2, v2, "second"), (1, self.v1, "")])
        self.assertEqual(self.publish(version="sha256:" + "0" * 64).status_code, 404)
        self.assertEqual(self.publish(version="../../etc/passwd").status_code, 422)
        self.assertEqual(self.publish(version=self.v1).status_code, 409)  # published already

    def test_only_builders_and_admins_publish_and_only_what_they_can_see(self):
        self.assertEqual(self.publish(self.uma).status_code, 403)  # a user, though a member of d1
        # carol can't see d1: as if it didn't exist, and nothing is read from it
        hidden = self.publish(self.carol)
        missing = self.client.post(self.URL, headers=self.carol, json={"deployment": "nope", "slug": "test-bank"})
        self.assertEqual((hidden.status_code, hidden.json()["detail"]), (404, "No deployment 'd1'"))
        self.assertEqual((missing.status_code, missing.json()["detail"]), (404, "No deployment 'nope'"))
        self.assertEqual(self.publish(self.carol, dry_run=True).status_code, 404)
        self.assertEqual(self.d1.requests, [])
        self.assertEqual(self.client.post(self.URL, json={"deployment": "d1", "slug": "test-bank"}).status_code, 401)
        self.assertEqual(library.listing(), [])
        # A builder who only uses d1 sees it, and its enclaves aren't hers to share: that takes build access
        registry.set_members("d1", [{"user": "carol", "access": "use"}])
        refused = self.publish(self.carol)
        self.assertEqual((refused.status_code, refused.json()["detail"]), (403, "You need build on deployment 'd1'"))
        self.assertEqual(self.publish(self.carol, dry_run=True).status_code, 403)
        self.assertEqual((self.d1.requests, library.listing()), ([], []))
        registry.set_members("d1", [{"user": "carol", "access": "build"}])
        self.assertEqual(self.publish(self.carol).status_code, 201)

    def test_what_the_service_token_publishes_is_the_admins(self):
        """Not an account's that happens to be named as the token's principal is."""
        from control import users

        users.create("service", "builder", password=PASSWORD)
        registry.set_members("d1", [{"user": "service", "access": "build"}])
        r = self.publish(AUTH)
        self.assertEqual((r.status_code, r.json()["published"]["published_by"]), (201, "service"))
        namesake = self.login("service")
        listed = self.client.get(self.URL, headers=namesake).json()[0]
        self.assertEqual((listed["publisher"], listed["mine"]), ("service", False))
        self.d1.put(spec(description="the namesake's"))
        self.assertEqual(self.publish(namesake).status_code, 403)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank", headers=namesake).status_code, 403)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank", headers=AUTH).status_code, 204)

    def test_a_new_version_is_its_publishers_or_an_admins(self):
        self.assertEqual(self.publish().status_code, 201)
        self.d2.put(spec(description="carol's"))
        mine = {"deployment": "d2", "slug": "test-bank"}
        refused = self.client.post(self.URL, headers=self.carol, json=mine)
        self.assertEqual(refused.status_code, 403)
        self.assertIn("published by bob", refused.json()["detail"])
        self.assertEqual(self.client.post(self.URL + "?dry_run=true", headers=self.carol, json=mine).status_code, 403)
        # Under another name it is hers; an admin publishes a version of bob's
        renamed = self.client.post(self.URL, headers=self.carol, json={**mine, "publish_as": "carols-bank"})
        self.assertEqual((renamed.status_code, renamed.json()["slug"], renamed.json()["number"]), (201, "carols-bank", 1))
        self.assertEqual(self.client.get(f"{self.URL}/carols-bank/versions/1", headers=self.uma).json()["spec"]["slug"], "carols-bank")
        self.assertEqual(self.client.post(self.URL, headers=self.alice, json=mine).json()["number"], 2)
        self.assertEqual(self.client.get(f"{self.URL}/test-bank", headers=self.uma).json()["publisher"], "bob")

    def test_a_spec_with_errors_on_its_core_isnt_published(self):
        broken = spec(hosts=[{"name": "ws", "segment": "lan", "image": "nope"}])
        self.d1.put(broken)
        dry = self.publish(dry_run=True)
        self.assertEqual((dry.status_code, dry.json()["valid"]), (200, False))
        self.assertIn("UNKNOWN_IMAGE", [f["code"] for f in dry.json()["findings"]])
        r = self.publish()
        self.assertEqual(r.status_code, 422)
        self.assertIn("UNKNOWN_IMAGE", r.json()["detail"]["message"])
        self.assertEqual([f["code"] for f in r.json()["detail"]["findings"]], ["UNKNOWN_IMAGE"])
        self.assertEqual(library.listing(), [])
        # A deployment with no core chosen has nothing to be valid on
        self.d1.core = None
        self.assertEqual(self.publish(version=self.v1).status_code, 409)

    def test_a_dry_run_lists_what_looks_sensitive_and_publishes_nothing(self):
        self.d1.put(spec(hosts=[{"name": "ws", "segment": "lan", "image": "grayspace-ubuntu-lxc", "roles": ["ghosts-client"]}],
                         role_vars={"ghosts-client": {"client_url": "http://10.4.0.20/ghosts.tar.gz", "api_url": "http://10.4.0.20:5000/api",
                                                      "api_token": "s3cret"}}))
        r = self.publish(dry_run=True)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["number"], body["valid"], body["published"]), (1, True, None))
        self.assertEqual([(s["path"], s["kind"], s["value"]) for s in body["sensitive"]], [
            ("role_vars.ghosts-client.client_url", "address", "http://10.4.0.20/ghosts.tar.gz"),
            ("role_vars.ghosts-client.api_url", "address", "http://10.4.0.20:5000/api"),
            ("role_vars.ghosts-client.api_token", "secret", None)])
        self.assertNotIn("s3cret", r.text)
        self.assertEqual(library.listing(), [])
        self.assertEqual(self.audit(), [])
        # It warns: publishing goes ahead, with the list again
        published = self.publish()
        self.assertEqual((published.status_code, len(published.json()["sensitive"])), (201, 3))

    def test_using_a_version_copies_it_into_the_deployment_with_where_it_came_from(self):
        self.publish()
        r = self.use()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({k: r.json()[k] for k in ("deployment", "slug", "version", "created", "library")},
                         {"deployment": "d2", "slug": "test-bank", "version": self.v1, "created": True, "library": {"slug": "test-bank", "number": 1}})
        copied = self.d2.enclaves()["test-bank"]
        self.assertEqual((copied.latest, copied.library.model_dump()), (self.v1, {"slug": "test-bank", "number": 1}))
        self.assertEqual([(m, p, a, u) for m, p, a, u in self.d2.requests], [("PUT", "/api/v1/enclaves/test-bank", "Bearer test-token", "carol")])
        # The deployment's own list says so, through the proxy
        listed = self.client.get("/deployments/d2/api/v1/enclaves", headers=self.carol).json()
        self.assertEqual(listed[1]["library"], {"slug": "test-bank", "number": 1})
        # Again is the same copy; the source and the library changing afterwards don't reach it
        self.assertFalse(self.use().json()["created"])
        self.d1.put(spec(description="edited at the source"))
        self.assertEqual(self.publish().json()["number"], 2)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank", headers=self.bob).status_code, 204)
        self.assertEqual(self.d2.enclaves()["test-bank"].latest, self.v1)
        self.assertEqual(self.use().status_code, 404)

    def test_a_newer_version_goes_on_top_of_the_copy_and_nothing_else(self):
        self.publish()
        v2 = self.d1.put(spec(description="second"))
        self.publish()
        # d2 has the slug for a spec of its own, which isn't a copy: refused, and stored under another name
        own = self.d2.put(spec(description="carol's own"))
        clash = self.use()
        self.assertEqual(clash.status_code, 409)
        self.assertIn("another name", clash.json()["detail"])
        renamed = self.use(store_as="bank-copy")
        self.assertEqual((renamed.status_code, renamed.json()["slug"], renamed.json()["library"]),
                         (200, "bank-copy", {"slug": "test-bank", "number": 1}))
        self.assertNotEqual(renamed.json()["version"], self.v1)  # the slug is part of the spec: another hash
        # The newer version goes on top of the copy
        newer = self.use(number=2, store_as="bank-copy")
        self.assertEqual((newer.status_code, newer.json()["created"]), (200, True))
        mine = self.d2.enclaves()
        self.assertEqual((mine["test-bank"].latest, mine["test-bank"].library), (own, None))
        self.assertEqual([v.library.number for v in mine["bank-copy"].versions], [1, 2])
        self.assertEqual(self.use(store_as="Not A Slug").status_code, 422)
        self.assertEqual(self.use(store_as="base").status_code, 422)
        # Where it was published from, it is the deployment's own spec still
        self.d1.put(spec(description="bob's next idea"))
        back = self.use(self.bob, number=2, deployment="d1")
        self.assertEqual((back.status_code, back.json()["version"], back.json()["created"]), (200, v2, False))
        self.assertIsNone(self.d1.enclaves()["test-bank"].library)

    def test_using_needs_build_access_to_the_deployment(self):
        self.publish()
        self.assertEqual(self.use(self.uma, deployment="d1").status_code, 403)  # use access
        self.assertEqual(self.use(self.bob).status_code, 404)  # d2 isn't bob's to see
        self.assertEqual(self.use(self.carol, deployment="nope").status_code, 404)
        self.assertEqual(self.client.post(f"{self.URL}/test-bank/versions/1/use", json={"deployment": "d2"}).status_code, 401)
        self.assertEqual(self.d2.requests, [])
        self.assertEqual(self.use(number=7).status_code, 404)
        self.assertEqual(self.use(slug="nope").status_code, 404)
        self.assertEqual(self.use(self.alice).status_code, 200)

    def test_unpublishing_is_the_publishers_or_an_admins_and_leaves_copies(self):
        self.publish()
        self.d1.put(spec(description="second"))
        self.publish()
        self.use()
        for headers in (self.carol, self.uma):
            self.assertEqual(self.client.delete(f"{self.URL}/test-bank/versions/1", headers=headers).status_code, 403)
            self.assertEqual(self.client.delete(f"{self.URL}/test-bank", headers=headers).status_code, 403)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank").status_code, 401)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank/versions/1", headers=self.bob).status_code, 204)
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank/versions/1", headers=self.bob).status_code, 404)
        self.assertEqual(self.client.get(f"{self.URL}/test-bank/versions/1", headers=self.uma).status_code, 404)
        self.assertEqual([v["number"] for v in self.client.get(f"{self.URL}/test-bank", headers=self.uma).json()["versions"]], [2])
        self.assertEqual(self.client.delete(f"{self.URL}/test-bank", headers=self.alice).status_code, 204)
        self.assertEqual(self.client.get(self.URL, headers=self.uma).json(), [])
        self.assertEqual(self.client.get(f"{self.URL}/test-bank", headers=self.uma).status_code, 404)
        # d2's copy is d2's
        self.assertEqual(self.d2.enclaves()["test-bank"].library.model_dump(), {"slug": "test-bank", "number": 1})

    def test_slugs_and_numbers_in_the_path_are_checked(self):
        self.publish()
        for path in ("/..%2F..%2Fusers.json", "/Test-Bank", "/test-bank/versions/0", "/test-bank/versions/1.json", "/test-bank/versions/-1"):
            self.assertIn(self.client.get(self.URL + path, headers=self.alice).status_code, (404, 422), path)
            self.assertIn(self.client.delete(self.URL + path, headers=self.alice).status_code, (404, 405, 422), path)
        self.assertEqual(len(library.listing()), 1)
        self.assertTrue((settings.root / "users.json").exists())

    def test_publishes_copies_and_unpublishes_are_audited(self):
        self.publish(dry_run=True)
        self.publish()
        self.publish(self.uma)
        self.use()
        self.client.delete(f"{self.URL}/test-bank/versions/1", headers=self.carol)
        self.client.delete(f"{self.URL}/test-bank/versions/1", headers=self.bob)
        entries = [(e["user"], e["method"], e["path"], e["deployment"], e["status"], e.get("detail", "")) for e in self.audit()]
        self.assertEqual(entries, [
            ("bob", "POST", self.URL, "d1", 201, f"published enclave test-bank version 1 ({CORE})"),
            ("uma", "POST", self.URL, None, 403, ""),
            ("carol", "POST", f"{self.URL}/test-bank/versions/1/use", "d2", 200, "copied published enclave test-bank version 1 in"),
            ("carol", "DELETE", f"{self.URL}/test-bank/versions/1", None, 403, ""),
            ("bob", "DELETE", f"{self.URL}/test-bank/versions/1", None, 204, "unpublished enclave test-bank version 1"),
        ])
        # The un-prefixed alias never takes a library route for the default deployment's
        self.assertEqual([e["path"] for e in self.client.get("/api/v1/audit?deployment=d1", headers=AUTH).json()], [self.URL])

    def test_storage_that_fails_is_a_503(self):
        self.publish()
        with patch.object(library, "_index", side_effect=StorageError(Path("index.json"), EIO)):
            for r in (self.client.get(self.URL, headers=self.uma), self.publish(version=self.d1.put(spec(description="v2"))), self.use()):
                self.assertEqual(r.status_code, 503, r.text)
                self.assertIn("storage", r.json()["detail"])

    def test_a_deployment_that_isnt_running_is_a_503(self):
        from control.supervisor import supervisor

        with patch.object(supervisor, "wait_ready", AsyncMock(return_value=False)):
            self.assertEqual(self.publish().status_code, 503)
        self.assertEqual(library.listing(), [])


if __name__ == "__main__":
    unittest.main()
