# The GraySpace Kali desktop LXC template: an attacker workstation reached in the browser (noVNC).
#
# Kali's own container image (kalilinux/kali-last-release, pinned by digest) made bootable as a
# Proxmox container (systemd, sshd, ifupdown2 and dhclient: Proxmox maps kali-rolling to its Debian
# setup and writes /etc/network/interfaces at every start), with kali-linux-headless (the command
# line tools, without their recommends: those add 3 GB of libraries, not tools), Burp Suite and
# Wireshark, and the GraySpace desktop of packer/desktop-lxc: its files are installed from there,
# with Firefox ESR (Kali's) in place of Mozilla's Firefox. The desktop user `user` has passwordless
# sudo; websockify starts only once GraySpace's configure has written the credential the proxy
# sends (/etc/grayspace/websockify.env).
#
# Built with Docker, not on a Proxmox node: the template is only a root filesystem tarball.
#
#   task image:build:kali-desktop    # packer init + build
#
# Output: output/grayspace-kali-desktop-<image_version>.tar.zst and its .sha256. Publish it at the
# URL in images/images.csv (the grayspace-kali-desktop row); bump image_version for every published
# build, and the base image's digest with each Kali release.

packer {
  required_plugins {
    docker = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/docker"
    }
  }
}

variable "image_version" {
  type        = string
  default     = "2026.3-1"
  description = "<Kali release>-<build>; part of the file name, so a new build is a new file"
}
variable "base_image" {
  type        = string
  default     = "kalilinux/kali-last-release@sha256:cdda98c7353ef45095010e35a3dd1a45e432383a47712cf2accf5fdcbc31e635"
  description = "Kali's container image of its last release (2026.3), by digest"
}

# The build containers' network: the host's, so they resolve names as the builder does (Docker's
# bridge network falls back to public resolvers a site's network may block)
variable "network" {
  type    = string
  default = "host"
}
# The build container's downloads go through the builder's proxy, if it has one
variable "http_proxy" {
  type    = string
  default = env("http_proxy")
}
variable "https_proxy" {
  type    = string
  default = env("https_proxy")
}
variable "no_proxy" {
  type    = string
  default = env("no_proxy")
}

locals {
  proxy_env = ["http_proxy=${var.http_proxy}", "https_proxy=${var.https_proxy}", "no_proxy=${var.no_proxy}"]
  output    = "${path.root}/output/grayspace-kali-desktop-${var.image_version}"
}

source "docker" "kali" {
  image = var.base_image
  # Kali's image is multi-arch: an arm64 builder would otherwise build an arm64 template
  platform    = "linux/amd64"
  pull        = true
  export_path = "${local.output}.tar"
  run_command = ["-d", "-i", "-t", "--platform=linux/amd64", "--network=${var.network}", "--entrypoint=/bin/sh", "--", "{{.Image}}"]
}

build {
  sources = ["source.docker.kali"]

  # The GraySpace desktop's files (/tmp/files), and Kali's own (/tmp/kali)
  provisioner "file" {
    source      = "${path.root}/../desktop-lxc/files"
    destination = "/tmp/"
  }
  provisioner "file" {
    source      = "${path.root}/files/"
    destination = "/tmp/kali"
  }
  # The login message and /etc/grayspace/image, as every GraySpace image has them
  provisioner "file" {
    source      = "${path.root}/../../ansible/roles/grayspace-host/files/motd.sh"
    destination = "/tmp/motd.sh"
  }

  provisioner "shell" {
    script           = "${path.root}/scripts/provision.sh"
    environment_vars = concat(local.proxy_env, ["IMAGE_VERSION=${var.image_version}"])
  }

  # Docker leaves /.dockerenv in the export: strip-dockerenv.py drops it (tar --delete corrupted a
  # large export) and checks every header on the way. zstd decompresses fastest, inside the create
  # slot; at its highest level (a 128 MB window, which zstd decompresses without --long), since a
  # GitHub release asset must be under 2 GiB: the build fails above that. Four threads: each needs
  # over 1 GB at this level, and -T0 (one per core) ran out of memory on an 8-core, 16 GB builder
  post-processor "shell-local" {
    inline = [
      "set -e",
      "docker run --rm -i --network=${var.network} ${join(" ", [for e in local.proxy_env : "-e '${e}'"])} -v '${abspath("${path.root}/../scripts")}:/scripts:ro' alpine:3.24 sh -c 'set -o pipefail; apk add -q zstd python3 >/dev/null && python3 -I /scripts/strip-dockerenv.py | zstd --ultra -22 -T4 -c' < '${local.output}.tar' > '${local.output}.tar.zst'",
      "rm '${local.output}.tar'",
      "size=$(wc -c < '${local.output}.tar.zst'); echo \"$size bytes\"; if [ \"$size\" -ge 2147483648 ]; then echo 'Over GitHub release assets 2 GiB limit' >&2; exit 1; fi",
      "cd '${path.root}/output' && sha256sum 'grayspace-kali-desktop-${var.image_version}.tar.zst' > 'grayspace-kali-desktop-${var.image_version}.tar.zst.sha256'",
    ]
  }
}
