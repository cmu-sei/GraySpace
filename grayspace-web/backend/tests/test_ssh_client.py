"""The SSH key is read again after a reset (a deploy writes a new one; services/base_jobs.refresh)."""

import unittest
from unittest.mock import patch

from services import ssh_client as module


class KeyReload(unittest.TestCase):
    def test_reset_reads_the_key_again(self):
        client = module.SSHClient()
        with patch.object(module.paramiko.RSAKey, "from_private_key_file", side_effect=["old", "new"]) as read:
            self.assertEqual(client._load_key(), "old")
            self.assertEqual(client._load_key(), "old")
            client.reset()
            self.assertEqual(client._load_key(), "new")
        self.assertEqual(read.call_count, 2)


class Login(unittest.TestCase):
    def run_command(self, **kwargs):
        import asyncio
        from unittest.mock import MagicMock

        client = module.SSHClient()
        paramiko_client = MagicMock()
        paramiko_client.exec_command.return_value = (MagicMock(), MagicMock(), MagicMock())
        with patch.object(client, "_load_key", return_value="key"), \
                patch.object(module.paramiko, "SSHClient", return_value=paramiko_client), \
                patch.object(module.mgmt_net, "connect", return_value="sock"), \
                patch.object(module.settings, "ssh_username", "root"):
            asyncio.run(client.execute_command("10.0.0.5", "true", **kwargs))
        return paramiko_client.connect.call_args.kwargs["username"]

    def test_commands_run_as_the_configured_user(self):
        self.assertEqual(self.run_command(), "root")

    def test_a_command_can_name_its_user(self):
        # A Linux VM takes logins as its cloud-init user, not root (services/slices/render.login_user)
        self.assertEqual(self.run_command(username="grayspace"), "grayspace")

    def connect_session(self, **kwargs):
        import asyncio
        from unittest.mock import MagicMock

        client = module.SSHClient()
        paramiko_client = MagicMock()
        with patch.object(client, "_load_key", return_value="key"), \
                patch.object(module.paramiko, "SSHClient", return_value=paramiko_client), \
                patch.object(module.mgmt_net, "connect", return_value="sock"), \
                patch.object(module.settings, "ssh_username", "root"):
            self.assertTrue(asyncio.run(client.create_interactive_session("10.0.0.5", **kwargs).connect()))
        return paramiko_client.connect.call_args.kwargs["username"]

    def test_a_console_logs_in_as_the_configured_user(self):
        self.assertEqual(self.connect_session(), "root")

    def test_a_console_can_name_its_user(self):
        # services/console_service: an enclave VM's console logs in as its cloud-init user
        self.assertEqual(self.connect_session(username="grayspace"), "grayspace")


if __name__ == "__main__":
    unittest.main()
