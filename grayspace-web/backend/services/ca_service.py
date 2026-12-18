"""Certificate Authority service for managing step-ca instances."""
import asyncio
import json
import logging
import random
from typing import Any, Dict, List, Optional

from services.proxmox_client import proxmox_client
from services.ssh_client import ssh_client
from services.topology_service import topology_service

logger = logging.getLogger(__name__)

CA_PASSWORD = "grayspace-ca"
STEPPATH = "/etc/step-ca"
PASSWORD_FILE = f"{STEPPATH}/secrets/password.txt"
ROOT_CERT = f"{STEPPATH}/certs/root_ca.crt"

# Each CA's web app (ansible/templates/ca-web-ui.py.j2) has its own accounts, whose users see only
# their own certificates. GraySpace is its admin: it asks on the CA itself, over SSH, with the
# token the app keeps in a file only root reads. The token is read there, inside the command, so
# it never leaves the host. A CA configured before the app had accounts has no such file: curl
# then sends no such header, and that app asks for none.
WEB_UI = "http://localhost"
ADMIN_TOKEN_FILE = f"{STEPPATH}/web-ui/admin.token"
ADMIN_HEADER = f'-H "X-GraySpace-CA-Token: $(cat {ADMIN_TOKEN_FILE} 2>/dev/null)"'
# What GraySpace issues belongs to this owner in the app, which no account there can be
OWNER = "grayspace"


def _quote(value: str) -> str:
    """A word for the CA's shell, in single quotes."""
    return "'" + value.replace("'", "'\\''") + "'"


def _json_body(body: Dict[str, Any]) -> str:
    """-d and its JSON, quoted for the CA's shell."""
    return f"-H 'Content-Type: application/json' -d {_quote(json.dumps(body))}"


