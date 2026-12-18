"""Stopping a deployment's worker (control/supervisor.py): SIGTERM, then a kill after WORKER_STOP_SECONDS,
and the commands a killed worker leaves running."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from control import supervisor
from services import commands
from tests.test_runner_process import alive


async def _spawn(ignore_term: bool):
    code = ("import signal, time\n"
            + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if ignore_term else "")
            + "print('ready', flush=True)\ntime.sleep(60)\n")
    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", code, stdout=asyncio.subprocess.PIPE)
    await proc.stdout.readline()  # its SIGTERM handling is in place
    return proc


class WorkerStop(unittest.TestCase):
    def _stop(self, ignore_term: bool, limit: float):
        async def run():
            worker = supervisor.Worker("d1", lambda _id: None)
            worker.proc = await _spawn(ignore_term)
            try:
                with patch.object(supervisor, "WORKER_STOP_SECONDS", limit):
                    await worker._kill()
            finally:
                if worker.proc.returncode is None:
                    worker.proc.kill()
                    await worker.proc.wait()
            return worker.proc.returncode
        return asyncio.run(run())

    def test_a_worker_that_stops_on_sigterm_isnt_killed(self):
        with self.assertNoLogs(supervisor.logger, "WARNING"):
            rc = self._stop(ignore_term=False, limit=10)
        self.assertEqual(rc, -signal.SIGTERM)

    def test_a_worker_that_ignores_sigterm_is_killed_after_the_limit_and_logged(self):
        with self.assertLogs(supervisor.logger, "WARNING") as logs:
            rc = self._stop(ignore_term=True, limit=0.5)
        self.assertEqual(rc, -signal.SIGKILL)
        self.assertIn("didn't stop within 0.5 seconds", logs.output[0])


# A worker with a job's command: it starts the command in a session of its own and lists it, as
# JobContext.run does, and then waits to be killed
WORKER = """
import os, subprocess, sys, time
from services import commands
child = subprocess.Popen([sys.executable, "-c", sys.argv[1]], start_new_session=True)
commands.note(child.pid, "j1", "terraform")
print(child.pid, flush=True)
time.sleep(600)
"""


class LeftoverCommands(unittest.TestCase):
    """A worker that is killed can't interrupt its job's command, which runs in its own session."""

    def setUp(self):
        self.run_dir = Path(tempfile.mkdtemp(prefix="grayspace-run-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.run_dir)])
        p = patch.object(supervisor.registry, "run_dir", return_value=self.run_dir)
        p.start()
        self.addCleanup(p.stop)

    def killed_worker(self, command: str) -> int:
        """The command's PID, once its worker was killed outright."""
        worker = subprocess.Popen([sys.executable, "-c", WORKER, command], stdout=subprocess.PIPE, text=True,
                                  cwd=Path(__file__).resolve().parents[1], env={**os.environ, commands.ENV: str(self.run_dir / "commands")})
        child = int(worker.stdout.readline())
        self.addCleanup(lambda: alive(child) and os.kill(child, signal.SIGKILL))
        worker.kill()
        worker.wait()
        worker.stdout.close()
        return child

    def stop(self, limit: float = 10) -> int:
        with patch.object(supervisor, "COMMAND_STOP_SECONDS", limit):
            return asyncio.run(supervisor.stop_commands("d1"))

    def gone(self, pid: int) -> bool:
        for _ in range(50):
            if not alive(pid):
                return True
            time.sleep(0.1)
        return False

    def test_the_command_outlives_its_killed_worker_and_is_interrupted(self):
        with tempfile.TemporaryDirectory() as d:
            saved = Path(d, "saved")
            # Like Terraform: it saves its state when interrupted
            ready = Path(d, "ready")
            child = self.killed_worker(f"import signal, sys, time\n"
                                       f"def stop(*_):\n    open('{saved}', 'w').write('state'); sys.exit(1)\n"
                                       f"signal.signal(signal.SIGINT, stop)\nopen('{ready}', 'w').close()\ntime.sleep(600)\n")
            for _ in range(100):
                if ready.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(alive(child))  # what the supervisor has to deal with
            with self.assertLogs(supervisor.logger, "WARNING") as logs:
                self.assertEqual(self.stop(), 1)
            self.assertTrue(self.gone(child))
            self.assertEqual(saved.read_text(), "state")
            self.assertIn("left terraform", logs.output[0])
            self.assertEqual(len(logs.output), 1)  # interrupted, not killed
        self.assertEqual(list((self.run_dir / "commands").iterdir()), [])

    def test_a_command_that_ignores_the_interrupt_is_killed(self):
        child = self.killed_worker("import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(600)")
        time.sleep(0.5)  # the handler is in place
        with self.assertLogs(supervisor.logger, "WARNING") as logs:
            self.stop(limit=0.5)
        self.assertTrue(self.gone(child))
        self.assertIn("didn't stop within 0.5 seconds", logs.output[-1])

    def test_a_number_that_is_another_process_now_is_left_alone(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        (self.run_dir / "commands").mkdir()
        (self.run_dir / "commands" / str(other.pid)).write_text(json.dumps(
            {"pgid": other.pid, "start": commands.start_time(other.pid) - 1, "job": "j0", "command": "terraform"}))
        with self.assertNoLogs(supervisor.logger, "WARNING"):
            self.assertEqual(self.stop(), 0)
        self.assertIsNone(other.poll())
        self.assertEqual(list((self.run_dir / "commands").iterdir()), [])

    def test_nothing_listed_is_nothing_to_do(self):
        self.assertEqual(self.stop(), 0)


if __name__ == "__main__":
    unittest.main()
