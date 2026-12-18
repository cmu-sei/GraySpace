"""JobContext.run (services/slices/runner.py): long lines, and no orphans when a job is cancelled."""

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from models.instances import JobRecord
from services import commands
from services.slices import runner, store
from tests.isolation import isolate


def alive(pid: int) -> bool:
    """Running, as opposed to gone or a zombie (an orphan whose reaper, PID 1 in a container,
    may never collect it)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


class Run(unittest.TestCase):
    def setUp(self):
        isolate(self)
        job = JobRecord(id="j1", kind="plan_slice", target="x", state="running", stages=[], created="t")
        store.save_job(job)
        self.ctx = runner.JobContext("j1")
        self.addCleanup(self.ctx.close)

    def test_long_lines_and_exit_codes(self):
        script = "import sys; print('x' * 200000); print('done'); sys.exit(3)"
        rc, out = asyncio.run(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ), check=False))
        self.assertEqual(rc, 3)
        self.assertEqual(out.splitlines(), ["x" * 200000, "done"])
        with self.assertRaises(runner.StageError):
            asyncio.run(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ)))

    def test_cancelling_stops_the_process_group(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d, "child.pid")
            # A parent that starts a child (like terraform and its providers) and ignores nothing
            script = (f"import subprocess, sys, time; c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']); "
                      f"open('{pidfile}', 'w').write(str(c.pid)); print('started', flush=True); time.sleep(600)")

            async def scenario():
                task = asyncio.create_task(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ)))
                for _ in range(100):
                    if pidfile.exists() and pidfile.read_text():
                        break
                    await asyncio.sleep(0.1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            started = time.monotonic()
            asyncio.run(scenario())
            self.assertLess(time.monotonic() - started, 30)
            child = int(pidfile.read_text())
            for _ in range(50):
                if not alive(child):
                    break
                time.sleep(0.1)
            else:
                self.fail("the child kept running after the job was cancelled")

    def test_a_stopping_backend_gives_the_command_the_shutdown_grace(self):
        # The control plane kills a stopping worker after its limit (control/supervisor.py), so a
        # command that doesn't stop on SIGINT is killed within SHUTDOWN_GRACE_SECONDS, not 60
        script = ("import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
                  "print('started', flush=True); time.sleep(600)")

        async def scenario():
            task = asyncio.create_task(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ)))
            for _ in range(100):
                if "started" in store.job_log("j1").read_text().splitlines():
                    break
                await asyncio.sleep(0.1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        started = time.monotonic()
        with patch.object(runner, "SHUTDOWN_GRACE_SECONDS", 0.5), patch.object(runner.runner, "stopping", True):
            asyncio.run(scenario())
        self.assertLess(time.monotonic() - started, 15)

    def test_stopping_during_a_cancel_request_still_lets_the_command_stop_gracefully(self):
        # A user's cancel is interrupting a command that takes a moment to stop on SIGINT (Terraform
        # saving its state) when the backend stops: the command still ends through its SIGINT
        # handler, not a kill, and the cancellation reaches the job (the runner's task ends)
        with tempfile.TemporaryDirectory() as d:
            done = Path(d, "stopped")
            script = (f"import signal, sys, time\n"
                      f"def stop(*_):\n    print('Interrupt received', flush=True); time.sleep(1.5)\n"
                      f"    open('{done}', 'w').write('saved'); sys.exit(1)\n"
                      f"signal.signal(signal.SIGINT, stop)\n"
                      f"print('started', flush=True); time.sleep(600)\n")

            async def scenario():
                task = asyncio.create_task(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ), check=False))
                def printed(line):  # the command's output, not the log's copy of the script
                    return line in store.job_log("j1").read_text().splitlines()
                for _ in range(100):
                    if printed("started"):
                        break
                    await asyncio.sleep(0.1)
                with store.update_job("j1") as j:
                    j.cancel_requested = True
                for _ in range(100):
                    if printed("Interrupt received"):
                        break
                    await asyncio.sleep(0.1)
                self.assertTrue(printed("Interrupt received"))
                task.cancel()  # the backend stopping (Runner.stop)
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 15)

            started = time.monotonic()
            with patch.object(runner, "CANCEL_POLL_SECONDS", 0.2), patch.object(runner.runner, "stopping", True):
                asyncio.run(scenario())
            self.assertLess(time.monotonic() - started, 15)
            self.assertEqual(done.read_text(), "saved")  # it finished its SIGINT handler, not SIGKILLed

    def test_a_cancel_request_interrupts_the_running_command(self):
        # POST /jobs/{id}/cancel only sets cancel_requested; a Terraform that is hanging (a refresh
        # waiting on a locked guest) must still stop, gracefully, without waiting for it to finish
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d, "child.pid")
            script = (f"import signal, subprocess, sys, time\n"
                      f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
                      f"open('{pidfile}', 'w').write(str(c.pid))\n"
                      f"def stop(*_):\n    print('Interrupt received', flush=True); sys.exit(1)\n"
                      f"signal.signal(signal.SIGINT, stop)\n"
                      f"print('started', flush=True); time.sleep(600)\n")

            async def scenario():
                task = asyncio.create_task(self.ctx.run([sys.executable, "-c", script], Path.cwd(), env=dict(os.environ), check=False))
                for _ in range(100):
                    if pidfile.exists() and pidfile.read_text():
                        break
                    await asyncio.sleep(0.1)
                with store.update_job("j1") as j:
                    j.cancel_requested = True
                with self.assertRaises(runner.Cancelled):
                    await task

            started = time.monotonic()
            with patch.object(runner, "CANCEL_POLL_SECONDS", 0.2):
                asyncio.run(scenario())
            self.assertLess(time.monotonic() - started, 30)
            log = store.job_log("j1").read_text()
            self.assertIn("Cancel requested: interrupting", log)
            self.assertIn("Interrupt received", log)  # SIGINT first, and its output still reached the log
            child = int(pidfile.read_text())
            for _ in range(50):
                if not alive(child):
                    break
                time.sleep(0.1)
            else:
                self.fail("the child kept running after the cancel request")

    def test_a_running_command_is_listed_for_the_control_plane(self):
        # A backend that is killed can't stop its command; the supervisor finds it here (services/commands.py)
        with tempfile.TemporaryDirectory() as d:
            seen = []

            async def scenario():
                task = asyncio.create_task(self.ctx.run([sys.executable, "-c", "import time; print('started', flush=True); time.sleep(600)"],
                                                        Path.cwd(), env=dict(os.environ), check=False))
                for _ in range(100):
                    if "started" in store.job_log("j1").read_text().splitlines():
                        break
                    await asyncio.sleep(0.1)
                seen.extend(commands.listed(Path(d)))
                self.assertTrue(commands.alive(seen[0]))
                with store.update_job("j1") as j:
                    j.cancel_requested = True
                with self.assertRaises(runner.Cancelled):
                    await task

            with patch.dict(os.environ, {commands.ENV: d}), patch.object(runner, "CANCEL_POLL_SECONDS", 0.2):
                asyncio.run(scenario())
            self.assertEqual([(e["job"], e["command"]) for e in seen], [("j1", os.path.basename(sys.executable))])
            self.assertIsInstance(seen[0]["start"], int)
            self.assertFalse(commands.alive(seen[0]))
            self.assertEqual(commands.listed(Path(d)), [])  # forgotten once it stopped

    def test_a_command_that_finishes_is_not_cancelled(self):
        with patch.object(runner, "CANCEL_POLL_SECONDS", 0.05):
            rc, out = asyncio.run(self.ctx.run([sys.executable, "-c", "import time; time.sleep(0.3); print('ok')"], Path.cwd(),
                                               env=dict(os.environ)))
        self.assertEqual((rc, out), (0, "ok"))


class NodeLock(unittest.TestCase):
    """The lock file says who holds it (runner.node_lock), for Admin's nodes."""

    def setUp(self):
        self.data = isolate(self)
        self.lock = self.data / "node.lock"
        p = patch.dict(os.environ, {"GRAYSPACE_LOCK_FILE": str(self.lock)})
        p.start()
        self.addCleanup(p.stop)
        for job_id in ("j1", "j2"):
            store.save_job(JobRecord(id=job_id, kind="plan_slice", target="x", state="running", stages=[], created="t"))

    def record(self):
        text = self.lock.read_text()
        return json.loads(text) if text else None

    def test_the_holder_is_recorded_and_a_waiter_doesnt_wipe_it(self):
        async def scenario():
            holder, waiter = runner.JobContext("j1"), runner.JobContext("j2")
            self.addCleanup(holder.close)
            self.addCleanup(waiter.close)
            waited = asyncio.Event()

            async def wait():
                async with runner.node_lock(waiter):
                    waited.set()
                    return self.record()

            async with runner.node_lock(holder):
                first = self.record()
                task = asyncio.create_task(wait())
                for _ in range(100):  # it has opened the file and found it locked
                    if store.get_job("j2").attempt:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(store.get_job("j2").attempt, "waiting for the node lock")
                self.assertEqual(self.record(), first)
            second = await asyncio.wait_for(task, 10)
            return first, second

        first, second = asyncio.run(scenario())
        self.assertEqual((first["deployment"], first["job"], first["pid"]), ("test", "j1", os.getpid()))
        self.assertTrue(first["since"])
        self.assertEqual(second["job"], "j2")
        self.assertIsNone(self.record())  # emptied on the way out

    def test_a_record_left_by_a_killed_holder_is_replaced(self):
        self.lock.write_text(json.dumps({"deployment": "old", "job": "j0", "pid": 1, "since": "t"}) + "\n" + "x" * 200)

        async def scenario():
            ctx = runner.JobContext("j1")
            self.addCleanup(ctx.close)
            async with runner.node_lock(ctx):
                return self.record()

        self.assertEqual(asyncio.run(scenario())["job"], "j1")


if __name__ == "__main__":
    unittest.main()
