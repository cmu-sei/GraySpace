"""Whether the deployments root can be written: checked at start and every minute by writing,
syncing and removing a small file. A change is logged (an error when it starts failing, a line when
it recovers), and /health/live and /health/ready report it (control/main.py), so a probe failure
on Kubernetes or Docker has a reason next to it.

A volume that hangs (an NFS server not answering) is a failure too: the check gives up after
TIMEOUT seconds, leaving its thread blocked until the volume answers."""
import asyncio
import logging
import os
import time
from typing import Dict, Optional

from control.settings import settings

logger = logging.getLogger(__name__)

INTERVAL = 60.0
TIMEOUT = 10.0
PROBE = ".storage-check"


class StorageHealth:
    def __init__(self):
        self.ok: Optional[bool] = None
        self.error: Optional[str] = None
        self.checked: Optional[float] = None
        self.since: Optional[float] = None
        self._running: Optional[asyncio.Task] = None

    def _probe(self) -> None:
        path = settings.root / PROBE
        settings.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, b"ok\n")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.unlink(path)

    async def check(self) -> bool:
        # One probe at a time: a hung one isn't stacked on
        if self._running is None or self._running.done():
            self._running = asyncio.ensure_future(asyncio.to_thread(self._probe))
        try:
            await asyncio.wait_for(asyncio.shield(self._running), TIMEOUT)
            error = None
        except asyncio.TimeoutError:
            error = f"writing {settings.root / PROBE} didn't finish within {TIMEOUT:.0f}s"
        except OSError as e:
            error = f"{settings.root / PROBE}: {e}"
        self._record(error)
        return error is None

    def _record(self, error: Optional[str]) -> None:
        now = time.time()
        ok = error is None
        if ok != self.ok:
            if not ok:
                logger.error("Storage: %s can't be written (%s); sign-in, deployments and jobs will fail until it can",
                             settings.root, error)
            elif self.ok is False:
                logger.warning("Storage: %s can be written again (it failed for %.0fs)", settings.root, now - (self.since or now))
            else:
                logger.info("Storage: %s can be written", settings.root)
            self.since = now
        self.ok, self.error, self.checked = ok, error, now

    def report(self) -> Dict:
        return {"ok": self.ok, "error": self.error, "path": str(settings.root),
                "checked": self.checked and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.checked))}

    async def run(self) -> None:
        while True:
            await asyncio.sleep(INTERVAL)
            try:
                await self.check()
            except Exception:
                logger.exception("Storage check failed")


storage_health = StorageHealth()
