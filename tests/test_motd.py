"""The guests' login message: the script every image build and every configure runs
(ansible/roles/grayspace-host/files/motd.sh, here against a tree in a temporary directory), and
/etc/motd as Ansible writes it for an enclave's guests (the role's motd.yml) and the core's
(main.yml), rendered by Ansible itself from the golden vars and tfvars."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ROLE = ROOT / "ansible" / "roles" / "grayspace-host"
SCRIPT = ROLE / "files" / "motd.sh"
TEMPLATE = ROLE / "templates" / "motd.j2"
GOLDEN = ROOT / "tests" / "golden" / "slices"
TFVARS = json.loads((ROOT / "tests" / "golden" / "tfvars-full.json").read_text())

UBUNTU_SCRIPTS = ("00-header", "10-help-text", "50-motd-news", "91-contract-ua-esm-status", "91-release-upgrade")
UBUNTU_UNITS = ("motd-news.timer", "motd-news.service", "apt-news.service", "esm-cache.service", "ua-timer.timer", "ua-timer.service")


def banner() -> str:
    """The message's first line, as the template has it."""
    return next(line for line in TEMPLATE.read_text().split("#}", 1)[1].splitlines() if line.strip())


class Script(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "etc").mkdir()

    def run_script(self, *args):
        r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env={**os.environ, "GRAYSPACE_ROOT": str(self.root)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def ubuntu(self):
        """What matters of an Ubuntu 24.04 guest: Proxmox's template and Ubuntu's cloud image have these."""
        for d in ("etc/update-motd.d", "etc/dpkg/dpkg.cfg.d", "etc/systemd/system/timers.target.wants", "usr/lib/systemd/system",
                  "var/lib/ubuntu-release-upgrader", "var/cache"):
            (self.root / d).mkdir(parents=True)
        for name in UBUNTU_SCRIPTS:
            (self.root / "etc/update-motd.d" / name).write_text("#!/bin/sh\n")
        for unit in UBUNTU_UNITS:
            (self.root / "usr/lib/systemd/system" / unit).write_text("[Unit]\n")
        for timer in ("motd-news.timer", "ua-timer.timer"):
            (self.root / "etc/systemd/system/timers.target.wants" / timer).symlink_to(f"/usr/lib/systemd/system/{timer}")
        (self.root / "etc/legal").write_text("The programs included with the Ubuntu system are free software\n")
        (self.root / "var/lib/ubuntu-release-upgrader/release-upgrade-available").write_text(
            "Failed to connect to https://changelogs.ubuntu.com/meta-release-lts. Check your Internet connection or proxy settings\n")
        (self.root / "var/cache/motd-news").write_text("news\n")

    def test_an_image_build_records_the_image_and_writes_the_message(self):
        out = self.run_script("grayspace-alpine", "3.24-2")
        self.assertEqual((self.root / "etc/grayspace/image").read_text(), "name=grayspace-alpine\nversion=3.24-2\n")
        self.assertEqual((self.root / "etc/motd").read_text(), f"{banner()}\n  Image:       grayspace-alpine 3.24-2\n\n")
        self.assertEqual(out, ["changed: wrote /etc/grayspace/image and /etc/motd"])  # nothing else on Alpine or Rocky

    def test_ubuntus_dynamic_parts_go(self):
        self.ubuntu()
        out = self.run_script("grayspace-ubuntu-vm", "24.04-2")
        self.assertEqual(sorted(os.listdir(self.root / "etc/update-motd.d")), [])
        for gone in ("etc/legal", "var/cache/motd-news", "var/lib/ubuntu-release-upgrader/release-upgrade-available"):
            self.assertFalse((self.root / gone).exists(), gone)
        # Packages installed or upgraded later don't bring them back
        exclusions = (self.root / "etc/dpkg/dpkg.cfg.d/90-grayspace-motd").read_text()
        self.assertIn("path-exclude=/etc/update-motd.d/*\n", exclusions)
        self.assertIn("path-exclude=/etc/legal\n", exclusions)
        for unit in UBUNTU_UNITS:
            self.assertEqual(os.readlink(self.root / "etc/systemd/system" / unit), "/dev/null", unit)
            self.assertIn(f"changed: masked {unit}", out)
        self.assertEqual(os.listdir(self.root / "etc/systemd/system/timers.target.wants"), [])
        self.assertIn("changed: removed /etc/update-motd.d/91-release-upgrade", out)

    def test_configure_removes_them_without_writing_the_message(self):
        """A guest made from an image built before: the role writes /etc/motd, and an image that
        recorded nothing isn't given a name."""
        self.ubuntu()
        out = self.run_script()
        self.assertEqual(sorted(os.listdir(self.root / "etc/update-motd.d")), [])
        self.assertFalse((self.root / "etc/motd").exists())
        self.assertFalse((self.root / "etc/grayspace").exists())
        self.assertTrue(all(line.startswith("changed: ") for line in out) and out, out)
        # The role's changed_when: a second run changes nothing and says nothing
        self.assertEqual(self.run_script(), [])

    def test_a_script_a_package_made_later_goes_at_the_next_configure(self):
        """landscape-common's postinst links its script in, which dpkg's exclusion can't stop."""
        self.ubuntu()
        self.run_script()
        (self.root / "etc/update-motd.d/50-landscape-sysinfo").symlink_to("/usr/share/landscape/landscape-sysinfo.wrapper")
        self.assertEqual(self.run_script(), ["changed: removed /etc/update-motd.d/50-landscape-sysinfo"])

    def test_debians_uname_goes(self):
        for d in ("etc/update-motd.d", "etc/dpkg/dpkg.cfg.d"):
            (self.root / d).mkdir(parents=True)
        (self.root / "etc/update-motd.d/10-uname").write_text("#!/bin/sh\nuname -snrvm\n")
        self.run_script("grayspace-debian-lxc", "13-2")
        self.assertEqual(os.listdir(self.root / "etc/update-motd.d"), [])
        self.assertFalse(os.path.lexists(self.root / "etc/systemd"))  # no unit of Ubuntu's is masked where there is none

    def test_kalis_messages_are_turned_off(self):
        (self.root / "usr/bin").mkdir(parents=True)
        (self.root / "usr/bin/kali-motd").write_text("#!/bin/sh\n")
        (self.root / "usr/bin/kali-motd").chmod(0o755)
        self.assertEqual(self.run_script(), ["changed: wrote /etc/kali-motd/disable-all"])
        self.assertTrue((self.root / "etc/kali-motd/disable-all").exists())
        self.assertEqual(self.run_script(), [])

    def test_other_arguments_are_refused(self):
        r = subprocess.run(["sh", str(SCRIPT), "grayspace-alpine"], capture_output=True, text=True, env={**os.environ, "GRAYSPACE_ROOT": str(self.root)})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(os.listdir(self.root / "etc"), [])


def template_task(tasks: list, work: Path) -> dict:
    """The task that writes /etc/motd, writing into work instead and reading the template by path."""
    found = [t for t in tasks if (t.get("ansible.builtin.template") or {}).get("dest") == "/etc/motd"]
    assert len(found) == 1, found
    task = dict(found[0])
    task["ansible.builtin.template"] = {**task["ansible.builtin.template"], "src": str(TEMPLATE), "dest": f"{work}/{{{{ inventory_hostname }}}}.motd"}
    return task


def play(work: Path, tasks: list, inventory: str, extra_vars: dict, environment_id: str = None) -> subprocess.CompletedProcess:
    """Runs the tasks on every host of the inventory, with TF_VAR_environment_id as given (unset for None)."""
    (work / "inv.ini").write_text(inventory)
    (work / "vars.json").write_text(json.dumps(extra_vars))
    (work / "play.yml").write_text(yaml.safe_dump([{"hosts": "all", "gather_facts": False, "tasks": tasks}], sort_keys=False))
    env = {k: v for k, v in os.environ.items() if k != "TF_VAR_environment_id"}
    env["ANSIBLE_LOG_PATH"] = str(work / "a.log")
    if environment_id is not None:
        env["TF_VAR_environment_id"] = environment_id
    return subprocess.run(["ansible-playbook", "-i", str(work / "inv.ini"), "-e", f"@{work / 'vars.json'}", str(work / "play.yml")],
                          capture_output=True, text=True, cwd=work, env=env)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible is not installed")
class EnclaveMessage(unittest.TestCase):
    """The role's own task, on every guest of an example."""

    def render(self, example: str, image: str = "") -> dict:
        v = json.loads((GOLDEN / f"{example}.vars.json").read_text())
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work)
        guests = list(v["slice_edges"]) + [h for h, host in v["slice_hosts"].items() if host["os_family"] != "windows"]
        tasks = [
            {"ansible.builtin.include_tasks": str(ROLE / "tasks" / "facts.yml")},
            {"ansible.builtin.set_fact": {"gs_motd_image": {"stdout": image}}},
            template_task(yaml.safe_load((ROLE / "tasks" / "motd.yml").read_text()), work),
        ]
        r = play(work, tasks, "[all]\n" + "\n".join(f"{g} ansible_connection=local" for g in guests) + "\n", v)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])
        return {g: (work / f"{g}.motd").read_text() for g in guests}

    def test_a_host_and_a_nat_edge(self):
        motd = self.render("meridian-bank", "name=grayspace-ubuntu-lxc\nversion=24.04-2\n")
        self.assertEqual(motd["mb-web01"], "\n".join([
            banner(),
            "  Image:       grayspace-ubuntu-lxc 24.04-2",
            "  Deployment:  abc",
            "  Enclave:     meridian-bank",
            "  Instance:    mb",
            "  Host:        mb-web01",
            "  Site:        hq",
            "  Roles:       web",
            "  Addresses:   192.168.20.10/24, public 209.151.130.3",
            "  Names:       www.meridian-bank.com",
            "", ""]))
        # A host without roles or names has no such lines; an edge's addresses are its WANs' and its segments'
        self.assertNotIn("Names:", motd["mb-ws-01"])
        self.assertIn("  Roles:       ghosts-client\n", motd["mb-ws-01"])
        edge = motd["mb-hq-edge"]
        self.assertIn("  Host:        mb-hq-edge\n  Site:        hq\n  Roles:       edge router, NAT\n  Addresses:   209.151.130.2, 192.168.0.1, 192.168.20.1\n", edge)

    def test_a_guest_whose_image_recorded_nothing(self):
        """Images built before they recorded themselves, and a site's own: a host's catalog image, by
        name alone; an edge says nothing."""
        motd = self.render("routed-campus")
        host = next(m for g, m in motd.items() if not g.endswith("-edge"))
        self.assertRegex(host, r"\n  Image:       grayspace-[a-z-]+\n  Deployment:")
        edge = motd["rc-campus-edge"]
        self.assertNotIn("Image:", edge)
        self.assertIn("  Roles:       edge router, routed (AS64512)\n", edge)

    def test_an_internet_host_has_one_address(self):
        motd = self.render("information-environment")
        v = json.loads((GOLDEN / "information-environment.vars.json").read_text())
        name, host = next((g, h) for g, h in v["slice_hosts"].items() if h["site"] is None)
        self.assertIn(f"  Addresses:   {host['ip']}/{host['prefixlen']}\n", motd[name])
        self.assertNotIn("Site:", motd[name])

    def test_the_role_writes_it_on_every_guest_but_windows(self):
        main = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        include = next(t for t in main if t.get("ansible.builtin.include_tasks") == "motd.yml")
        self.assertEqual(include["when"], "gs_family != 'windows'")
        # The same script as the images run, and its banner is the template's
        tasks = yaml.safe_load((ROLE / "tasks" / "motd.yml").read_text())
        self.assertEqual(tasks[0]["ansible.builtin.script"]["cmd"], SCRIPT.name)
        self.assertIn(f"\nBANNER='{banner()}'\n", SCRIPT.read_text())


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible is not installed")
class CoreMessage(unittest.TestCase):
    """main.yml's own task, on a router, a DNS server and a CA of the golden tfvars."""

    HOSTS = {"routers": "lum-chi", "core_dns": "root-a", "core_ca": "ca-graytrust"}

    def render(self, environment_id: str = None) -> dict:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work)
        (work / "host_vars").mkdir()
        for group, host in self.HOSTS.items():
            (work / "host_vars" / f"{host}.json").write_text(json.dumps(TFVARS[group][host]))
        plays = yaml.safe_load((ROOT / "ansible" / "main.yml").read_text())
        (core,) = [p for p in plays if p["name"] == "Write the login message"]
        self.assertEqual(core["hosts"], "routers:core_dns:core_ca")
        tasks = [
            {"ansible.builtin.set_fact": {"motd_image": {"stdout": "name=grayspace-alpine\nversion=3.24-1\n"}}},
            template_task(core["tasks"], work),
        ]
        inventory = "".join(f"[{group}]\n{host} ansible_connection=local\n" for group, host in self.HOSTS.items())
        r = play(work, tasks, inventory, {}, environment_id)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])
        return {host: (work / f"{host}.motd").read_text() for host in self.HOSTS.values()}

    def test_a_router_a_dns_server_and_a_ca(self):
        motd = self.render("abc")
        router = TFVARS["routers"]["lum-chi"]
        self.assertEqual(motd["lum-chi"], "\n".join([
            banner(),
            "  Image:       grayspace-alpine 3.24-1",
            "  Deployment:  abc",
            "  Host:        lum-chi",
            f"  ISP:         {router['isp_name']} (AS{router['asn']})",
            f"  Location:    {router['location']['name']}",
            "  Role:        " + ", ".join(["core router"] + (router["roles"] or [])),
            f"  Addresses:   {router['loopback_ip']}",
            "", ""]))
        self.assertIn("  Host:        root-a\n  Role:        core DNS, root-dns\n  Addresses:   198.41.0.4/24\n", motd["root-a"])
        self.assertIn("  Host:        ca-graytrust\n  Role:        certificate authority GrayTrust\n", motd["ca-graytrust"])
        self.assertNotIn("ISP:", motd["root-a"])

    def test_without_the_environment_id(self):
        """task configure from a shell that didn't source the environment: no line, and no failure."""
        motd = self.render()
        self.assertNotIn("Deployment:", motd["lum-chi"])
        self.assertIn("  Host:        lum-chi\n", motd["lum-chi"])


if __name__ == "__main__":
    unittest.main()
