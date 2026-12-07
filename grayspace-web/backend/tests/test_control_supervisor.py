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
    def _stop(self, ignore_term: bool):
        async def run():
            worker = supervisor.Worker("d1", lambda _id: None)
            worker.proc = await _spawn(ignore_term)
            with patch.object(supervisor, "WORKER_STOP_SECONDS", 0.5):
                await worker._kill()
            return worker.proc.returncode
        with self.assertLogs(supervisor.logger, "WARNING") if ignore_term else self.assertNoLogs(supervisor.logger, "WARNING") as logs:
            rc = asyncio.run(run())
        return rc, logs

    def test_a_worker_that_stops_on_sigterm_isnt_killed(self):
        rc, _ = self._stop(ignore_term=False)
        self.assertEqual(rc, -signal.SIGTERM)

    def test_a_worker_that_ignores_sigterm_is_killed_after_the_limit_and_logged(self):
        rc, logs = self._stop(ignore_term=True)
        self.assertEqual(rc, -signal.SIGKILL)
        self.assertIn("didn't stop within 0.5 seconds", logs.output[0])


if __name__ == "__main__":
    unittest.main()
