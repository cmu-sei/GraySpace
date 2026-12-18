# The GraySpace Debian LXC template: the multi-purpose Debian 13 (trixie) container for enclave hosts.
#
# Proxmox's Debian 13 template with the packages of the host roles that run in a container (dns,
# file, mail, web, ghosts-client; ad-dc needs a VM: packer/debian-vm) and their services off: each
# role turns on its own, and skips the install (and the package index download) when the image has
# them. Proxmox sets the hostname, network, resolver, root's SSH key and new SSH host keys when it
# creates a container from it. Its network is ifupdown2 with dhclient, in an /etc/network/interfaces
# Proxmox rewrites at every start (grayspace-host keeps management DHCP in check with dhclient hooks).
#
# Built with Docker, not on a Proxmox node: the template is only a root filesystem tarball.
#
#   task image:build:debian-lxc      # imports the Proxmox template, then packer init + build
#
# Output: output/grayspace-debian-lxc-<image_version>.tar.zst and its .sha256. Publish it at the URL
# in images/images.csv (the grayspace-debian-lxc row); bump image_version for every published build.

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
  default     = "13-1"
  description = "<Debian release>-<build>; part of the file name, so a new build is a new file"
}
variable "base_image" {
  type        = string
  default     = "grayspace/pve-debian:13"
  description = "Proxmox's Debian template, docker import-ed (task image:build:debian-lxc)"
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
  output    = "${path.root}/output/grayspace-debian-lxc-${var.image_version}"
}

source "docker" "debian" {
  image       = var.base_image
  pull        = false
  export_path = "${local.output}.tar"
  run_command = ["-d", "-i", "-t", "--network=${var.network}", "--entrypoint=/bin/sh", "--", "{{.Image}}"]
}

build {
  sources = ["source.docker.debian"]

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
  # large export) and checks every header on the way; zstd decompresses fastest, inside the create slot
  post-processor "shell-local" {
    inline = [
      "set -e",
      "docker run --rm -i --network=${var.network} ${join(" ", [for e in local.proxy_env : "-e '${e}'"])} -v '${abspath("${path.root}/../scripts")}:/scripts:ro' alpine:3.24 sh -c 'set -o pipefail; apk add -q zstd python3 >/dev/null && python3 -I /scripts/strip-dockerenv.py | zstd -19 -T0 -c' < '${local.output}.tar' > '${local.output}.tar.zst'",
      "rm '${local.output}.tar'",
      "cd '${path.root}/output' && sha256sum 'grayspace-debian-lxc-${var.image_version}.tar.zst' > 'grayspace-debian-lxc-${var.image_version}.tar.zst.sha256'",
    ]
  }
}
