"""A worker's output (control/worker_log.py): to its worker.log and the control plane's output,
prefixed with the deployment; a file that can't be written doesn't stop the output."""

import asyncio
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from control.settings import settings
from control.worker_log import WorkerLog


class FailingFile(io.BytesIO):
    def write(self, data):
        raise OSError(5, "Input/output error")


class WorkerLogs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "worker.log"
        self.out = io.BytesIO()

    def pumped(self, log: WorkerLog, code: str):
        async def run():
            proc = await asyncio.create_subprocess_exec(sys.executable, "-c", code, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
            await log.pump(proc.stdout)
            await proc.wait()
        asyncio.run(run())
        log.close()

    def test_lines_go_to_the_file_and_the_output_with_the_deployment(self):
        self.pumped(WorkerLog("abc", self.path, self.out), "import sys; print('one', flush=True); print('two', file=sys.stderr, flush=True)")
        self.assertEqual(self.path.read_text(), "one\ntwo\n")
        self.assertEqual(self.out.getvalue().decode(), "[abc] one\n[abc] two\n")

    def test_a_file_that_fails_leaves_the_output_and_says_why_once(self):
        log = WorkerLog("abc", self.path, self.out)
        log.file = FailingFile()
        with self.assertLogs("control.worker_log", "ERROR") as logged:
            self.pumped(log, "print('one'); print('two')")
        self.assertEqual(self.out.getvalue().decode(), "[abc] one\n[abc] two\n")
        self.assertEqual(len(logged.records), 1)
        self.assertIn("Input/output error", logged.output[0])

    def test_a_file_that_doesnt_open_leaves_the_output(self):
        with self.assertLogs("control.worker_log", "ERROR"):
            log = WorkerLog("abc", Path("/nonexistent/dir/worker.log"), self.out)
        self.pumped(log, "print('one')")
        self.assertEqual(self.out.getvalue().decode(), "[abc] one\n")

    def test_the_output_can_be_turned_off(self):
        with patch.object(settings, "worker_log_stdout", False):
            self.pumped(WorkerLog("abc", self.path, self.out), "print('one')")
        self.assertEqual((self.path.read_text(), self.out.getvalue()), ("one\n", b""))


if __name__ == "__main__":
    unittest.main()
