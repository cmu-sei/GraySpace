"""A worker's output: each line to its run/worker.log (which the UI tails) and to the control
plane's own output, prefixed with the deployment, so `docker logs` and `kubectl logs` see the
workers too. Writing the file can fail (the volume under it failing is a reason to read the log at
all): the lines still reach the output, with one line saying why the file has stopped."""
import asyncio
import logging
import sys
from pathlib import Path
from typing import BinaryIO, Optional

from control.settings import settings

logger = logging.getLogger(__name__)


class WorkerLog:
    def __init__(self, deployment_id: str, path: Path, stdout: Optional[BinaryIO] = None):
        self.id = deployment_id
        self.path = path
        self.prefix = f"[{deployment_id}] ".encode()
        self.stdout = stdout if stdout is not None else sys.stdout.buffer
        self.file: Optional[BinaryIO] = None
        self.file_error: Optional[str] = None
        try:
            self.file = open(path, "ab")
        except OSError as e:
            self._file_failed(e)

    def _file_failed(self, e: OSError):
        self.file_error = str(e)
        self.file = None
        logger.error("Worker %s: can't write %s (%s); its output goes only to this log until it restarts", self.id, self.path, e)

    def write(self, line: bytes):
        if not line.endswith(b"\n"):
            line += b"\n"
        if self.file is not None:
            try:
                self.file.write(line)
                self.file.flush()
            except OSError as e:
                self._close_file()
                self._file_failed(e)
        if settings.worker_log_stdout:
            try:
                self.stdout.write(self.prefix + line)
                self.stdout.flush()
            except (OSError, ValueError):
                pass  # nowhere left to say it

    async def pump(self, stream: asyncio.StreamReader):
        """Copy the stream's lines until it ends (the process exited)."""
        while True:
            try:
                line = await stream.readline()
            except ValueError:
                # A line over the reader's limit: take what is buffered
                line = await stream.read(64 * 1024)
            if not line:
                return
            self.write(line)

    def _close_file(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass
            self.file = None

    def close(self):
        self._close_file()
