"""Platform connections (control/platform.py, platform_api.py): the site file imported as the first
connections, deployments from before connections migrated, environment files from a placement, and
the routes admins and builders use."""

import json
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from control import envfile, platform, registry
from control.models import CreateDeployment, DeploymentOptions
from control.settings import settings
from control.supervisor import supervisor
from tests import AUTH
from tests.test_control_access import Base
from tests.test_control_registry import SITE, control_isolate

# Made per run, so they read as what they are: no real passwords
CRUCIBLE_PASSWORD = uuid.uuid4().hex
SSH_PASSWORD = uuid.uuid4().hex

CRUCIBLE_SITE = SITE + """export TF_VAR_configure_crucible=true
export TF_VAR_crucible_username="svc"
export TF_VAR_crucible_password="{crucible}"
export TF_VAR_crucible_token_url="https://c.test/keycloak/token"
export TF_VAR_crucible_auth_url="https://c.test/keycloak/auth"
export TF_VAR_crucible_client_id="tf"
export TF_VAR_crucible_client_scopes='["vm-api","player-api"]'
export TF_VAR_crucible_player_api_url="https://c.test/player/api"
export TF_VAR_crucible_vm_api_url="https://c.test/vm/api"
export TF_VAR_crucible_caster_api_url="https://c.test/caster/api"
export TF_VAR_crucible_user_id="u-1"
""".replace("{crucible}", CRUCIBLE_PASSWORD)


def legacy(deployment_id, proxmox=None, credentials=None, options=None):
    """A deployment record as it was before connections."""
    path = registry.directory(deployment_id)
    path.mkdir(parents=True)
    registry._write(path / "deployment.json", {"id": deployment_id, "name": deployment_id, "kind": "managed", "created": "t",
                                               "proxmox": proxmox or {}, "options": options or {}, "owner": None, "members": []})
    registry._write(path / "secrets.json", {"credentials": credentials} if credentials else {}, 0o600)


class Import(unittest.TestCase):
    def test_the_site_file_becomes_the_site_connection(self):
        tmp = control_isolate(self, site=CRUCIBLE_SITE)
        platform.import_site(lambda *_: None)
        view = platform.view()
        site = view["proxmox"][0]
        self.assertEqual((site["id"], site["host"], site["port"], site["auth"], site["secrets"], view["default_proxmox"]),
                         ("site", "pve-n1.example", 8443, "token", ["api_token"], "site"))
        self.assertEqual(site["nodes"], [{"name": "pve", "blockstore": "local-lvm"}])
        crucible = view["crucible"][0]
        self.assertEqual((crucible["id"], crucible["client_scopes"], crucible["service_user_id"], crucible["secrets"]),
                         ("site", ["vm-api", "player-api"], "u-1", ["password"]))
        # No secret value in the public file or the view; the secrets file is the server's alone
        self.assertNotIn("site@pve!t=1", (tmp / "deployments" / "platform.json").read_text())
        self.assertNotIn(CRUCIBLE_PASSWORD, json.dumps(view))
        self.assertEqual(os.stat(tmp / "deployments" / "platform-secrets.json").st_mode & 0o777, 0o600)
        # Once only
        platform.delete_crucible("site")
        platform.import_site(lambda *_: None)
        self.assertEqual(platform.view()["crucible"], [])

    def test_the_site_files_management_firewall_comes_along(self):
        mgmt = SITE + """export TF_VAR_mgmt_firewall="enforce"
export TF_VAR_mgmt_sources='["10.0.0.2"]'
export TF_VAR_mgmt_allow='[{"dest": "192.0.2.10", "dport": "3128"}, {"dest": "10.0.0.1", "dport": "53", "proto": "udp"}, {"dest": "10.9.0.0/24", "dport": "1000:2000"}]'
export GRAYSPACE_GHOSTS_API='[{"dest": "192.0.2.20", "dport": "5000"}]'
"""
        control_isolate(self, site=mgmt)
        platform.import_site(lambda *_: None)
        site = platform.view()["proxmox"][0]
        self.assertEqual((site["management_firewall"], site["management_sources"], site["management_allow"]),
                         ("enforce", ["10.0.0.2"], ["192.0.2.10:3128", "10.0.0.1:53/udp", "10.9.0.0/24:1000-2000"]))
        self.assertEqual(site["ghosts_api"], ["192.0.2.20:5000"])

    def test_a_site_file_without_management_sources_imports_it_off(self):
        control_isolate(self, site=SITE + 'export TF_VAR_mgmt_firewall="enforce"\n')
        logged = []
        platform.import_site(logged.append)
        self.assertEqual(platform.view()["proxmox"][0].get("management_firewall", "off"), "off")
        self.assertTrue(any("isn't usable" in m for m in logged), logged)

    def test_without_it_the_site_connection_is_off(self):
        control_isolate(self, site=SITE)
        platform.import_site(lambda *_: None)
        self.assertEqual(platform.view()["proxmox"][0].get("management_firewall", "off"), "off")

    def test_crucible_is_imported_only_when_it_was_on(self):
        control_isolate(self, site=CRUCIBLE_SITE.replace("TF_VAR_configure_crucible=true", "TF_VAR_configure_crucible=false"))
        platform.import_site(lambda *_: None)
        self.assertEqual(platform.view()["crucible"], [])


SEED = """
default_proxmox: lab
proxmox:
  - id: lab
    name: Lab cluster
    host: pve-lab.example
    port: 8443
    ssh_username: root
    nodes:
      - {name: pve1, blockstore: local-lvm, mgmt_bridge: vmbr0}
      - {name: pve2}
    default_node: pve2
    management_sources: [10.0.0.2]
    management_allow: ["192.0.2.10:3128"]
    ghosts_api: ["192.0.2.20:5000"]
  - id: spare
    host: pve-spare.example
    management_firewall: "off"
    nodes: [{name: pve}]
crucible:
  - id: crucible
    token_url: https://c.test/keycloak/token
    player_api_url: https://c.test/player/api
    client_id: tf
    client_scopes: [vm-api, player-api]
    username: svc
"""

SEED_SECRETS = """
proxmox:
  lab: {api_token: "lab@pve!t=1", ssh_password: "{ssh}"}
crucible:
  crucible: {password: "{crucible}"}
""".replace("{ssh}", SSH_PASSWORD).replace("{crucible}", CRUCIBLE_PASSWORD)


