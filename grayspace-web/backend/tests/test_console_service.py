"""The console logs in to an enclave host as its login user when the spec gives it one, else to a VM
as the user it takes logins as, and to every other guest as the configured account (a Linux VM's
root is told to log in as grayspace and disconnected)."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services import console_service as module
from services.slices import store


def host(hostname, type, os_family="ubuntu", login=None):
    return SimpleNamespace(hostname=hostname, type=type, os_family=os_family, login=login)


INSTANCES = [
    SimpleNamespace(allocation=SimpleNamespace(hosts=[
        host("e1-web", "lxc"), host("e1-dc", "vm"), host("e1-win", "vm", "windows"),
        host("e1-ws", "lxc", login="analyst"), host("e1-app", "vm", login="dev"),
    ])),
    SimpleNamespace(allocation=None),  # an instance that failed before allocating
]


class LoginUser(unittest.TestCase):
    def login_user(self, hostname):
        with patch.object(store, "live_instances", return_value=INSTANCES):
            return module.ConsoleManager()._login_user(hostname)

    def test_a_linux_vm_is_reached_as_its_cloud_init_user(self):
        self.assertEqual(self.login_user("e1-dc"), "grayspace")

    def test_a_windows_vm_is_reached_as_administrator(self):
        self.assertEqual(self.login_user("e1-win"), "Administrator")

    def test_a_host_with_a_login_user_is_reached_as_it(self):
        self.assertEqual(self.login_user("e1-ws"), "analyst")
        self.assertEqual(self.login_user("e1-app"), "dev")

    def test_containers_and_core_guests_keep_the_configured_account(self):
        self.assertIsNone(self.login_user("e1-web"))
        self.assertIsNone(self.login_user("r1-nyc"))


class CreateSession(unittest.TestCase):
    def test_the_session_logs_in_as_the_guest_user(self):
        manager = module.ConsoleManager()
        session = MagicMock()

        async def connect(cols, rows):
            return True
        session.connect.side_effect = connect
        with patch.object(manager, "_get_container_ip", return_value="10.0.0.9"), \
                patch.object(store, "live_instances", return_value=INSTANCES), \
                patch.object(module.ssh_client, "create_interactive_session", return_value=session) as create:
            self.assertIsNotNone(asyncio.run(manager.create_session("e1-dc")))
        create.assert_called_once_with("10.0.0.9", "grayspace")


if __name__ == "__main__":
    unittest.main()
