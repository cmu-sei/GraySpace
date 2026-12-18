"""What a job has made of each guest so far: pending, creating, created, configuring, done or error.

Read from the output people already read, line by line as a job's commands print it
(JobContext._line): Terraform's `<address>: Creating...`, `Creation complete` and its `Error:` blocks
with their `with <address>`, and Ansible's `ok:`/`changed:`/`fatal:` `[host]` and play recap. Resource
keys and inventory names are the guests' hostnames in the core's module and an enclave's, so a line
names its guest. The logs and scripts/converge.sh stay as they are; if parsing proves brittle,
`terraform apply -json` and an Ansible callback would feed the same Tracker.

The guests come from what the job builds: the tfvars for the core (routers by ISP, each DNS server
and CA with its router's ISP, Prometheus), the allocation for an enclave (edges and hosts). A job's
progress is known from the stage that makes or configures them; jobs that build nothing (destroys,
plans) have none.

Kept in memory while the job runs and in `<data>/jobs/<id>.progress`, so it is there after a
restart, and for jobs the CLI runs.
"""
import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from models.instances import JobRecord
from services.slices import store

logger = logging.getLogger(__name__)

STATES = ("pending", "creating", "created", "configuring", "done", "error")
RANK = {state: i for i, state in enumerate(STATES)}

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# proxmox_virtual_environment_container.routers["lum-for"]: Creating...
TF_GUEST = re.compile(r'^(?:module\.\S+?\.)?proxmox_virtual_environment_(?:container|vm)\.(\w+)(?:\["([^"]+)"\])?: '
                      r"(Creating|Still creating|Creation complete|Modifying|Still modifying|Modifications complete|"
                      r"Destroying|Still destroying|Destruction complete)")
TF_VERBS = {"Creating": "creating", "Still creating": "creating", "Creation complete": "created",
            # A change in place, or the first half of a replacement: the guest isn't as asked until it completes
            "Modifying": "creating", "Still modifying": "creating", "Modifications complete": "created",
            "Destroying": "creating", "Still destroying": "creating", "Destruction complete": "creating"}
# │ Error: error creating container: ...        │   with proxmox_virtual_environment_container.routers["lum-for"],
TF_ERROR = re.compile(r"^[│|]?\s*Error: (.+)")
TF_WITH = re.compile(r"^[│|]?\s+with (\S+?),?\s*$")
TF_END = re.compile(r"^[╵╷]")
# changed: [lum-for]    ok: [mb-web01 -> localhost]    fatal: [lum-for]: FAILED! => {"msg": "..."}
ANSIBLE_TASK = re.compile(r"^(ok|changed|skipping|rescued|fatal|failed|unreachable): \[([^\]\s]+)(?: -> [^\]]*)?\](.*)")
ANSIBLE_RECAP = re.compile(r"^(\S+)\s+: ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)")
ANSIBLE_MESSAGE = re.compile(r'"msg": "((?:[^"\\]|\\.)*)"')

# Seconds between writes of a running job's file: a full core's apply prints hundreds of lines a second
WRITE_EVERY = 1.0
ERROR_CHARS = 300

TRACKERS: Dict[str, "Tracker"] = {}


def _path(job_id: str):
    return store.job_log(job_id).with_suffix(".progress")


def _guest_of(address: str) -> str:
    """The guest a Terraform address is of: its key, or its name when it has none (the core's prometheus)."""
    keyed = re.search(r'\["([^"]+)"\]$', address)
    return keyed.group(1) if keyed else address.rsplit(".", 1)[-1]


