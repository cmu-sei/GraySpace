#!/usr/bin/env python3
"""Run a command with the management firewall's egress window open (docs/deployments.md,
Management isolation): what guests may reach on management (management_allow: the proxy, the
resolver; and direct 80/443) is open only while GraySpace runs Ansible.

    scripts/mgmt_egress.py run -- ansible-playbook main.yml   # task configure
    scripts/mgmt_egress.py close                              # after a crash

Reads the core state's mgmt_firewall output (terraform/terraform.tfstate): without it the firewall
is off and the command just runs. Talks to the Proxmox API with the environment file's
PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN (or PROXMOX_VE_USERNAME and PROXMOX_VE_PASSWORD),
directly, as Terraform's provider does. The API jobs do the same (services/mgmt_firewall.py).
Standard library only: task configure runs it without the backend's venv.
"""

import json
import os
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def egress_group(state_file: Path = ROOT / "terraform" / "terraform.tfstate"):
    try:
        value = json.loads(state_file.read_text()).get("outputs", {}).get("mgmt_firewall", {}).get("value")
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("mode") not in ("audit", "enforce"):
        return None
    return value["groups"]["egress"]


class Api:
    def __init__(self, env=os.environ):
        endpoint = env.get("PROXMOX_VE_ENDPOINT", "").rstrip("/")
        if not endpoint:
            raise SystemExit("mgmt_egress: PROXMOX_VE_ENDPOINT isn't set")
        self.base = f"{endpoint}/api2/json"
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # as the backend (PROXMOX_VERIFY_SSL false) and the provider (insecure)
        # Directly: the guests' proxy settings are for the guests
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
        self.headers = {}
        if env.get("PROXMOX_VE_API_TOKEN"):
            self.headers["Authorization"] = f"PVEAPIToken={env['PROXMOX_VE_API_TOKEN']}"
        elif env.get("PROXMOX_VE_USERNAME") and env.get("PROXMOX_VE_PASSWORD"):
            ticket = self.call("POST", "/access/ticket", {"username": env["PROXMOX_VE_USERNAME"], "password": env["PROXMOX_VE_PASSWORD"]})
            self.headers = {"Cookie": f"PVEAuthCookie={ticket['ticket']}", "CSRFPreventionToken": ticket["CSRFPreventionToken"]}
        else:
            raise SystemExit("mgmt_egress: no Proxmox credentials (PROXMOX_VE_API_TOKEN, or PROXMOX_VE_USERNAME and PROXMOX_VE_PASSWORD)")

    def call(self, method, path, data=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(self.base + path, data=body, method=method, headers=self.headers)
        with self.opener.open(request, timeout=30) as response:
            return json.loads(response.read() or b"{}").get("data")


def set_egress(api: Api, group: str, enabled: bool) -> int:
    """Turn every rule of the egress group on or off; how many there are."""
    rules = api.call("GET", f"/cluster/firewall/groups/{urllib.parse.quote(group)}") or []
    for rule in rules:
        api.call("PUT", f"/cluster/firewall/groups/{urllib.parse.quote(group)}/{rule['pos']}", {"enable": 1 if enabled else 0})
    return len(rules)


def main(argv):
    if not argv or argv[0] not in ("run", "open", "close"):
        raise SystemExit(__doc__)
    command = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    group = egress_group()
    if group is None:
        return subprocess.call(command) if argv[0] == "run" else 0
    api = Api()
    if argv[0] == "close":
        print(f"Management firewall: closed {set_egress(api, group, False)} egress rules ({group})")
        return 0
    print(f"Management firewall: guests may reach management_allow and the internet on 80 and 443 for this run ({group})")
    set_egress(api, group, True)
    if argv[0] == "open":
        return 0
    try:
        return subprocess.call(command)
    finally:
        set_egress(api, group, False)
        print(f"Management firewall: egress closed ({group})")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
