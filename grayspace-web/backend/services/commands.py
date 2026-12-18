"""The commands jobs are running (Terraform, Ansible), listed for the control plane.

A job's command runs in a session of its own, so the job can interrupt the whole group
(runner.JobContext.run). That also means it outlives its worker: one that stops interrupts its
commands first (runner.stop_process), but one that is killed (it didn't stop within the
supervisor's limit) or crashes can't, and the command would go on changing the cluster without the
node lock, which went with the worker. So each running command is a file in the directory the
control plane names (GRAYSPACE_JOB_COMMANDS, the deployment's run/commands), and the supervisor
stops what is still listed once the worker is gone (control/supervisor.py stop_commands).

    <directory>/<pgid>   {"pgid", "start", "job", "command"}

start is the group leader's start time (/proc/<pid>/stat), which tells a recorded group from
another process that later got its number.
"""
import contextlib
import json
import os
from pathlib import Path
from typing import Dict, List, Optional

ENV = "GRAYSPACE_JOB_COMMANDS"


def start_time(pid: int) -> Optional[int]:
    """When the process started, in clock ticks since boot; None when there is no such process."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        # The command's name, in parentheses, may itself hold spaces and parentheses
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def note(pid: int, job: str, command: str) -> Optional[Path]:
    """List a command that just started (its PID is its process group's). None when no control
    plane asked (the CLI, a backend on its own) or the file can't be written."""
    directory = os.environ.get(ENV)
    if not directory:
        return None
    path = Path(directory) / str(pid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pgid": pid, "start": start_time(pid), "job": job, "command": command}) + "\n")
    except OSError:
        return None
    return path


def forget(path: Optional[Path]):
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink()


def listed(directory: Path) -> List[Dict]:
    """The commands on record, each with the path of its file. Files that don't parse are dropped."""
    found = []
    with contextlib.suppress(OSError):
        for path in sorted(Path(directory).iterdir()):
            try:
                entry = json.loads(path.read_text())
                found.append({"pgid": int(entry["pgid"]), "start": entry.get("start"), "job": entry.get("job"),
                              "command": entry.get("command"), "path": path})
            except (OSError, ValueError, KeyError, TypeError):
                forget(path)
    return found


def _running(pgid: int) -> bool:
    """Whether any process of the group runs. Not a zombie: an orphan's reaper (PID 1 in a container)
    may never collect it, and it holds nothing."""
    with contextlib.suppress(OSError):
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                state, _, group = Path(f"/proc/{name}/stat").read_text().rsplit(")", 1)[1].split()[:3]
            except (OSError, ValueError, IndexError):
                continue
            if int(group) == pgid and state != "Z":
                return True
    return False


def alive(entry: Dict) -> bool:
    """Whether the recorded group still has running processes. A group's number isn't given to a new
    process while the group exists, so a leader with another start time means the recorded group is gone."""
    started = start_time(entry["pgid"])
    if started is not None and entry.get("start") is not None and started != entry["start"]:
        return False
    return _running(entry["pgid"])


def signal_group(entry: Dict, sig: int) -> bool:
    if not alive(entry):
        return False
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(entry["pgid"], sig)
        return True
    return False
