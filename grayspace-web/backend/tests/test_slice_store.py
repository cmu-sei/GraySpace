"""The file store for slices, instances and jobs (services/slices/store.py)."""

import copy
import threading
import unittest

from models.instances import InstanceRecord, SliceRef
from models.slices import SliceSpec
from services.slices import store
from tests.isolation import isolate
from tests.test_slice_plan import MINIMAL


def record(instance_id="tb", state="pending"):
    return InstanceRecord(id=instance_id, slice=SliceRef(slug="test-bank", version="sha256:" + "a" * 64), state=state, created="t", updated="t")


class Slices(unittest.TestCase):
    def setUp(self):
        isolate(self)

    def test_versions(self):
        spec = SliceSpec.model_validate(MINIMAL)
        v1, created = store.put_slice(spec)
        self.assertTrue(created)
        self.assertEqual(store.put_slice(spec), (v1, False))
        changed = SliceSpec.model_validate({**copy.deepcopy(MINIMAL), "description": "v2"})
        v2, _ = store.put_slice(changed)
        self.assertNotEqual(v1, v2)
        self.assertEqual(store.get_slice("test-bank")[0], v2)
        self.assertEqual(store.get_slice("test-bank", v1)[1], spec)
        # Storing v1 again makes it the latest
        store.put_slice(spec)
        summary = store.list_slices()[0]
        self.assertEqual(summary.latest, v1)
        self.assertEqual([v.version for v in summary.versions], [v2, v1])
        self.assertIsNone(store.get_slice("test-bank", "sha256:" + "f" * 64))
        self.assertIsNone(store.get_slice("nope"))

    def test_a_stored_spec_is_its_owners_alone(self):
        """A spec may hold passwords in clear (login.password, role_vars), so only the server reads its file."""
        spec = SliceSpec.model_validate(MINIMAL)
        version, _ = store.put_slice(spec)
        path = store._version_file("test-bank", version)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        # One stored before, world-readable, is closed when it is stored again
        path.chmod(0o644)
        store.put_slice(spec)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.get_slice("test-bank", version)[1], spec)

    def test_a_published_enclaves_copy_says_where_it_came_from(self):
        """Beside the spec, in the index: the version (the spec's hash) is the same with or without it."""
        spec = SliceSpec.model_validate(MINIMAL)
        v1, created = store.put_slice(spec, {"slug": "test-bank", "number": 2})
        self.assertEqual((v1, created), (spec.version(), True))
        summary = store.list_slices()[0]
        self.assertEqual(summary.library.model_dump(), {"slug": "test-bank", "number": 2})
        self.assertEqual(summary.versions[0].library.number, 2)
        self.assertEqual(store.get_slice("test-bank")[1], spec)
        self.assertNotIn("library", store.read_json(store._version_file("test-bank", v1)))
        # Storing it again without saying so keeps it; another version of the same published enclave goes on top
        store.put_slice(spec)
        self.assertEqual(store.list_slices()[0].library.number, 2)
        newer = SliceSpec.model_validate({**MINIMAL, "description": "v3"})
        store.put_slice(newer, {"slug": "test-bank", "number": 3})
        self.assertEqual([v.library.number for v in store.list_slices()[0].versions], [2, 3])
        # An edit of the deployment's own is no copy: the enclave is the deployment's again
        store.put_slice(SliceSpec.model_validate({**MINIMAL, "description": "mine"}))
        self.assertIsNone(store.list_slices()[0].library)

    def test_a_copy_doesnt_go_on_top_of_another_spec(self):
        own = SliceSpec.model_validate(MINIMAL)
        v1, _ = store.put_slice(own)
        with self.assertRaises(store.SlugTaken):
            store.put_slice(SliceSpec.model_validate({**MINIMAL, "description": "published"}), {"slug": "test-bank", "number": 1})
        with self.assertRaises(store.SlugTaken):  # a copy of another published enclave
            store.put_slice(SliceSpec.model_validate({**MINIMAL, "description": "other"}), {"slug": "other", "number": 1})
        self.assertEqual([v.version for v in store.list_slices()[0].versions], [v1])
        # The deployment's own content, published from here, stays its own
        self.assertEqual(store.put_slice(own, {"slug": "test-bank", "number": 1}), (v1, False))
        self.assertIsNone(store.list_slices()[0].library)

    def test_names_are_checked(self):
        self.assertIsNone(store.get_slice("../etc"))
        store.put_slice(SliceSpec.model_validate(MINIMAL))
        self.assertIsNone(store.get_slice("test-bank", "sha256:../../x"))  # not in the index, never read
        self.assertIsNone(store.get_instance("../x"))

    def test_delete(self):
        store.put_slice(SliceSpec.model_validate(MINIMAL))
        self.assertTrue(store.delete_slice("test-bank"))
        self.assertFalse(store.delete_slice("test-bank"))
        self.assertEqual(store.list_slices(), [])


class Instances(unittest.TestCase):
    def setUp(self):
        self.data = isolate(self)

    def test_claim_is_exclusive(self):
        self.assertTrue(store.claim_instance(record()))
        self.assertFalse(store.claim_instance(record()))

    def test_destroyed_ids_are_reused_and_archived(self):
        store.claim_instance(record())
        with store.update_instance("tb") as r:
            r.state = "destroyed"
        self.assertTrue(store.claim_instance(record()))
        self.assertEqual(len(list((self.data / "instances" / "archive").glob("tb-*.json"))), 1)
        self.assertEqual(store.get_instance("tb").state, "pending")

    def test_live(self):
        store.claim_instance(record("a"))
        store.claim_instance(record("b"))
        with store.update_instance("b") as r:
            r.state = "destroyed"
        self.assertEqual([i.id for i in store.live_instances()], ["a"])

    def test_lock_is_reentrant_and_serializes_threads(self):
        store.claim_instance(record())
        with store.locked():
            with store.update_instance("tb") as r:  # locks again inside
                r.jobs.append("j1")
        results = []

        def add(n):
            for i in range(20):
                with store.update_instance("tb") as r:
                    r.jobs.append(f"{n}-{i}")
            results.append(n)

        threads = [threading.Thread(target=add, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(store.get_instance("tb").jobs), 81)

    def test_writes_are_atomic_files(self):
        store.claim_instance(record())
        store.save_instance(store.get_instance("tb"))
        leftovers = [p for p in (self.data / "instances").iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