class Seed(unittest.TestCase):
    """GRAYSPACE_PLATFORM_SEED (platform.seed_connections): connections made on start, once each."""

    def setUp(self):
        self.tmp = control_isolate(self, site="")
        self.seed(SEED, SEED_SECRETS)

    def seed(self, text, secrets=None):
        (self.tmp / "seed.yaml").write_text(text)
        patches = {"platform_seed": str(self.tmp / "seed.yaml"), "platform_seed_secrets": None}
        if secrets is not None:
            (self.tmp / "seed-secrets.yaml").write_text(secrets)
            patches["platform_seed_secrets"] = str(self.tmp / "seed-secrets.yaml")
        for key, value in patches.items():
            p = patch.object(settings, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_the_seed_makes_its_connections_with_their_secrets(self):
        logged = []
        platform.seed_connections(logged.append)
        view = platform.view()
        lab, spare = view["proxmox"]
        self.assertEqual((lab["id"], lab["name"], lab["host"], lab["port"], lab["default_node"], view["default_proxmox"]),
                         ("lab", "Lab cluster", "pve-lab.example", 8443, "pve2", "lab"))
        self.assertEqual(lab["nodes"], [{"name": "pve1", "blockstore": "local-lvm", "mgmt_bridge": "vmbr0"}, {"name": "pve2"}])
        self.assertEqual(lab["secrets"], ["api_token", "ssh_password"])
        # A new connection's default, as the API's: management isolated, GHOSTS' API allowed
        self.assertEqual((lab["management_firewall"], lab["management_sources"], lab["ghosts_api"]),
                         ("enforce", ["10.0.0.2"], ["192.0.2.20:5000"]))
        self.assertEqual((spare["id"], spare.get("management_firewall", "off"), spare["secrets"]), ("spare", "off", []))
        crucible = view["crucible"][0]
        self.assertEqual((crucible["id"], crucible["client_scopes"], crucible["secrets"]), ("crucible", ["vm-api", "player-api"], ["password"]))
        self.assertEqual(platform.crucible("crucible")["password"], CRUCIBLE_PASSWORD)
        # Secrets stay in the secrets file
        self.assertNotIn(SSH_PASSWORD, (self.tmp / "deployments" / "platform.json").read_text())
        self.assertNotIn(CRUCIBLE_PASSWORD, json.dumps(view))
        self.assertEqual(len([m for m in logged if m.startswith("Made")]), 3)

    def test_secrets_may_be_in_the_seed_and_the_secrets_file_wins(self):
        self.seed(SEED.replace("    ssh_username: root\n", "    ssh_username: root\n    api_token: inline@pve!t=1\n    password: inline\n"),
                  SEED_SECRETS)
        platform.seed_connections(lambda *_: None)
        lab = platform.proxmox("lab")
        self.assertEqual((lab["api_token"], lab["password"]), ("lab@pve!t=1", "inline"))

    def test_each_connection_is_made_once_and_then_is_the_admins(self):
        platform.seed_connections(lambda *_: None)
        platform.put_proxmox("lab", {"name": "Renamed"}, False)
        platform.delete_proxmox("spare")
        platform.set_default(None)
        platform.seed_connections(lambda *_: None)
        view = platform.view()
        self.assertEqual([(c["id"], c["name"]) for c in view["proxmox"]], [("lab", "Renamed")])
        self.assertEqual(platform.data()["default_proxmox"], None)
        self.assertEqual(sorted(platform.data()["seeded"]), ["crucible/crucible", "proxmox/lab", "proxmox/spare"])

    def test_a_connection_added_to_the_seed_later_is_made(self):
        platform.seed_connections(lambda *_: None)
        self.seed(SEED + "  - id: later\n    token_url: https://d.test/token\n    player_api_url: https://d.test/player/api\n", SEED_SECRETS)
        platform.seed_connections(lambda *_: None)
        self.assertEqual([c["id"] for c in platform.view()["crucible"]], ["crucible", "later"])

    def test_a_connection_that_already_exists_is_left_as_it_is(self):
        platform.put_crucible("crucible", {"token_url": "https://admin.test/token", "player_api_url": "https://admin.test/player/api"}, True)
        logged = []
        platform.seed_connections(logged.append)
        self.assertEqual(platform.crucible("crucible")["token_url"], "https://admin.test/token")
        self.assertTrue(any("left as it is" in m for m in logged), logged)

    def test_a_seed_that_cant_be_used_stops_the_start(self):
        """The file and its keys are checked as a whole first; the API's own checks (management_sources)
        refuse the connection they're about, after those before it were made (once each, so a corrected
        seed carries on from there)."""
        for text, secrets, says in [
            (SEED.replace("    management_sources: [10.0.0.2]\n", ""), SEED_SECRETS, "needs management_sources"),
            (SEED.replace("ssh_username", "ssh_user"), SEED_SECRETS, "ssh_user"),
            (SEED.replace("blockstore", "block_store"), SEED_SECRETS, "block_store"),
            (SEED.replace("id: spare", "id: crucible"), SEED_SECRETS, "more than once"),
            (SEED.replace("default_proxmox: lab", "default_proxmox: nope"), SEED_SECRETS, "isn't one of its Proxmox"),
            (SEED, SEED_SECRETS.replace("  lab:", "  lob:"), "doesn't list"),
            (SEED, "proxmox:\n  lab: {token: x}\n", "token"),
            ("- a list", None, "isn't a mapping"),
            ("proxmox: [", None, "isn't YAML"),
        ]:
            with self.subTest(says=says):
                (self.tmp / "deployments" / "platform.json").unlink(missing_ok=True)
                self.seed(text, secrets)
                with self.assertRaises(RuntimeError) as raised:
                    platform.seed_connections(lambda *_: None)
                self.assertIn(says, str(raised.exception))
                self.assertEqual(platform.data()["proxmox"], {})

    def test_a_missing_file_stops_the_start(self):
        with patch.object(settings, "platform_seed", str(self.tmp / "nope.yaml")):
            with self.assertRaisesRegex(RuntimeError, "doesn't exist"):
                platform.seed_connections(lambda *_: None)

    def test_json_is_a_seed_too(self):
        self.seed(json.dumps({"crucible": [{"id": "c", "token_url": "https://c.test/t", "player_api_url": "https://c.test/p"}]}))
        platform.seed_connections(lambda *_: None)
        self.assertEqual([c["id"] for c in platform.view()["crucible"]], ["c"])

    def test_the_example_seed_is_one(self):
        examples = Path(__file__).resolve().parents[3] / "examples"
        with patch.object(settings, "platform_seed", str(examples / "platform-seed.yaml")), \
                patch.object(settings, "platform_seed_secrets", str(examples / "platform-seed-secrets.yaml")):
            platform.seed_connections(lambda *_: None)
        view = platform.view()
        self.assertEqual(([c["id"] for c in view["proxmox"]], [c["id"] for c in view["crucible"]], view["default_proxmox"]),
                         (["lab"], ["crucible"], "lab"))
        self.assertEqual((view["proxmox"][0]["management_firewall"], view["proxmox"][0]["secrets"]), ("enforce", ["api_token"]))

    def test_errors_never_quote_a_secret(self):
        """The message goes to the log: where and why, never the value."""
        sentinel = uuid.uuid4().hex
        for text, secrets in [
            (SEED, SEED_SECRETS.replace("ssh_password:", "ssh_pasword:").replace(SSH_PASSWORD, sentinel)),
            (SEED.replace("    ssh_username: root\n", f"    ssh_username: root\n    api_tokn: {sentinel}\n"), SEED_SECRETS),
            # PyYAML's own message quotes the line it stops at, and its problem an alias's or a tag's name
            (SEED, f"proxmox:\n  lab:\n    api_token: {sentinel}: x\n"),
            (f"proxmox:\n  - id: lab\n    password: {sentinel}: x\n", None),
            (SEED, f"proxmox:\n  lab:\n    api_token: *{sentinel}\n"),
            (SEED, f"proxmox:\n  lab:\n    api_token: !{sentinel} x\n"),
        ]:
            with self.subTest(text=text[:20], secrets=(secrets or "")[:20]):
                (self.tmp / "deployments" / "platform.json").unlink(missing_ok=True)
                self.seed(text, secrets)
                with self.assertRaises(RuntimeError) as raised:
                    platform.seed_connections(lambda *_: None)
                self.assertNotIn(sentinel, str(raised.exception))
        # Still says where
        self.assertIn("line", str(raised.exception))

    def test_the_default_survives_a_start_that_stopped_partway(self):
        # spare is first (put_proxmox makes the first connection the default), lab is the seed's, and
        # bad, which the API refuses (enforce without management_sources), stops the first start after both
        seed = """
default_proxmox: lab
proxmox:
  - {id: spare, host: pve-spare.example, management_firewall: "off", nodes: [{name: pve}]}
  - {id: lab, host: pve-lab.example, management_sources: [10.0.0.2], nodes: [{name: pve1}]}
  - {id: bad, host: pve-bad.example, nodes: [{name: pve}]}
"""
        self.seed(seed)
        with self.assertRaisesRegex(RuntimeError, "'bad'.*needs management_sources"):
            platform.seed_connections(lambda *_: None)
        self.assertEqual(sorted(platform.data()["seeded"]), ["proxmox/lab", "proxmox/spare"])
        self.seed(seed.replace("{id: bad, host: pve-bad.example,", '{id: bad, host: pve-bad.example, management_firewall: "off",'))
        platform.seed_connections(lambda *_: None)
        self.assertEqual(platform.data()["default_proxmox"], "lab")
        self.assertEqual([c["id"] for c in platform.view()["proxmox"]], ["bad", "lab", "spare"])

    def test_an_empty_secret_in_the_secrets_file_clears_the_seeds(self):
        self.seed(SEED.replace("    ssh_username: root\n", "    ssh_username: root\n    password: inline\n"),
                  SEED_SECRETS.replace('ssh_password: "' + SSH_PASSWORD + '"', 'ssh_password: "", password: ""'))
        platform.seed_connections(lambda *_: None)
        self.assertEqual(platform.view()["proxmox"][0]["secrets"], ["api_token"])

    def test_a_seed_that_has_made_everything_isnt_checked_again(self):
        """Its secrets file may be gone, or a later version refuse a key: nothing is left to make."""
        platform.seed_connections(lambda *_: None)
        self.seed(SEED.replace("ssh_username", "ssh_user"))
        with patch.object(settings, "platform_seed_secrets", str(self.tmp / "gone.yaml")):
            platform.seed_connections(lambda *_: None)
        # One more connection to make: checked again, as a whole
        self.seed(SEED.replace("ssh_username", "ssh_user") + "  - id: later\n    token_url: https://d.test/t\n    player_api_url: https://d.test/p\n")
        with self.assertRaisesRegex(RuntimeError, "ssh_user"):
            platform.seed_connections(lambda *_: None)

    def test_a_fresh_seed_that_says_nothing_usable_is_still_checked(self):
        """The shortcut for a used-up seed isn't one for a misspelled or misshapen one."""
        for text, says in [("proxomx:\n  - {id: lab}\n", "proxomx"), ("proxmox: false\n", "proxmox"),
                           ("default_proxmox: missing\n", "missing")]:
            with self.subTest(text=text):
                self.seed(text)
                with self.assertRaisesRegex(RuntimeError, says):
                    platform.seed_connections(lambda *_: None)

    def test_a_used_up_seed_naming_a_default_it_doesnt_list_is_checked(self):
        platform.seed_connections(lambda *_: None)
        self.seed(SEED.replace("default_proxmox: lab", "default_proxmox: nope"), SEED_SECRETS)
        with self.assertRaisesRegex(RuntimeError, "isn't one of its Proxmox"):
            platform.seed_connections(lambda *_: None)

    def test_a_used_up_seed_may_be_gone_but_not_broken(self):
        """Gone (a dropped ConfigMap): nothing to make. Broken: it may list connections to make."""
        platform.seed_connections(lambda *_: None)
        (self.tmp / "seed.yaml").unlink()
        with self.assertLogs("control", "WARNING") as logged:
            platform.seed_connections(lambda *_: None)
        self.assertIn("starts without it", logged.output[0])
        (self.tmp / "seed.yaml").write_text(SEED + "  - id: lab2\n    password: *oops\n")
        with self.assertRaisesRegex(RuntimeError, "isn't YAML"):
            platform.seed_connections(lambda *_: None)
        # Not a file at all (a ConfigMap mounted as a directory): refused too
        with patch.object(settings, "platform_seed", str(self.tmp)):
            with self.assertRaisesRegex(RuntimeError, "can't be read: IsADirectoryError"):
                platform.seed_connections(lambda *_: None)

    def test_a_seed_that_cant_be_decoded_is_refused_without_its_bytes(self):
        (self.tmp / "seed.yaml").write_bytes(b"proxmox:\n  - id: \xff\xfe\n")
        with self.assertRaisesRegex(RuntimeError, "can't be read: UnicodeDecodeError") as raised:
            platform.seed_connections(lambda *_: None)
        self.assertNotIn("\\xff", str(raised.exception))

    def test_a_site_connection_from_the_old_import_is_left_as_it_is(self):
        """The site import makes a Proxmox and a Crucible connection both named site: a seed describing
        either is about the one of its kind."""
        for text in ("proxmox:\n  - {id: site, host: h, management_firewall: \"off\", nodes: [{name: pve}]}\n",
                     "crucible:\n  - {id: site, token_url: https://t, player_api_url: https://p}\n"):
            with self.subTest(text=text[:10]):
                self.tmp = control_isolate(self, site=CRUCIBLE_SITE)
                platform.import_site(lambda *_: None)
                self.seed(text)
                logged = []
                platform.seed_connections(logged.append)
                self.assertTrue(any("left as it is" in m for m in logged), logged)
                self.assertEqual(platform.proxmox("site")["host"], "pve-n1.example")

    def test_an_id_taken_by_the_other_kind_is_refused(self):
        platform.put_proxmox("crucible", {"host": "h", "nodes": [{"name": "pve"}], "management_firewall": "off"}, True)
        with self.assertRaisesRegex(RuntimeError, "a proxmox connection has that ID"):
            platform.seed_connections(lambda *_: None)
        self.assertNotIn("crucible/crucible", platform.data()["seeded"])

    def test_an_unquoted_off_is_off(self):
        self.seed(SEED.replace('management_firewall: "off"', "management_firewall: off"), SEED_SECRETS)
        platform.seed_connections(lambda *_: None)
        self.assertEqual(platform.view()["proxmox"][1].get("management_firewall", "off"), "off")

    def test_not_in_simulation(self):
        with patch.object(settings, "simulate", True):
            platform.seed_connections(lambda *_: None)
        self.assertEqual(platform.data()["proxmox"], {})


class Migrate(unittest.TestCase):
    def setUp(self):
        self.tmp = control_isolate(self, site=CRUCIBLE_SITE)
        platform.import_site(lambda *_: None)

    def migrate(self):
        logged = []
        platform.migrate_records(logged.append)
        return logged

    def test_the_site_host_keeps_the_site_connection_and_gains_a_node(self):
        legacy("abc")
        legacy("abd", proxmox={"node": "pve2", "blockstore": "fast"})
        self.migrate()
        self.assertEqual(registry.get("abc")["placement"], {"connection": "site", "node": "pve"})
        self.assertEqual(registry.get("abd")["placement"], {"connection": "site", "node": "pve2"})
        self.assertEqual([n["name"] for n in platform.proxmox("site")["nodes"]], ["pve", "pve2"])
        self.assertNotIn("proxmox", registry.get("abd"))
        self.assertEqual(registry.effective_env(registry.get("abd"))["TF_VAR_proxmox_blockstore"], "fast")

    def test_another_storage_on_the_same_node_gets_a_connection_of_its_own(self):
        legacy("abc", proxmox={"blockstore": "other"})
        self.migrate()
        self.assertEqual(registry.get("abc")["placement"], {"connection": "abc-pve", "node": "pve"})
        self.assertEqual(platform.proxmox("abc-pve")["api_token"], "site@pve!t=1")  # the same cluster, so its credentials
        self.assertEqual(platform.proxmox("site")["nodes"], [{"name": "pve", "blockstore": "local-lvm"}])

    def test_the_site_host_with_credentials_of_its_own_keeps_the_sites_others(self):
        """Its own token over the site's, as its environment file had: the site's SSH user and password stay."""
        site = CRUCIBLE_SITE + f'export PROXMOX_VE_SSH_USERNAME="notroot"\nexport PROXMOX_VE_SSH_PASSWORD="{SSH_PASSWORD}"\n'
        control_isolate(self, site=site)
        platform.import_site(lambda *_: None)
        legacy("own", proxmox={"host_addr": "pve-n1.example", "node": "pve"}, credentials={"api_token": "own@pve!t=9"})
        legacy("same", proxmox={"host_addr": "pve-n1.example"}, credentials={"api_token": "site@pve!t=1"})
        self.migrate()
        self.assertEqual(registry.get("same")["placement"], {"connection": "site", "node": "pve"})  # nothing of its own
        self.assertEqual(registry.get("own")["placement"]["connection"], "own-pve")
        env = registry.effective_env(registry.get("own"))
        self.assertEqual((env["PROXMOX_VE_API_TOKEN"], env["PROXMOX_VE_SSH_USERNAME"], env["PROXMOX_VE_SSH_PASSWORD"]),
                         ("own@pve!t=9", "notroot", SSH_PASSWORD))

    def test_another_cluster_takes_only_its_own_credentials(self):
        legacy("far", proxmox={"host_addr": "pve-b.example", "node": "b1"}, credentials={"api_token": "far@pve!t=2"})
        legacy("bad", proxmox={"host_addr": "pve-c.example", "node": "c1"})
        logged = self.migrate()
        self.assertEqual(platform.proxmox("far-pve")["api_token"], "far@pve!t=2")
        self.assertNotIn("credentials", registry.secrets("far"))
        env = registry.effective_env(registry.get("bad"))
        self.assertNotIn("PROXMOX_VE_API_TOKEN", env)  # the site's stays with the site
        self.assertEqual(env["TF_VAR_proxmox_host_addr"], "pve-c.example")
        self.assertIn("without credentials", registry.get("bad")["migration_warning"])
        self.assertTrue(any("without credentials" in line for line in logged))

    def test_crucible_on_at_the_site_turns_player_on(self):
        legacy("abc")
        self.migrate()
        record = registry.get("abc")
        self.assertTrue(record["options"]["player"])
        env = registry.effective_env(record)
        self.assertEqual((env["GRAYSPACE_PLAYER"], env["TF_VAR_configure_crucible"], env["TF_VAR_crucible_client_scopes"], env["TF_VAR_crucible_user_id"]),
                         ("true", "false", '["vm-api", "player-api"]', "u-1"))
        self.assertEqual(env["TF_VAR_crucible_password"], CRUCIBLE_PASSWORD)

    def test_once(self):
        legacy("abc")
        self.migrate()
        self.assertEqual(self.migrate(), [])


class Environment(unittest.TestCase):
    def test_player_off_unsets_the_sites_crucible(self):
        control_isolate(self, site=CRUCIBLE_SITE)
        platform.import_site(lambda *_: None)
        record = registry.create(CreateDeployment(id="abc", options=DeploymentOptions(player=False)))
        env = registry.effective_env(record)
        self.assertEqual((env["TF_VAR_configure_crucible"], env["GRAYSPACE_PLAYER"]), ("false", "false"))
        self.assertNotIn("TF_VAR_crucible_password", env)
        text = registry.environment_file(record).read_text()
        self.assertLess(text.index("source"), text.index("unset"))

    def test_without_connections_the_site_file_decides(self):
        control_isolate(self, site="")
        record = registry.create(CreateDeployment(id="abc"))
        self.assertIsNone(record["placement"])
        self.assertNotIn("unset", registry.environment_file(record).read_text())

    def test_simulated_deployments_from_before_get_the_simulated_connection(self):
        control_isolate(self, site="")
        legacy("dev")
        with patch.object(settings, "simulate", True):
            platform.seed_simulated()
            platform.migrate_records(lambda *_: None)
        self.assertEqual(registry.get("dev")["placement"], {"connection": "simulated", "node": "pve"})

    def test_simulated_connections(self):
        control_isolate(self, site="")
        with patch.object(settings, "simulate", True):
            platform.seed_simulated()
            record = registry.create(CreateDeployment(id="abc", options=DeploymentOptions(player=True)))
        self.assertEqual(record["placement"], {"connection": "simulated", "node": "pve"})
        self.assertEqual(envfile.load(registry.environment_file(record))["TF_VAR_crucible_player_api_url"], "http://crucible.simulated/player/api")
        self.assertNotIn("TF_VAR_crucible_player_url", envfile.load(registry.environment_file(record)))
        platform.put_crucible("simulated", {"player_url": "https://player.example"}, create=False)
        registry.write_environment(record)
        self.assertEqual(envfile.load(registry.environment_file(record))["TF_VAR_crucible_player_url"], "https://player.example")


class Routes(Base):
    def setUp(self):
        super().setUp()
        p = patch("control.api._nothing_deployed", AsyncMock())
        self.nothing_deployed = p.start()
        self.addCleanup(p.stop)

    def test_builders_read_admins_change(self):
        bob, alice = self.login("bob"), self.login("alice")
        self.isolate_site()
        body = self.client.get("/api/v1/platform", headers=bob).json()
        self.assertEqual([c["id"] for c in body["proxmox"]], ["site"])
        self.assertNotIn("site@pve!t=1", json.dumps(body))
        self.assertEqual(self.client.get("/api/v1/platform", headers=self.login("uma")).status_code, 403)
        new = {"id": "lab", "host": "pve-lab.example", "api_token": "lab@pve!t=3", "nodes": [{"name": "lab1", "vm_bridge": "vmbr9"}],
               "management_sources": ["10.0.0.2"]}
        self.assertEqual(self.client.post("/api/v1/platform/proxmox", json=new, headers=bob).status_code, 403)
        r = self.client.post("/api/v1/platform/proxmox", json=new, headers=alice)
        self.assertEqual(r.status_code, 201, r.text)
        lab = next(c for c in r.json()["proxmox"] if c["id"] == "lab")
        self.assertEqual((lab["secrets"], lab["default_node"], lab["port"]), (["api_token"], "lab1", 8006))
        self.assertEqual(lab["management_firewall"], "enforce", "a new connection isolates management unless it says otherwise")
        self.assertEqual(self.client.post("/api/v1/platform/proxmox", json=new, headers=alice).status_code, 409)
        self.assertEqual(self.client.post("/api/v1/platform/proxmox", json={**new, "id": "x", "nodes": []}, headers=alice).status_code, 422)

    def test_an_adopted_tree_shows_where_its_own_file_says(self):
        tree = registry.root().parent / "checkout"
        (tree / "terraform").mkdir(parents=True)
        (tree / ".environment").write_text(SITE.replace('"site"', '"abc"'))
        registry.adopt(tree)
        r = self.client.get("/api/v1/deployments/abc", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["placement"], r.json()["proxmox"]["host_addr"]), ({"connection": "site", "node": None}, "pve-n1.example"))

    def test_a_used_connection_stays(self):
        alice = self.login("alice")
        self.isolate_site()
        r = self.client.post("/api/v1/deployments", json={"id": "d1", "placement": {"connection": "site"}}, headers=self.login("bob"))
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()["placement"], r.json()["proxmox"]["host_addr"]), ({"connection": "site", "node": "pve"}, "pve-n1.example"))
        self.assertEqual(self.client.delete("/api/v1/platform/proxmox/site", headers=alice).status_code, 409)
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"nodes": [{"name": "other"}]}, headers=alice)
        self.assertEqual(r.status_code, 409)
        self.assertIn("d1", r.json()["detail"])
        self.assertEqual(self.client.post("/api/v1/deployments", json={"id": "d2", "proxmox": {"node": "x"}}, headers=AUTH).status_code, 422)
        self.assertEqual(self.client.patch("/api/v1/deployments/d1", json={"proxmox": {"node": "x"}}, headers=AUTH).status_code, 422)

    def test_new_credentials_reach_the_deployments(self):
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"api_token": "site@pve!t=new"}, headers=self.login("alice"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(registry.effective_env(registry.get("d1"))["PROXMOX_VE_API_TOKEN"], "site@pve!t=new")
        self.nothing_deployed.assert_not_awaited()  # credentials change any time
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"host": "pve-n2.example"}, headers=self.login("alice"))
        self.assertEqual(r.status_code, 200, r.text)
        self.nothing_deployed.assert_awaited()  # a move needs nothing deployed
        self.assertEqual(registry.effective_env(registry.get("d1"))["TF_VAR_proxmox_host_addr"], "pve-n2.example")
        # A secret sent empty is cleared
        self.client.patch("/api/v1/platform/proxmox/site", json={"api_token": ""}, headers=self.login("alice"))
        self.assertNotIn("PROXMOX_VE_API_TOKEN", registry.effective_env(registry.get("d1")))

    def test_a_clusters_parallelism_reaches_its_deployments(self):
        alice = self.login("alice")
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        env = registry.effective_env(registry.get("d1"))
        self.assertNotIn("GRAYSPACE_APPLY_PARALLELISM", env)  # unset: the server's default
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"apply_parallelism": 5, "plan_parallelism": 40}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.nothing_deployed.assert_not_awaited()  # changes any time
        env = registry.effective_env(registry.get("d1"))
        self.assertEqual((env["GRAYSPACE_APPLY_PARALLELISM"], env["GRAYSPACE_PLAN_PARALLELISM"]), ("5", "40"))
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual((site["apply_parallelism"], site["plan_parallelism"]), (5, 40))
        # 0 clears one back to the server's default, and the file unsets any the site's file sets
        self.client.patch("/api/v1/platform/proxmox/site", json={"apply_parallelism": 0}, headers=alice)
        env = registry.effective_env(registry.get("d1"))
        self.assertNotIn("GRAYSPACE_APPLY_PARALLELISM", env)
        self.assertEqual(env["GRAYSPACE_PLAN_PARALLELISM"], "40")
        self.assertIn("GRAYSPACE_APPLY_PARALLELISM", registry.environment_file(registry.get("d1")).read_text())  # unset after the site's
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertIsNone(site["apply_parallelism"])
        for bad in (-1, 101, "many"):
            r = self.client.patch("/api/v1/platform/proxmox/site", json={"apply_parallelism": bad}, headers=alice)
            self.assertEqual(r.status_code, 422, bad)

    def test_a_clusters_proxy_reaches_its_deployments(self):
        alice = self.login("alice")
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual(site["proxy_mode"], "site")  # the default: the site file's, which isn't unset
        self.assertNotIn("TF_VAR_proxy", registry.environment_file(registry.get("d1")).read_text())
        # none: exported empty, over the site's (inventory/proxy.ini takes empty as no proxy)
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"proxy_mode": "none"}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.nothing_deployed.assert_not_awaited()  # changes any time
        env = registry.effective_env(registry.get("d1"))
        self.assertEqual((env["TF_VAR_proxy"], env["TF_VAR_no_proxy"]), ("", ""))
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"proxy_mode": "custom"}, headers=alice)
        self.assertEqual(r.status_code, 422, "custom needs a proxy")
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"proxy_mode": "custom", "proxy": "ftp://x"}, headers=alice)
        self.assertEqual(r.status_code, 422, "an http(s) URL")
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"proxy_mode": "custom", "proxy": "http://px.test:3128",
                                                                     "no_proxy": "10.0.0.0/8"}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        env = registry.effective_env(registry.get("d1"))
        self.assertEqual((env["TF_VAR_proxy"], env["TF_VAR_no_proxy"]), ("http://px.test:3128", "10.0.0.0/8"))
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual((site["proxy_mode"], site["proxy"], site["no_proxy"]), ("custom", "http://px.test:3128", "10.0.0.0/8"))
        # back to the site's: nothing exported, the URL kept for next time
        self.client.patch("/api/v1/platform/proxmox/site", json={"proxy_mode": "site"}, headers=alice)
        self.assertNotIn("TF_VAR_proxy", registry.environment_file(registry.get("d1")).read_text())
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual((site["proxy_mode"], site["proxy"]), ("site", "http://px.test:3128"))

    def test_a_clusters_management_proxy_reaches_its_deployments(self):
        """management_proxy: the worker's connections to guests (GRAYSPACE_MGMT_PROXY) and Ansible's
        (ANSIBLE_SSH_ARGS, through OpenBSD netcat), in its deployments' environment files and workers."""
        from control import worker_env

        alice = self.login("alice")
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertIsNone(site["management_proxy"])
        env = registry.effective_env(registry.get("d1"))
        self.assertNotIn("GRAYSPACE_MGMT_PROXY", env)
        self.assertNotIn("ANSIBLE_SSH_ARGS", env)
        for bad in ("http://127.0.0.1:1080", "socks5://127.0.0.1", "socks5://u:p@127.0.0.1:1080", "127.0.0.1:1080"):
            r = self.client.patch("/api/v1/platform/proxmox/site", json={"management_proxy": bad}, headers=alice)
            self.assertEqual(r.status_code, 422, bad)
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"management_proxy": " socks5://127.0.0.1:1080/ "}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.nothing_deployed.assert_not_awaited()  # changes any time, as the guests' proxy does
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual(site["management_proxy"], "socks5://127.0.0.1:1080")
        record = registry.get("d1")
        env = registry.effective_env(record)
        self.assertEqual(env["GRAYSPACE_MGMT_PROXY"], "socks5://127.0.0.1:1080")
        self.assertEqual(env["ANSIBLE_SSH_ARGS"],
                         '-o ControlMaster=auto -o ControlPersist=30m -o ProxyCommand="nc -X 5 -x 127.0.0.1:1080 %h %p"')
        with patch.dict(os.environ, {"GRAYSPACE_MGMT_PROXY": "socks5://leak:1"}):
            self.assertEqual(worker_env.build(record, env)["GRAYSPACE_MGMT_PROXY"], "socks5://127.0.0.1:1080")
        # Empty clears it; the control plane's own never reaches a worker
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"management_proxy": ""}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]["management_proxy"])
        record = registry.get("d1")
        env = registry.effective_env(record)
        self.assertNotIn("GRAYSPACE_MGMT_PROXY", env)
        with patch.dict(os.environ, {"GRAYSPACE_MGMT_PROXY": "socks5://leak:1"}):
            self.assertNotIn("GRAYSPACE_MGMT_PROXY", worker_env.build(record, env))

    def test_ansible_ssh_args_keep_ansible_cfgs(self):
        """ANSIBLE_SSH_ARGS replaces ansible.cfg's ssh_args: the proxy's must start with them."""
        import configparser

        cfg = configparser.ConfigParser()
        cfg.read(Path(__file__).resolve().parents[3] / "ansible" / "ansible.cfg")
        self.assertEqual(platform.ANSIBLE_SSH_ARGS, cfg["ssh_connection"]["ssh_args"].strip())
        self.assertTrue(platform.ansible_ssh_args("socks5://127.0.0.1:1080").startswith(platform.ANSIBLE_SSH_ARGS + " "))

    def test_a_clusters_management_firewall_reaches_its_deployments(self):
        alice = self.login("alice")
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual((site["management_firewall"], site["management_sources"]), ("off", []))
        self.assertNotIn("TF_VAR_mgmt_firewall", registry.effective_env(registry.get("d1")))
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"management_firewall": "enforce"}, headers=alice)
        self.assertEqual(r.status_code, 422, "enforce needs the controller's sources")
        for bad in ({"management_sources": ["not-an-address"]}, {"management_allow": ["proxy.example:3128"]},
                    {"management_allow": ["10.0.0.1:53/icmp"]}, {"management_firewall": "on"}):
            r = self.client.patch("/api/v1/platform/proxmox/site", json={"management_firewall": "audit", "management_sources": ["10.0.0.2"], **bad},
                                  headers=alice)
            self.assertEqual(r.status_code, 422, bad)
        r = self.client.patch("/api/v1/platform/proxmox/site", json={
            "management_firewall": "enforce", "management_sources": ["10.0.0.2", " 10.9.0.0/24 "],
            "management_allow": ["192.0.2.10:3128", "10.0.0.1:53/udp", "10.0.0.1:53", "198.51.100.0/24"],
            "ghosts_api": ["192.0.2.20:5000"]}, headers=alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.nothing_deployed.assert_not_awaited()  # changes any time; the next core deploy applies it
        env = registry.effective_env(registry.get("d1"))
        self.assertEqual(env["TF_VAR_mgmt_firewall"], "enforce")
        self.assertEqual(json.loads(env["TF_VAR_mgmt_sources"]), ["10.0.0.2", "10.9.0.0/24"])
        self.assertEqual(json.loads(env["TF_VAR_mgmt_allow"]), [
            {"dest": "192.0.2.10", "proto": "tcp", "dport": "3128", "comment": "192.0.2.10:3128"},
            {"dest": "10.0.0.1", "proto": "udp", "dport": "53", "comment": "10.0.0.1:53/udp"},
            {"dest": "10.0.0.1", "proto": "tcp", "dport": "53", "comment": "10.0.0.1:53"},
            {"dest": "198.51.100.0/24", "proto": "tcp", "comment": "198.51.100.0/24"},
        ])
        self.assertEqual(json.loads(env["GRAYSPACE_GHOSTS_API"]), [{"dest": "192.0.2.20", "proto": "tcp", "dport": "5000", "comment": "192.0.2.20:5000"}])
        r = self.client.patch("/api/v1/platform/proxmox/site", json={"ghosts_api": ["192.0.2.20:5000/udp"]}, headers=alice)
        self.assertEqual(r.status_code, 422, "the GHOSTS API is TCP")
        # off again: nothing exported, and the site file's settings are unset too
        self.client.patch("/api/v1/platform/proxmox/site", json={"management_firewall": "off"}, headers=alice)
        env = registry.effective_env(registry.get("d1"))
        self.assertNotIn("TF_VAR_mgmt_firewall", env)
        self.assertIn("TF_VAR_mgmt_firewall", registry.environment_file(registry.get("d1")).read_text())
        site = self.client.get("/api/v1/platform", headers=alice).json()["proxmox"][0]
        self.assertEqual((site["management_firewall"], site["management_sources"]), ("off", ["10.0.0.2", "10.9.0.0/24"]))

    def test_builders_see_and_use_only_connections_that_isolate_management(self):
        alice, bob = self.login("alice"), self.login("bob")
        new = {"host": "pve-lab.example", "api_token": "lab@pve!t=3", "nodes": [{"name": "lab1"}]}
        self.assertEqual(self.client.post("/api/v1/platform/proxmox", json={**new, "id": "lab", "management_sources": ["10.0.0.2"]},
                                          headers=alice).status_code, 201)
        self.assertEqual(self.client.post("/api/v1/platform/proxmox", json={**new, "id": "audit", "management_firewall": "audit",
                                                                            "management_sources": ["10.0.0.2"]}, headers=alice).status_code, 201)
        # The default (site) is off: admins see it as the default, builders the first that isolates
        admin_view = self.client.get("/api/v1/platform", headers=alice).json()
        self.assertEqual(([c["id"] for c in admin_view["proxmox"]], admin_view["default_proxmox"]), (["audit", "lab", "site"], "site"))
        builder_view = self.client.get("/api/v1/platform", headers=bob).json()
        self.assertEqual(([c["id"] for c in builder_view["proxmox"]], builder_view["default_proxmox"]), (["lab"], "lab"))
        self.assertIsNone(builder_view["imported_from"])
        # Without a placement, a builder's deployment goes to lab; naming another is as if it didn't exist
        r = self.client.post("/api/v1/deployments", json={"id": "b1"}, headers=bob)
        self.assertEqual((r.status_code, r.json().get("placement", {}).get("connection")), (201, "lab"), r.text)
        for hidden in ("site", "audit"):
            r = self.client.post("/api/v1/deployments", json={"id": f"b{hidden[0]}", "placement": {"connection": hidden}}, headers=bob)
            self.assertEqual(r.status_code, 422, hidden)
            self.assertIn(f"No Proxmox connection '{hidden}'", r.text)
            r = self.client.patch("/api/v1/deployments/b1", json={"placement": {"connection": hidden}}, headers=bob)
            self.assertEqual(r.status_code, 422, hidden)
        # An admin may still use them
        r = self.client.post("/api/v1/deployments", json={"id": "a1", "placement": {"connection": "site"}}, headers=alice)
        self.assertEqual(r.status_code, 201, r.text)

    def test_with_no_connection_that_isolates_builders_cant_create(self):
        r = self.client.post("/api/v1/deployments", json={"id": "b1"}, headers=self.login("bob"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("isolates the management network", r.text)
        self.assertEqual(self.client.get("/api/v1/platform", headers=self.login("bob")).json()["proxmox"], [])
        self.assertEqual(self.client.post("/api/v1/deployments", json={"id": "a1"}, headers=self.login("alice")).status_code, 201)

    def test_in_simulation_builders_use_every_connection(self):
        with patch.object(settings, "simulate", True):
            r = self.client.post("/api/v1/deployments", json={"id": "b1"}, headers=self.login("bob"))
        self.assertEqual(r.status_code, 201, r.text)

    def test_a_new_connection_enforces_unless_it_says_otherwise(self):
        alice = self.login("alice")
        new = {"host": "pve-lab.example", "api_token": "lab@pve!t=3", "nodes": [{"name": "lab1"}]}
        r = self.client.post("/api/v1/platform/proxmox", json={**new, "id": "lab"}, headers=alice)
        self.assertEqual(r.status_code, 422, "enforce by default, which needs the sources")
        self.assertIn("management_sources", r.text)
        r = self.client.post("/api/v1/platform/proxmox", json={**new, "id": "lab", "management_sources": ["10.0.0.2"]}, headers=alice)
        self.assertEqual(r.status_code, 201, r.text)
        r = self.client.post("/api/v1/platform/proxmox", json={**new, "id": "open", "management_firewall": "off"}, headers=alice)
        self.assertEqual(r.status_code, 201, r.text)
        view = {c["id"]: c["management_firewall"] for c in self.client.get("/api/v1/platform", headers=alice).json()["proxmox"]}
        self.assertEqual(view, {"site": "off", "lab": "enforce", "open": "off"})
        # A change that doesn't name it keeps it: the default is for new connections only
        self.assertEqual(self.client.patch("/api/v1/platform/proxmox/open", json={"name": "Open"}, headers=alice).status_code, 200)
        self.assertEqual(platform.proxmox("open").get("management_firewall", "off"), "off")
        self.assertEqual(self.client.patch("/api/v1/platform/proxmox/site", json={"name": "Site"}, headers=alice).status_code, 200)
        self.assertEqual(platform.proxmox("site").get("management_firewall", "off"), "off")

    def test_crucible_connections_and_player(self):
        alice = self.login("alice")
        cru = {"id": "cru", "token_url": "https://c.test/token", "player_api_url": "https://c.test/player/api", "username": "svc",
               "password": CRUCIBLE_PASSWORD, "client_id": "tf"}
        self.assertEqual(self.client.post("/api/v1/platform/crucible", json=cru, headers=alice).status_code, 201)
        self.isolate_site()
        r = self.client.post("/api/v1/deployments", json={"id": "d1", "options": {"player": True}}, headers=self.login("bob"))
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(registry.effective_env(registry.get("d1"))["TF_VAR_crucible_password"], CRUCIBLE_PASSWORD)
        self.assertEqual(self.client.get("/api/v1/platform", headers=alice).json()["crucible"][0]["deployments"], ["d1"])
        self.assertEqual(self.client.delete("/api/v1/platform/crucible/cru", headers=alice).status_code, 409)
        with patch("services.crucible_api.check", AsyncMock(return_value=[("ok", "token"), ("ok", "player")])):
            r = self.client.post("/api/v1/platform/crucible/cru/test", headers=alice)
        self.assertEqual((r.json()["ok"], [c["status"] for c in r.json()["checks"]]), (True, ["ok", "ok", "warning"]))  # no service user

    def test_proxmox_test_reports_each_check(self):
        with patch("control.probes.check_proxmox", AsyncMock(return_value=[("api", "ok", "fine"), ("node pve", "error", "No node pve")])):
            r = self.client.post("/api/v1/platform/proxmox/site/test", headers=self.login("alice"))
        self.assertEqual((r.json()["ok"], [c["name"] for c in r.json()["checks"]]), (False, ["api", "node pve"]))
        self.assertEqual(self.client.post("/api/v1/platform/proxmox/nope/test", headers=self.login("alice")).status_code, 404)


class Probes(unittest.TestCase):
    def run_probe(self, conn, routes):
        import asyncio

        import httpx

        from control import probes

        seen = []

        def handler(request):
            seen.append((request.url.path, request.headers.get("authorization")))
            body = routes.get(request.url.path)
            return httpx.Response(404) if body is None else httpx.Response(200, json={"data": body})

        real = httpx.AsyncClient
        with patch.object(probes.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler))), \
             patch.object(probes, "_ssh_answers", AsyncMock(return_value=True)):
            return asyncio.run(probes.check_proxmox(conn)), seen

    def test_each_node_its_storage_and_bridges(self):
        conn = {"host": "pve.test", "auth": "token", "api_token": "a@pve!t=1",
                "nodes": [{"name": "pve", "blockstore": "local-lvm", "vm_bridge": "vmbr1"}, {"name": "gone"}, {"name": "off"}]}
        routes = {"/api2/json/version": {"version": "8.2"}, "/api2/json/nodes": [{"node": "pve", "status": "online"}, {"node": "off", "status": "offline"}],
                  "/api2/json/nodes/pve/storage": [{"storage": "local-lvm"}], "/api2/json/nodes/pve/network": [{"iface": "vmbr0", "type": "bridge"}],
                  "/api2/json/nodes/off/storage": [], "/api2/json/nodes/off/network": []}
        checks, seen = self.run_probe(conn, routes)
        self.assertEqual([(n, s) for n, s, _ in checks], [("api", "ok"), ("node pve", "error"), ("node gone", "error"), ("node off", "warning"),
                                                          ("ssh", "ok")])
        self.assertIn("bridge vmbr1", checks[1][2])
        self.assertEqual(seen[0][1], "PVEAPIToken=a@pve!t=1")

    def test_a_bridge_can_be_an_sdn_vnet_applied_on_the_node(self):
        conn = {"host": "pve.test", "auth": "token", "api_token": "a@pve!t=1",
                "nodes": [{"name": "pve", "mgmt_bridge": "pvebpt", "vm_bridge": "vmbr0"}, {"name": "pve2", "mgmt_bridge": "pvebpt"}]}
        routes = {"/api2/json/version": {"version": "8.2"},
                  "/api2/json/nodes": [{"node": "pve", "status": "online"}, {"node": "pve2", "status": "online"}],
                  "/api2/json/nodes/pve/storage": [], "/api2/json/nodes/pve/network": [{"iface": "vmbr0", "type": "bridge"}],
                  "/api2/json/nodes/pve2/storage": [], "/api2/json/nodes/pve2/network": [],
                  "/api2/json/cluster/sdn/vnets": [{"vnet": "pvebpt", "zone": "mgmt"}],
                  "/api2/json/nodes/pve/sdn/zones": [{"zone": "mgmt", "status": "available"}],
                  "/api2/json/nodes/pve2/sdn/zones": [{"zone": "mgmt", "status": "pending"}]}
        checks, _ = self.run_probe(conn, routes)
        self.assertEqual([(n, s) for n, s, _ in checks], [("api", "ok"), ("node pve", "ok"), ("node pve2", "error"), ("ssh", "ok")])
        self.assertIn("SDN vnet pvebpt applied", checks[2][2])

    def test_management_firewall_needs_the_datacenter_firewall_and_permissions(self):
        conn = {"host": "pve.test", "auth": "token", "api_token": "a@pve!t=1", "nodes": [], "management_firewall": "enforce"}
        base = {"/api2/json/version": {"version": "9.1"}, "/api2/json/nodes": []}
        allowed = {"/": {"Sys.Modify": 1, "Sys.Audit": 1}, "/vms": {"VM.Config.Network": 1}}
        checks, _ = self.run_probe(conn, {**base, "/api2/json/cluster/firewall/options": {"enable": 1},
                                          "/api2/json/access/permissions": allowed})
        self.assertEqual([(n, s) for n, s, _ in checks], [("api", "ok"), ("datacenter firewall", "ok"), ("firewall permissions", "ok"),
                                                          ("ssh", "ok")])
        # Off at the datacenter: nothing would apply, an error under enforce and a warning under audit
        routes = {**base, "/api2/json/cluster/firewall/options": {"digest": "x"}, "/api2/json/access/permissions": {"/": {"Sys.Audit": 1}}}
        checks, _ = self.run_probe(conn, routes)
        found = {n: (st, m) for n, st, m in checks}
        self.assertEqual(found["datacenter firewall"][0], "error")
        self.assertEqual(found["firewall permissions"], ("error", "The credentials lack Sys.Modify on /, VM.Config.Network on /vms, "
                                                                   "which the management firewall needs"))
        checks, _ = self.run_probe({**conn, "management_firewall": "audit"}, routes)
        self.assertEqual({n: st for n, st, _ in checks}["datacenter firewall"], "warning")
        # Off: not checked
        checks, seen = self.run_probe({**conn, "management_firewall": "off"}, routes)
        self.assertNotIn("datacenter firewall", {n for n, _, _ in checks})
        self.assertNotIn("/api2/json/cluster/firewall/options", [p for p, _ in seen])

    def test_the_management_proxy_answers_socks5(self):
        from services import mgmt_net

        conn = {"host": "pve.test", "auth": "token", "api_token": "a@pve!t=1", "nodes": [], "management_proxy": "socks5://127.0.0.1:1080"}
        routes = {"/api2/json/version": {"version": "9.1"}, "/api2/json/nodes": []}
        with patch.object(mgmt_net, "check_proxy", AsyncMock(return_value=(True, "The management proxy 127.0.0.1:1080 answers SOCKS5"))) as check:
            checks, _ = self.run_probe(conn, routes)
        check.assert_awaited_once_with("socks5://127.0.0.1:1080")
        self.assertEqual(checks[-1], ("management proxy", "ok", "The management proxy 127.0.0.1:1080 answers SOCKS5"))
        with patch.object(mgmt_net, "check_proxy", AsyncMock(return_value=(False, "The management proxy 127.0.0.1:1080: Connection refused"))):
            checks, _ = self.run_probe(conn, routes)
        self.assertEqual(checks[-1][:2], ("management proxy", "error"))
        self.assertIn("couldn't reach the guests", checks[-1][2])
        checks, _ = self.run_probe({k: v for k, v in conn.items() if k != "management_proxy"}, routes)
        self.assertNotIn("management proxy", [n for n, _, _ in checks])

    def test_no_credentials(self):
        checks, seen = self.run_probe({"host": "pve.test", "auth": "token", "nodes": []}, {})
        self.assertEqual((checks[0][1], seen), ("error", []))


class PlayerOption(Base):
    def setUp(self):
        super().setUp()
        self.client.post("/api/v1/platform/crucible", json={"id": "cru", "token_url": "https://c/t", "player_api_url": "https://c/p"},
                         headers=self.login("alice"))
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        p = patch("control.api._nothing_deployed", AsyncMock(side_effect=AssertionError("not for the Player option")))
        p.start()
        self.addCleanup(p.stop)

    def test_on_any_time_off_only_without_a_view(self):
        r = self.client.patch("/api/v1/deployments/d1", json={"options": {"player": True}}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(registry.effective_env(registry.get("d1"))["GRAYSPACE_PLAYER"], "true")
        with patch("control.api.worker_get", AsyncMock(return_value={"view": "d1-grayspace", "view_id": "v-1"})):
            r = self.client.patch("/api/v1/deployments/d1", json={"options": {"player": False}}, headers=AUTH)
        self.assertEqual(r.status_code, 409)
        self.assertIn("deploy its draft without a Player view", r.json()["detail"])
        with patch("control.api.worker_get", AsyncMock(return_value={"view_id": None})):
            self.assertEqual(self.client.patch("/api/v1/deployments/d1", json={"options": {"player": False}}, headers=AUTH).status_code, 200)
        self.assertEqual(registry.effective_env(registry.get("d1"))["GRAYSPACE_PLAYER"], "false")


class AutoRetryOption(Base):
    """A deployment's automatic retry changes while it is deployed, and under a running job: the worker reads
    it from the environment file at each failure, so nothing restarts."""

    def setUp(self):
        super().setUp()
        self.client.post("/api/v1/deployments", json={"id": "d1"}, headers=AUTH)
        p = patch("control.api._nothing_deployed", AsyncMock(side_effect=AssertionError("not for automatic retry")))
        p.start()
        self.addCleanup(p.stop)

    def test_any_time_without_a_restart(self):
        env = lambda: registry.effective_env(registry.get("d1"))  # noqa: E731
        self.assertEqual(env()["GRAYSPACE_AUTO_RETRY"], "false")
        with patch.object(supervisor.worker("d1"), "restart", AsyncMock(side_effect=AssertionError("no restart"))):
            r = self.client.patch("/api/v1/deployments/d1", json={"options": {"auto_retry": True, "auto_retry_attempts": 3}}, headers=AUTH)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["options"]["auto_retry"], r.json()["options"]["auto_retry_attempts"]), (True, 3))
            self.assertEqual((env()["GRAYSPACE_AUTO_RETRY"], env()["GRAYSPACE_AUTO_RETRY_ATTEMPTS"]), ("true", "3"))
            self.assertEqual(self.client.patch("/api/v1/deployments/d1", json={"options": {"auto_retry": False}}, headers=AUTH).status_code, 200)
        self.assertEqual(env()["GRAYSPACE_AUTO_RETRY"], "false")

    def test_at_most_five(self):
        for attempts in (0, 6):
            r = self.client.patch("/api/v1/deployments/d1", json={"options": {"auto_retry_attempts": attempts}}, headers=AUTH)
            self.assertEqual(r.status_code, 422, attempts)