class CAService:
    """Service for interacting with step-ca instances on CA containers."""

    def _get_ca_url(self) -> str:
        """Get the step-ca API URL for commands running on the CA itself."""
        return "https://localhost"

    def _get_management_ip(self, hostname: str) -> Optional[str]:
        """Get the management IP for SSH access to a CA container."""
        return proxmox_client.get_container_management_ip(hostname)

    def _get_deployed_ca_hostnames(self) -> List[str]:
        """Get list of deployed CA hostnames."""
        return [
            s["hostname"] for s in topology_service.get_ca_servers()
            if s["deployed"]
        ]

    async def get_certificates(self, hostname: str) -> List[Dict[str, Any]]:
        """Every certificate a CA's web app has issued, newest first, each with its `owner`: an
        account of that app, or `grayspace` for GraySpace's own (with a `note`, such as the
        enclave). `owner` is None from a CA whose app has no accounts yet (task configure)."""
        ip = await asyncio.to_thread(self._get_management_ip, hostname)
        if not ip:
            raise RuntimeError(f"Cannot resolve management IP for '{hostname}'")

        # A CA that can't be reached over SSH raises, as before; one that answers nothing usable
        # lists nothing
        cmd = f"curl -s {ADMIN_HEADER} {WEB_UI}/api/certificates 2>/dev/null || echo '{{\"certificates\":[]}}'"
        exit_code, stdout, stderr = await ssh_client.execute_command(ip, cmd, timeout=10)
        try:
            data = json.loads(stdout.strip())
            if "certificates" not in data:
                logger.warning(f"{hostname}'s web UI listed no certificates: {data.get('error') or stdout[:200]}")
            return [{**cert, "owner": cert.get("owner"), "note": cert.get("note")} for cert in data.get("certificates", [])]
        except (json.JSONDecodeError, Exception) as e:
            logger.warning(f"Failed to get certificates from {hostname}: {e}")
            return []

    async def get_root_certificate(self, hostname: str) -> Optional[str]:
        """A CA's root certificate (PEM), or None when the CA can't be reached."""
        ip = await asyncio.to_thread(self._get_management_ip, hostname)
        if not ip:
            return None
        exit_code, stdout, _ = await ssh_client.execute_command(ip, f"cat {ROOT_CERT}", timeout=15)
        if exit_code != 0 or "BEGIN CERTIFICATE" not in stdout:
            return None
        return stdout.strip() + "\n"

    async def get_ca_bundle(self) -> Dict[str, Optional[str]]:
        """{CA hostname: root PEM or None} for every deployed CA."""
        return {h: await self.get_root_certificate(h) for h in await asyncio.to_thread(self._get_deployed_ca_hostnames)}

    async def issue_certificate(self, domain: str, ca_hostname: Optional[str] = None,
                                sans: Optional[List[str]] = None, not_after: Optional[str] = None,
                                owner: Optional[str] = None, note: Optional[str] = None) -> Dict[str, Any]:
        """Issue a certificate for a domain using a CA's step-ca instance.

        sans adds names to the certificate; not_after sets its validity (e.g. "720h"), up to the
        CA's maximum. Both need the CA web UI (task configure).

        The CA's web app records the certificate as GraySpace's (owner `grayspace`), or as the
        account `owner` names, with `note` (what it is for, such as the enclave)."""
        deployed_cas = await asyncio.to_thread(self._get_deployed_ca_hostnames)
        if not deployed_cas:
            return {"success": False, "message": "No CA servers are deployed"}

        if ca_hostname:
            if ca_hostname not in deployed_cas:
                return {"success": False, "message": f"CA '{ca_hostname}' is not deployed"}
        else:
            ca_hostname = random.choice(deployed_cas)

        ip = await asyncio.to_thread(self._get_management_ip, ca_hostname)
        if not ip:
            return {"success": False, "message": f"Cannot resolve management IP for '{ca_hostname}'"}

        body: Dict[str, Any] = {"domain": domain, "owner": owner or OWNER}
        if sans:
            body["sans"] = list(sans)
        if not_after:
            body["not_after"] = not_after
        if note:
            body["note"] = note
        cmd = f"curl -s -X POST {WEB_UI}/api/issue {ADMIN_HEADER} {_json_body(body)}"

        exit_code, stdout, stderr = await ssh_client.execute_command(ip, cmd, timeout=30)

        if exit_code != 0:
            error_msg = stderr.strip() or stdout.strip()
            return {"success": False, "message": f"Certificate issuance failed: {error_msg}", "ca_hostname": ca_hostname}

        try:
            result = json.loads(stdout.strip())
        except json.JSONDecodeError:
            return {"success": False, "message": f"Invalid response from CA: {stdout[:200]}", "ca_hostname": ca_hostname}

        if not result.get("success"):
            return {"success": False, "message": result.get("error", "Unknown error"), "ca_hostname": ca_hostname}

        return {
            "success": True,
            "message": f"Certificate issued for {domain} by {ca_hostname}",
            "certificate": result.get("certificate", ""),
            "private_key": result.get("private_key", ""),
            "ca_hostname": ca_hostname,
        }

    async def revoke_certificate(self, hostname: str, serial: str, reason: Optional[str] = None) -> Dict[str, Any]:
        """Revoke a certificate by serial number, whoever owns it.

        Through the CA's web app, so its list (the CA view's, and the owner's own) says revoked.
        A CA whose app has no accounts yet (no admin token: task configure) is asked with step,
        as before. Either way it is step-ca's revoke: no CRL or OCSP is configured, so it stops
        renewal, and clients accept the certificate until it expires."""
        ip = await asyncio.to_thread(self._get_management_ip, hostname)
        if not ip:
            return {"success": False, "message": f"Cannot resolve management IP for '{hostname}'"}

        body = {"serial": serial}
        if reason:
            body["reason"] = reason
        reason_flag = f"--reason {_quote(reason)}" if reason else ""

        # step ca revoke takes no provisioner flags: it needs a revocation token, minted with the
        # admin provisioner's password
        ca = f"--ca-url {self._get_ca_url()} --root {ROOT_CERT}"
        cmd = (
            f"if [ -r {ADMIN_TOKEN_FILE} ]; then "
            f"curl -s --fail-with-body -X POST {WEB_UI}/api/revoke {ADMIN_HEADER} {_json_body(body)}; "
            f"else "
            f"export STEPPATH={STEPPATH}; "
            f"token=$(step ca token {_quote(serial)} --revoke --provisioner admin "
            f"--password-file {PASSWORD_FILE} {ca} 2>/tmp/grayspace-revoke.err) "
            f"|| {{ cat /tmp/grayspace-revoke.err; exit 1; }}; "
            f"step ca revoke {_quote(serial)} --token \"$token\" {ca} {reason_flag} 2>&1; "
            f"fi"
        )

        exit_code, stdout, stderr = await ssh_client.execute_command(ip, cmd, timeout=15)

        # The app answers in JSON, with its reason when it refuses; step in words. Both fail
        # with an exit code
        try:
            answer = json.loads(stdout.strip())
        except json.JSONDecodeError:
            answer = None
        if isinstance(answer, dict) and answer.get("success") is False:
            return {"success": False, "message": f"Revocation failed: {answer.get('error') or 'unknown error'}"}
        if exit_code != 0:
            error_msg = stderr.strip() or stdout.strip() or f"no answer from {hostname}'s web UI"
            return {"success": False, "message": f"Revocation failed: {error_msg}"}

        return {"success": True, "message": f"Certificate {serial} revoked on {hostname}"}


ca_service = CAService()
