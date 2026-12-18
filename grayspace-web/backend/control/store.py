"""JSON files under the deployments root (users.json, sessions.json, platform.json), re-read when
they change on disk and written atomically with mode 0600.

A file that doesn't exist is empty; one that can't be read or written raises StorageError (503).
Reading it as empty instead would sign everyone out, and the next change would save the empty
file over the accounts."""
import contextlib
import fcntl
import json
import logging
import os
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

from control.settings import settings

logger = logging.getLogger(__name__)


class StorageError(Exception):
    """The deployments root can't be read or written: control/main.py answers 503."""

    def __init__(self, path: Path, error: Exception):
        self.path, self.error = path, error
        super().__init__(f"GraySpace's storage isn't working: {path}: {error}")


def failed(path: Path, error: Exception) -> StorageError:
    logger.error("Storage: %s: %s", path, error)
    return StorageError(path, error)


def read_json(path: Path) -> Optional[Dict]:
    """The file's JSON, or None when it doesn't exist; StorageError when it can't be read or parsed."""
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as e:
        raise failed(path, e) from None


@contextlib.contextmanager
def locked(name: str) -> Iterator[None]:
    """Around a read-modify-write of what `name` names under the deployments root (<root>/.<name>.lock)."""
    lock = settings.root / f".{name}.lock"
    f = None
    try:
        settings.root.mkdir(parents=True, exist_ok=True)
        f = open(lock, "a")
        fcntl.flock(f, fcntl.LOCK_EX)
    except OSError as e:
        if f is not None:
            with contextlib.suppress(OSError):
                f.close()
        raise failed(lock, e) from None
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(f, fcntl.LOCK_UN)
            f.close()


def write_json(path: Path, data: Dict) -> None:
    """Atomically, mode 0600: readers see the old file or the new one."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        raise failed(path, e) from None


class Store:
    """A JSON file under the deployments root, re-read when it changes on disk."""

    def __init__(self, name: str):
        self.name = name
        self._cache: Dict[str, Tuple[int, Dict]] = {}

    def path(self) -> Path:
        return settings.root / self.name

    def locked(self):
        return locked(self.name)

    def read(self) -> Dict:
        path = self.path()
        try:
            mtime = path.stat().st_mtime_ns
        except (FileNotFoundError, NotADirectoryError):
            return {}
        except OSError as e:
            raise failed(path, e) from None
        cached = self._cache.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        data = read_json(path)
        if data is None:  # removed since the stat
            return {}
        self._cache[str(path)] = (mtime, data)
        return data

    def write(self, data: Dict) -> None:
        path = self.path()
        try:
            write_json(path, data)
        finally:
            self._cache.pop(str(path), None)