class Tracker:
    """One job's guests and what its output has said of each."""

    def __init__(self, job_id: str, root: Dict[str, str], guests: Dict[str, Dict[str, Optional[str]]]):
        self.job_id = job_id
        self.root = root
        self.guests: Dict[str, Dict[str, Any]] = {
            name: {"kind": g["kind"], "group": g.get("group"), "state": "pending", "tasks": 0, "error": None} for name, g in guests.items()}
        self._error: Optional[str] = None  # the Terraform error block being read
        self._recap = False
        self._fatal: Optional[Tuple[str, str, Optional[str]]] = None  # the last failed task: host, and what it was before
        self._dirty = True
        self._written = 0.0

    def _set(self, name: str, state: str, error: Optional[str] = None):
        guest = self.guests.get(name)
        if guest is None:  # the core's routers in an enclave's attach play, localhost, another module's resource
            return
        if guest["state"] != state or guest["error"] != error:
            guest["state"], guest["error"] = state, error
            self._dirty = True

    def at_least(self, state: str):
        """Every guest has come at least this far: the stage that brings them there is over. Clears errors:
        a stage that ended well got past them (converge applies until nothing is left to change)."""
        for name, guest in self.guests.items():
            if guest["state"] == "error" or RANK[guest["state"]] < RANK[state]:
                self._set(name, state)

    def feed(self, raw: str):
        line = ANSI.sub("", raw).rstrip()
        found = TF_GUEST.match(line)
        if found:
            self._set(found.group(2) or found.group(1), TF_VERBS[found.group(3)])
            return
        if self._error is not None:
            where = TF_WITH.match(line)
            if where:
                self._set(_guest_of(where.group(1)), "error", self._error[:ERROR_CHARS])
                self._error = None
            elif TF_END.match(line):
                self._error = None
            return
        failure = TF_ERROR.match(line)
        if failure:
            self._error = failure.group(1).strip()
            return
        task = ANSIBLE_TASK.match(line)
        if task:
            self._recap = False
            self._task(*task.groups())
            return
        if line.startswith("PLAY RECAP"):
            self._recap = True
            return
        if self._recap:
            recap = ANSIBLE_RECAP.match(line)
            if recap:
                host, _, _, unreachable, failed = recap.groups()
                if int(unreachable) or int(failed):
                    known = self.guests.get(host)
                    self._set(host, "error", (known or {}).get("error") or ("unreachable" if int(unreachable) else "a task failed"))
                else:
                    self._set(host, "done")
            elif line.strip():
                self._recap = False
        if line.strip() == "...ignoring" and self._fatal:
            # The play goes on past that failure: it wasn't one
            host, state, error = self._fatal
            self._set(host, state, error)
            self._fatal = None

    def _task(self, result: str, host: str, rest: str):
        guest = self.guests.get(host)
        if guest is None:
            return
        if result in ("fatal", "failed", "unreachable"):
            self._fatal = (host, "configuring", None)
            message = ANSIBLE_MESSAGE.search(rest)
            text = rest.strip(" :=>") or "a task failed"
            if message:
                try:
                    text = json.loads(f'"{message.group(1)}"')
                except ValueError:
                    text = message.group(1)
            self._set(host, "error", ("unreachable: " if "UNREACHABLE" in rest else "") + str(text)[:ERROR_CHARS])
            return
        if result in ("ok", "changed"):
            guest["tasks"] += 1
            self._dirty = True
        # A task after a failure that was rescued or ignored, or a second run: it is being configured
        self._set(host, "configuring")

    def snapshot(self) -> Dict[str, Any]:
        return {"root": self.root, "guests": self.guests}

    def flush(self, force: bool = False):
        if not self._dirty or (not force and time.monotonic() - self._written < WRITE_EVERY):
            return
        try:
            store.write_json(_path(self.job_id), self.snapshot())
        except OSError:
            logger.exception("Can't write job %s's progress", self.job_id)
        self._dirty, self._written = False, time.monotonic()


# --- What a job builds ---


