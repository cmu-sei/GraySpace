"""When the deployments root fails (control/store.py, storage_health.py, main.py): a 503 that says
so, never an empty file that signs everyone out and is then saved over the accounts; the storage
check logs each change and /health/ready follows it."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from control import registry, storage_health as health_module, store
from control.settings import settings
from control.storage_health import StorageHealth
from control.store import StorageError, Store

EIO = OSError(5, "Input/output error")


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        p = patch.object(type(settings), "root", property(lambda _: self.root))
        p.start()
        self.addCleanup(p.stop)

    def test_a_missing_file_is_empty(self):
        self.assertEqual(Store("users.json").read(), {})

    def test_a_file_that_cant_be_read_raises_and_is_logged(self):
        users = Store("users.json")
        users.write({"alice": {"role": "admin"}})
        with patch.object(Path, "read_text", side_effect=EIO), self.assertLogs("control.store", "ERROR") as logged:
            users._cache.clear()
            with self.assertRaises(StorageError):
                users.read()
        self.assertIn("users.json", logged.output[0])
        self.assertIn("Input/output error", logged.output[0])

    def test_a_file_that_doesnt_parse_raises(self):
        (self.root / "users.json").write_text("{not json")
        with self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            Store("users.json").read()

    def test_a_lock_that_cant_be_opened_raises(self):
        with patch("builtins.open", side_effect=EIO), self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            with Store("users.json").locked():
                pass

    def test_a_failed_write_raises_and_leaves_the_file(self):
        users = Store("users.json")
        users.write({"alice": {}})
        with patch.object(os, "replace", side_effect=EIO), self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            users.write({})
        self.assertEqual(users.read(), {"alice": {}})

    def test_a_record_that_cant_be_read_raises_and_one_that_doesnt_parse_is_skipped(self):
        bad = self.root / "deployment.json"
        bad.write_text("{not json")
        with self.assertLogs("control.store", "ERROR"):
            self.assertIsNone(registry._read(bad))
        with patch.object(Path, "read_text", side_effect=EIO), self.assertLogs("control.store", "ERROR"), self.assertRaises(StorageError):
            registry._read(bad)
        self.assertIsNone(registry._read(self.root / "missing.json"))


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(type(settings), "root", property(lambda _: Path(tmp.name)))
        p.start()
        self.addCleanup(p.stop)

    def test_it_logs_each_change_once(self):
        health = StorageHealth()
        with self.assertLogs("control.storage_health", "INFO") as logged:
            self.assertTrue(asyncio.run(health.check()))
            with patch.object(os, "fsync", side_effect=EIO):
                self.assertFalse(asyncio.run(health.check()))
                self.assertFalse(asyncio.run(health.check()))
            self.assertTrue(asyncio.run(health.check()))
        levels = [r.levelname for r in logged.records]
        self.assertEqual(levels, ["INFO", "ERROR", "WARNING"])
        self.assertIn("Input/output error", logged.output[1])
        self.assertIn("can be written again", logged.output[2])

    def test_a_hung_volume_is_a_failure(self):
        health = StorageHealth()
        import threading
        release = threading.Event()
        with patch.object(health_module, "TIMEOUT", 0.1), patch.object(health, "_probe", lambda: release.wait(5)), \
                self.assertLogs("control.storage_health", "ERROR"):
            self.assertFalse(asyncio.run(health.check()))
        release.set()
        self.assertIn("didn't finish", health.error)


if __name__ == "__main__":
    unittest.main()
