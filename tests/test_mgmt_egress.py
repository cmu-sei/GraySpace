"""scripts/mgmt_egress.py: task configure's egress window for the management firewall."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import mgmt_egress  # noqa: E402


class FakeApi:
    def __init__(self):
        self.rules = [{"pos": 0, "enable": 0}, {"pos": 1, "enable": 0}]
        self.during = None

    def call(self, method, path, data=None):
        if method == "GET":
            return self.rules
        self.rules[int(path.rsplit("/", 1)[1])]["enable"] = data["enable"]

    def state(self):
        return [r["enable"] for r in self.rules]


class EgressScript(unittest.TestCase):
    def state_file(self, value):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        path = d / "terraform.tfstate"
        path.write_text(json.dumps({"outputs": {"mgmt_firewall": {"value": value}}}))
        return path

    def test_the_group_comes_from_the_core_state(self):
        self.assertEqual(mgmt_egress.egress_group(self.state_file({"mode": "enforce", "groups": {"egress": "abc-egress"}})), "abc-egress")
        self.assertIsNone(mgmt_egress.egress_group(self.state_file(None)))
        self.assertIsNone(mgmt_egress.egress_group(Path("/nonexistent")))

    def test_run_opens_every_rule_and_closes_them_whatever_happens(self):
        api = FakeApi()
        seen = []
        with patch.object(mgmt_egress, "egress_group", return_value="abc-egress"), patch.object(mgmt_egress, "Api", return_value=api), \
                patch.object(mgmt_egress.subprocess, "call", side_effect=lambda cmd: seen.append((cmd, api.state())) or 2):
            rc = mgmt_egress.main(["run", "--", "ansible-playbook", "main.yml"])
        self.assertEqual(rc, 2)  # the command's exit code
        self.assertEqual(seen, [(["ansible-playbook", "main.yml"], [1, 1])])
        self.assertEqual(api.state(), [0, 0])

    def test_off_just_runs_the_command(self):
        with patch.object(mgmt_egress, "egress_group", return_value=None), patch.object(mgmt_egress, "Api") as api, \
                patch.object(mgmt_egress.subprocess, "call", return_value=0) as call:
            self.assertEqual(mgmt_egress.main(["run", "--", "true"]), 0)
        api.assert_not_called()
        call.assert_called_once_with(["true"])

    def test_close(self):
        api = FakeApi()
        api.rules[1]["enable"] = 1
        with patch.object(mgmt_egress, "egress_group", return_value="abc-egress"), patch.object(mgmt_egress, "Api", return_value=api):
            mgmt_egress.main(["close"])
        self.assertEqual(api.state(), [0, 0])


if __name__ == "__main__":
    unittest.main()
