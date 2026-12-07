"""Stopping a deployment's worker (control/supervisor.py): SIGTERM, then a kill after WORKER_STOP_SECONDS."""

import asyncio
import signal
import sys
import unittest
from unittest.mock import patch

from control import supervisor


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


if __name__ == "__main__":
    unittest.main()
