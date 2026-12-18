"""packer validate on the Windows slice template (packer/windows/) and the GraySpace images
(packer/alpine-lxc/, packer/desktop-lxc/, packer/kali-desktop-lxc/, and the enclave host images, one HostImage each),
that each host image has its roles' packages, that every image records what it is and has the
GraySpace login message, and that the GHOSTS image has the pinned client where the role looks for it."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = ROOT / "packer" / "windows"
ALPINE = ROOT / "packer" / "alpine-lxc"
DESKTOP = ROOT / "packer" / "desktop-lxc"
UBUNTU_LXC = ROOT / "packer" / "ubuntu-lxc"
GHOSTS_LXC = ROOT / "packer" / "ghosts-lxc"
UBUNTU_VM = ROOT / "packer" / "ubuntu-vm"
DEBIAN_LXC = ROOT / "packer" / "debian-lxc"
DEBIAN_VM = ROOT / "packer" / "debian-vm"
ROCKY_LXC = ROOT / "packer" / "rocky-lxc"
ROCKY_VM = ROOT / "packer" / "rocky-vm"
KALI_DESKTOP = ROOT / "packer" / "kali-desktop-lxc"


def packer_init(test: unittest.TestCase, directory: Path):
    init = subprocess.run(["packer", "init", "."], cwd=directory, capture_output=True, text=True, timeout=600)
    if init.returncode != 0:
        test.skipTest(f"packer init failed (no network?): {init.stderr[-300:]}")


def catalog_url(name: str) -> str:
    rows = [line.split(",") for line in (ROOT / "images" / "images.csv").read_text().splitlines()]
    return next(row[3] for row in rows if row[0] == name)


def variable_default(template: str, name: str) -> str:
    match = re.search(r'variable "%s" \{[^}]*default\s*=\s*"([^"]+)"' % name, template)
    assert match, name
    return match.group(1)


@unittest.skipUnless(shutil.which("packer"), "packer is not installed")
class WindowsTemplate(unittest.TestCase):
    def test_validate(self):
        packer_init(self, WINDOWS)
        with tempfile.NamedTemporaryFile("w", suffix=".pkrvars.hcl") as f:
            f.write((WINDOWS / "windows.auto.pkrvars.hcl.example").read_text())
            f.flush()
            result = subprocess.run(["packer", "validate", f"-var-file={f.name}", "."], cwd=WINDOWS, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fmt(self):
        result = subprocess.run(["packer", "fmt", "-check", "."], cwd=WINDOWS, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)


class AlpineImage(unittest.TestCase):
    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_validate(self):
        packer_init(self, ALPINE)
        result = subprocess.run(["packer", "validate", "."], cwd=ALPINE, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_fmt(self):
        result = subprocess.run(["packer", "fmt", "-check", "."], cwd=ALPINE, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_exporters_are_the_plays_versions(self):
        """The router play skips an exporter the image has, so the image must bake in its version."""
        versions = yaml.safe_load((ROOT / "ansible" / "versions.yml").read_text())
        template = (ALPINE / "alpine-lxc.pkr.hcl").read_text()
        for name in ("frr_exporter_version", "node_exporter_version"):
            self.assertEqual(variable_default(template, name), str(versions[name]), name)

    def test_the_catalog_url_names_the_build(self):
        """The base and slices name the file after the URL, so it must carry the image version."""
        version = variable_default((ALPINE / "alpine-lxc.pkr.hcl").read_text(), "image_version")
        url = catalog_url("grayspace-alpine")
        self.assertTrue(url.endswith(f"/grayspace-alpine-{version}.tar.zst"), url)


class DesktopImage(unittest.TestCase):
    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_validate(self):
        packer_init(self, DESKTOP)
        result = subprocess.run(["packer", "validate", "."], cwd=DESKTOP, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_fmt(self):
        result = subprocess.run(["packer", "fmt", "-check", "."], cwd=DESKTOP, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_catalog_url_names_the_build(self):
        """Enclaves name the file after the image, so a new build needs a new URL to replace it."""
        version = variable_default((DESKTOP / "desktop-lxc.pkr.hcl").read_text(), "image_version")
        url = catalog_url("grayspace-desktop")
        self.assertTrue(url.endswith(f"/grayspace-desktop-{version}.tar.zst"), url)

    def test_the_launchers_are_installed(self):
        """The panel and the desktop icons name the same applications, which the build installs."""
        tint2 = (DESKTOP / "files" / "etc" / "skel" / ".config" / "tint2" / "tint2rc").read_text()
        provision = (DESKTOP / "scripts" / "provision.sh").read_text()
        icons = [line.split()[0] for line in re.search(r"<<'EOF'\n(.*?)\nEOF", provision, re.S).group(1).splitlines()]
        launchers = re.findall(r"launcher_item_app = /usr/share/applications/(\S+)\.desktop", tint2)
        self.assertEqual(launchers, icons)


def desktop_icons(directory: Path) -> list:
    """The desktop icons a desktop build's provision.sh writes, by launcher name."""
    provision = (directory / "scripts" / "provision.sh").read_text()
    return [line.split()[0] for line in re.search(r"done <<'EOF'\n(.*?)\nEOF", provision, re.S).group(1).splitlines()]