def _core_guests(job: JobRecord):
    from services.base_jobs import tfvars_path

    data = json.loads(tfvars_path().read_text())
    routers = data.get("routers") or {}
    guests: Dict[str, Dict[str, Optional[str]]] = {name: {"kind": "router", "group": r.get("isp_name")} for name, r in routers.items()}
    for key in ("core_dns", "core_ca"):
        for name, service in (data.get(key) or {}).items():
            guests[name] = {"kind": "service", "group": (routers.get(service.get("router")) or {}).get("isp_name")}
    guests["prometheus"] = {"kind": "service", "group": None}
    version = (data.get("base") or {}).get("name")
    return {"id": "core", "kind": "core", "label": f"Core {version}" if version else "Core"}, guests


def _instance_guests(job: JobRecord):
    record = store.get_instance(job.target)
    alloc = record.allocation if record else None
    if alloc is None:
        return None, {}
    # Sites as groups once there are several; one site's hosts are the enclave's
    several = len(alloc.sites) > 1
    guests: Dict[str, Dict[str, Optional[str]]] = {s.edge: {"kind": "edge", "group": s.name if several else None} for s in alloc.sites}
    for host in alloc.hosts:
        guests[host.hostname] = {"kind": "host", "group": host.site if several else None}
    return {"id": record.id, "kind": "enclave", "label": f"Enclave {record.id}"}, guests


SOURCES = {"deploy_base": _core_guests, "configure_base": _core_guests, "create_instance": _instance_guests}


# --- The job's side (services/slices/runner.py) ---


def on_stage(job: JobRecord, name: str):
    """A job is at a stage. From the one that makes or configures its guests, they are tracked."""
    source = SOURCES.get(job.kind)
    marks = [job.stages.index(s) for s in ("apply", "configure") if s in job.stages]
    if source is None or not marks or name not in job.stages or job.stages.index(name) < min(marks):
        return
    at = job.stages.index(name)
    tracker = TRACKERS.get(job.id)
    if tracker is None:
        try:
            root, guests = source(job)
        except Exception:  # progress is a view of the job, never a reason for it to fail
            logger.exception("Can't tell what job %s builds", job.id)
            return
        if not guests:
            return
        tracker = TRACKERS[job.id] = Tracker(job.id, root, guests)
    # Past apply (or a job without one, which configures what exists), every guest is there; past configure, done
    if "apply" not in job.stages or at > job.stages.index("apply"):
        tracker.at_least("created")
    if "configure" in job.stages and at > job.stages.index("configure"):
        tracker.at_least("done")
    tracker.flush(force=True)


def feed(job_id: str, line: str):
    tracker = TRACKERS.get(job_id)
    if tracker is None:
        return
    try:
        tracker.feed(line)
    except Exception:
        logger.exception("Can't read a line of job %s for its progress", job_id)
    tracker.flush()


def finish(job_id: str, succeeded: bool):
    tracker = TRACKERS.pop(job_id, None)
    if tracker is None:
        return
    if succeeded:
        tracker.at_least("done")
    tracker.flush(force=True)


async def simulate(ctx, job: JobRecord, name: str, seconds: float, failing: bool):
    """A simulated job's stage (services/dev_jobs.py): the lines Terraform and Ansible would print for each
    guest, a few guests at a time over the stage's seconds, so the simulation shows progress and exercises
    what reads it. A stage set to fail fails one guest first."""
    import asyncio

    tracker = TRACKERS.get(job.id)
    if tracker is None or name not in ("apply", "configure"):
        await asyncio.sleep(seconds)
        return
    names = list(tracker.guests)
    waves = 4
    size = max(1, math.ceil(len(names) / waves))
    resource = {"router": "routers", "service": "core_dns", "edge": "edge", "host": "lxc"}

    def address(guest: str) -> str:
        if guest == "prometheus":
            return "proxmox_virtual_environment_container.prometheus"
        return f'proxmox_virtual_environment_container.{resource[tracker.guests[guest]["kind"]]}["{guest}"]'

    unlucky = names[-1] if failing else None
    for start in range(0, len(names), size):
        wave = names[start:start + size]
        for guest in wave:
            ctx.output(f"{address(guest)}: Creating..." if name == "apply" else f"changed: [{guest}]")
        await asyncio.sleep(seconds / waves)
        for guest in wave:
            if guest == unlucky and name == "apply":
                for line in ("╷", "│ Error: error creating container: simulated failure", "│ ", f"│   with {address(guest)},", "╵"):
                    ctx.output(line)
            elif guest == unlucky:
                ctx.output(f'fatal: [{guest}]: FAILED! => {{"changed": false, "msg": "simulated failure"}}')
            else:
                ctx.output(f"{address(guest)}: Creation complete after 1s [id=simulated]" if name == "apply" else f"ok: [{guest}]")
    if name == "configure":
        ctx.output("PLAY RECAP *********************************************************************")
        for guest in names:
            ctx.output(f"{guest:<26} : ok=2    changed=1    unreachable=0    failed={1 if guest == unlucky else 0}    skipped=0    rescued=0    ignored=0")