class KaliDesktopImage(unittest.TestCase):
    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_validate(self):
        packer_init(self, KALI_DESKTOP)
        result = subprocess.run(["packer", "validate", "."], cwd=KALI_DESKTOP, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_fmt(self):
        result = subprocess.run(["packer", "fmt", "-check", "."], cwd=KALI_DESKTOP, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_catalog_url_names_the_build(self):
        version = variable_default((KALI_DESKTOP / "kali-desktop-lxc.pkr.hcl").read_text(), "image_version")
        url = catalog_url("grayspace-kali-desktop")
        self.assertTrue(url.endswith(f"/grayspace-kali-desktop-{version}.tar.zst"), url)

    def test_the_base_image_is_pinned(self):
        """A Kali release's image is replaced in place: only its digest names one build."""
        base = variable_default((KALI_DESKTOP / "kali-desktop-lxc.pkr.hcl").read_text(), "base_image")
        self.assertRegex(base, r"^kalilinux/kali-last-release@sha256:[0-9a-f]{64}$")

    def test_the_desktops_launchers_come_first(self):
        """It installs the GraySpace desktop's files, with Firefox ESR for Firefox: the panel's
        launchers (rewritten so) are its first desktop icons, then the Kali tools'."""
        tint2 = (DESKTOP / "files" / "etc" / "skel" / ".config" / "tint2" / "tint2rc").read_text()
        launchers = re.findall(r"launcher_item_app = /usr/share/applications/(\S+)\.desktop", tint2)
        icons = desktop_icons(KALI_DESKTOP)
        self.assertEqual(icons[:len(launchers)], ["firefox-esr" if name == "firefox" else name for name in launchers])
        self.assertIn("firefox-esr.desktop", (KALI_DESKTOP / "scripts" / "provision.sh").read_text())


def role_packages(image_type: str, os_family: str | None = None) -> dict:
    """gs_packages of each host role's installs (grayspace-host's packages.yml), by role, for the roles
    that run on an image type (a role's image_types, every type when it has none) and, given one, an
    OS family (its os_families)."""
    out = {}
    for tasks in sorted((ROOT / "ansible" / "roles").glob("*/tasks/*.yml")):
        role = tasks.parts[-3]
        meta = ROOT / "ansible" / "roles" / role / "meta" / "grayspace.yml"
        info = (yaml.safe_load(meta.read_text()) or {}) if meta.exists() else {}
        types = info.get("image_types")
        if types and image_type not in types:
            continue
        if os_family and info.get("os_families") and os_family not in info["os_families"]:
            continue
        for task in yaml.safe_load(tasks.read_text()) or []:
            if (task.get("ansible.builtin.include_role") or {}).get("tasks_from") == "packages":
                out.setdefault(role, []).extend(task["vars"]["gs_packages"])
    return out


def rpm_names() -> dict:
    """The dnf names of the roles' Debian package names (grayspace-host's gs_rpm_names)."""
    return yaml.safe_load((ROOT / "ansible" / "roles" / "grayspace-host" / "vars" / "main.yml").read_text())["gs_rpm_names"]


def provisioned_packages(script: Path) -> set:
    """Every package an apt-get or dnf install line of a provision script names."""
    installed = set()
    for args in re.findall(r"(?:apt-get|dnf) install ((?:[^\n]*\\\n)*[^\n]*)", script.read_text()):
        installed |= {w for w in args.replace("\\\n", " ").split() if not w.startswith("-")}
    return installed


class HostImage:
    """The checks of a GraySpace image for enclave hosts: a subclass per build sets these."""
    directory: Path
    catalog: str  # its images/images.csv row
    extension: str
    image_type: str  # lxc or vm: the roles whose image_types allow it
    os_family: str  # the roles whose os_families have it
    package_manager = "apt"
    provision: Path = None  # the script that installs its packages, when not its own

    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_validate(self):
        packer_init(self, self.directory)
        result = subprocess.run(["packer", "validate", "."], cwd=self.directory, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("packer"), "packer is not installed")
    def test_fmt(self):
        result = subprocess.run(["packer", "fmt", "-check", "."], cwd=self.directory, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_catalog_url_names_the_build(self):
        """Enclaves name the file after the image, so a new build needs a new URL to replace it."""
        version = variable_default((self.directory / f"{self.directory.name}.pkr.hcl").read_text(), "image_version")
        url = catalog_url(self.catalog)
        self.assertTrue(url.endswith(f"/{self.catalog}-{version}.{self.extension}"), url)

    def test_the_image_has_the_roles_packages(self):
        """A role skips its install (and the package index download) only when the image has all of it."""
        installed = provisioned_packages(self.provision or self.directory / "scripts" / "provision.sh")
        names = rpm_names() if self.package_manager == "dnf" else {}
        packages = role_packages(self.image_type, self.os_family)
        self.assertIn("dns", packages)
        if self.image_type == "lxc" or self.os_family == "rocky":
            self.assertNotIn("ad-dc", packages)  # VMs only, and not on Rocky
        for role, debian_names in packages.items():
            wanted = {names.get(n, n) for n in debian_names} - {None, ""}
            self.assertEqual(sorted(wanted - installed), [], role)


class UbuntuLxcImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = UBUNTU_LXC, "grayspace-ubuntu-lxc", "tar.zst", "lxc"
    os_family = "ubuntu"


class GhostsLxcImage(HostImage, unittest.TestCase):
    """The Ubuntu LXC image with the GHOSTS client built in."""
    directory, catalog, extension, image_type = GHOSTS_LXC, "grayspace-ghosts-lxc", "tar.zst", "lxc"
    os_family = "ubuntu"
    provision = UBUNTU_LXC / "scripts" / "provision.sh"

    def setUp(self):
        self.template = (GHOSTS_LXC / "ghosts-lxc.pkr.hcl").read_text()
        self.script = (GHOSTS_LXC / "scripts" / "provision.sh").read_text()
        self.versions = yaml.safe_load((ROOT / "ansible" / "versions.yml").read_text())

    def test_it_is_the_ubuntu_lxc_image_and_then_the_client(self):
        """It runs the Ubuntu LXC image's provisioning, not a copy of it, under its own name."""
        ubuntu = self.template.index('script           = "${path.root}/../ubuntu-lxc/scripts/provision.sh"')
        own = self.template.index('script = "${path.root}/scripts/provision.sh"')
        self.assertLess(ubuntu, own)
        self.assertIn('"IMAGE_NAME=grayspace-ghosts-lxc"', self.template)
        self.assertNotIn("apt-get", self.script)

    def test_the_client_is_the_pinned_release(self):
        """ansible/versions.yml pins the release; the build takes that one, checked, and the image's
        version and catalog description name it."""
        version = str(self.versions["ghosts_client_version"])
        self.assertEqual(variable_default(self.template, "ghosts_client_version"), version)
        self.assertEqual(variable_default(self.template, "ghosts_client_sha256"), self.versions["ghosts_client_sha256"])
        self.assertRegex(self.versions["ghosts_client_sha256"], r"^[0-9a-f]{64}$")
        url = self.versions["ghosts_client_url"].replace("{{ ghosts_client_version }}", "${GHOSTS_CLIENT_VERSION}")
        self.assertIn(f'url="{url}"', self.script)
        self.assertIn('echo "${GHOSTS_CLIENT_SHA256}  /tmp/client-release.zip" | sha256sum -c -', self.script)
        self.assertRegex(variable_default(self.template, "image_version"), rf"^24\.04-{re.escape(version)}-\d+$")
        row = next(line for line in (ROOT / "images" / "images.csv").read_text().splitlines() if line.startswith("grayspace-ghosts-lxc,"))
        self.assertIn(f"GHOSTS client {version} built in", row)
        self.assertEqual(row.split(",")[7], "ghosts-client")  # the feature the plan reads (plan.IMAGE_PROVIDES)

    def test_the_client_is_where_the_role_puts_it(self):
        """The role unpacks a client_url in ghosts_install_dir and finds the program and its
        configuration there; the image's client is found the same way, and its unit is the role's."""
        role = ROOT / "ansible" / "roles" / "ghosts-client"
        install_dir = yaml.safe_load((role / "defaults" / "main.yml").read_text())["ghosts_install_dir"]
        self.assertIn(f"\ndir={install_dir}\n", self.script)
        self.assertIn('unzip -q /tmp/client-release.zip -d "$dir"', self.script)
        program = re.search(r'\nprogram="\$dir/(\S+)"\n', self.script).group(1)
        self.assertEqual(program.rsplit("/", 1)[-1], "Ghosts.Client.Universal")  # the role's default executable
        unit = (GHOSTS_LXC / "files" / "ghosts-client.service").read_text()
        rendered = (role / "templates" / "ghosts-client.service.j2").read_text() \
            .replace("{{ ghosts_executable | dirname }}", f"{install_dir}/{program}".rsplit("/", 1)[0]) \
            .replace("{{ ghosts_executable }}", f"{install_dir}/{program}").replace(" slice {{ slice_instance }}", "")
        self.assertNotIn("{{", rendered)
        self.assertEqual(unit[unit.index("[Unit]"):], rendered)
        # The role reads this to skip its download, and nothing of an instance is in the image
        tasks = (role / "tasks" / "linux.yml").read_text()
        self.assertIn("cmd: cat /etc/grayspace/ghosts-client", tasks)
        self.assertIn("> /etc/grayspace/ghosts-client", self.script)
        code = "\n".join(line for line in self.script.splitlines() if not line.lstrip().startswith("#"))
        # The unit is installed, not enabled or started, and the client's configuration is the role's to write
        self.assertNotIn("systemctl", code)
        self.assertNotIn(">", code.replace("> /etc/grayspace/ghosts-client", "").replace(">&2", ""))


class UbuntuVmImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = UBUNTU_VM, "grayspace-ubuntu-vm", "qcow2", "vm"
    os_family = "ubuntu"


class DebianLxcImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = DEBIAN_LXC, "grayspace-debian-lxc", "tar.zst", "lxc"
    os_family = "debian"


class DebianVmImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = DEBIAN_VM, "grayspace-debian-vm", "qcow2", "vm"
    os_family = "debian"


class RockyLxcImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = ROCKY_LXC, "grayspace-rocky-lxc", "tar.zst", "lxc"
    os_family, package_manager = "rocky", "dnf"


class RockyVmImage(HostImage, unittest.TestCase):
    directory, catalog, extension, image_type = ROCKY_VM, "grayspace-rocky-vm", "qcow2", "vm"
    os_family, package_manager = "rocky", "dnf"


class DockerBuilds(unittest.TestCase):
    def test_the_provisioners_set_a_umask(self):
        """Packer's Docker provisioner runs scripts with umask 0, which left world-writable files in
        the images (/etc/grayspace/image, the desktop's apt keyring)."""
        for directory in (UBUNTU_LXC, GHOSTS_LXC, DEBIAN_LXC, DESKTOP, ROCKY_LXC, KALI_DESKTOP):
            with self.subTest(image=directory.name):
                self.assertRegex((directory / "scripts" / "provision.sh").read_text(), r"\numask 022\n")


class LoginMessage(unittest.TestCase):
    """Every image runs the script that records it (/etc/grayspace/image), writes /etc/motd and
    removes what its distribution runs or fetches at login: the one the grayspace-host role runs at
    configure (tests/test_motd.py)."""

    SCRIPT = ROOT / "ansible" / "roles" / "grayspace-host" / "files" / "motd.sh"
    SOURCE = "${path.root}/../../ansible/roles/grayspace-host/files/motd.sh"
    IMAGES = {
        ALPINE: "grayspace-alpine", DESKTOP: "grayspace-desktop", KALI_DESKTOP: "grayspace-kali-desktop",
        UBUNTU_LXC: "grayspace-ubuntu-lxc", UBUNTU_VM: "grayspace-ubuntu-vm", DEBIAN_LXC: "grayspace-debian-lxc",
        DEBIAN_VM: "grayspace-debian-vm", ROCKY_LXC: "grayspace-rocky-lxc", ROCKY_VM: "grayspace-rocky-vm",
        GHOSTS_LXC: "grayspace-ghosts-lxc",
    }
    # The GHOSTS image runs the Ubuntu LXC image's provisioning: that script takes the name from the template
    NAMED_BY_TEMPLATE = {UBUNTU_LXC: UBUNTU_LXC, GHOSTS_LXC: UBUNTU_LXC}

    def test_every_image_is_covered(self):
        built = {p.parent for p in (ROOT / "packer").glob("*/*.pkr.hcl")} - {WINDOWS}
        self.assertEqual(sorted(d.name for d in built), sorted(d.name for d in self.IMAGES))

    def test_every_build_runs_the_script(self):
        self.assertTrue(self.SCRIPT.is_file())
        for directory, name in self.IMAGES.items():
            with self.subTest(image=directory.name):
                template = (directory / f"{directory.name}.pkr.hcl").read_text()
                # The build puts it in /tmp, with the image's version for it to record
                self.assertIn(f'"{self.SOURCE}"', template)
                self.assertRegex(template, r'destination\s*=\s*"/tmp/(motd\.sh)?"')
                self.assertIn('"IMAGE_VERSION=${var.image_version}"', template)
                provision = (self.NAMED_BY_TEMPLATE.get(directory, directory) / "scripts" / "provision.sh").read_text()
                if directory in self.NAMED_BY_TEMPLATE:
                    self.assertIn(f'"IMAGE_NAME={name}"', template)
                    self.assertIn('\nsh /tmp/motd.sh "$IMAGE_NAME" "$IMAGE_VERSION"\n', provision)
                else:
                    self.assertIn(f'\nsh /tmp/motd.sh {name} "$IMAGE_VERSION"\n', provision)
                # Nothing else writes the file, so the name in the catalog is the one recorded
                self.assertNotIn("> /etc/grayspace/image", provision)

    def test_the_rocky_container_gets_it_in_its_chroot(self):
        build = (ROCKY_LXC / "scripts" / "build-rootfs.sh").read_text()
        self.assertIn('install -m 0755 /tmp/motd.sh "$root/tmp/motd.sh"\n', build)

    def test_the_qemu_builder_mounts_it(self):
        """The VM builds run Packer in a container, which sees only what the task mounts."""
        task = (ROOT / "Taskfile.yml").read_text()
        self.assertIn("shared=ansible/roles/grayspace-host/files\n", task)
        self.assertIn('-v "$PWD:/repo/{{.DIR}}" -v "{{.ROOT_DIR}}/$shared:/repo/$shared:ro" -w "/repo/{{.DIR}}"', task)


class RpmNames(unittest.TestCase):
    def test_every_name_is_a_roles_package(self):
        """A mapping no role uses is a leftover (or a typo of the Debian name)."""
        used = {n for names in role_packages("vm").values() for n in names} | {n for names in role_packages("lxc").values() for n in names}
        self.assertEqual(sorted(set(rpm_names()) - used), [])


if __name__ == "__main__":
    unittest.main()