# --- The API's side (GET /api/v1/jobs/{id}/progress) ---


def _read(job_id: str) -> Optional[Dict[str, Any]]:
    tracker = TRACKERS.get(job_id)
    if tracker is not None:
        return tracker.snapshot()
    try:
        return store.read_json(_path(job_id))
    except (OSError, ValueError):
        return None


def _rollup(children: List[Dict[str, Any]]) -> str:
    states = {c["state"] for c in children}
    if "error" in states:
        return "error"
    if states <= {"done"}:
        return "done" if states else "pending"
    if states <= {"pending"}:
        return "pending"
    if states <= {"created", "configuring", "done"}:
        return "configuring" if states & {"configuring", "done"} else "created"
    return "creating"


def _group(node: Dict[str, Any], children: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {**node, "state": _rollup(children), "done": sum(c["done"] for c in children), "total": sum(c["total"] for c in children),
            "children": children}


def _job_tree(job: JobRecord) -> Optional[Dict[str, Any]]:
    data = _read(job.id)
    if not data or not data.get("guests"):
        return None

    def leaf(name: str, guest: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": name, "label": name, "kind": guest["kind"], "state": guest["state"], "done": int(guest["state"] == "done"), "total": 1,
                "tasks": guest.get("tasks") or None, "error": guest.get("error"), "job": job.id, "children": []}

    groups: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for name in sorted(data["guests"]):
        groups.setdefault(data["guests"][name].get("group"), []).append(leaf(name, data["guests"][name]))
    children = [_group({"id": f"{data['root']['id']}/{group}", "label": group, "kind": "group", "job": job.id}, groups[group])
                for group in sorted(g for g in groups if g)]
    return _group({**data["root"], "job": job.id}, children + groups.get(None, []))


def tree(job: JobRecord) -> Optional[Dict[str, Any]]:
    """The job's guests as a tree with their states, or None when it has nothing to show (yet).

    A core job: the core, its ISPs, their routers and services. An enclave's: the enclave and its hosts (by
    site when it has several). A rollout: one branch for each stage that builds something, from the job that
    stage ran; a stage that hasn't started is a branch without guests."""
    if job.kind != "rollout":
        return _job_tree(job)
    children_of = (job.result or {}).get("children") or {}
    branches = []
    for stage in job.stages:
        step, _, target = stage.partition(":")
        if step not in ("base", "create"):
            continue
        child = store.get_job(children_of[stage]) if stage in children_of else None
        branch = _job_tree(child) if child else None
        if branch is None:
            state = {"succeeded": "done", "failed": "error", "running": "creating"}.get(child.state, "pending") if child else "pending"
            branch = {"id": "core" if step == "base" else target, "label": "Core" if step == "base" else f"Enclave {target}",
                      "kind": "core" if step == "base" else "enclave", "state": state, "done": 0, "total": 0,
                      "job": child.id if child else None, "children": []}
        branches.append({**branch, "stage": stage})
    if not branches:
        return None
    return _group({"id": job.id, "label": "Deployment", "kind": "deployment", "job": job.id}, branches)
