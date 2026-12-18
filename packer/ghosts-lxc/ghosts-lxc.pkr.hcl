# The GraySpace GHOSTS LXC template: the Ubuntu 24.04 container for enclave hosts, with the GHOSTS
# client built in.
#
# The GraySpace Ubuntu LXC template (packer/ubuntu-lxc, whose provisioning this runs first) plus the
# GHOSTS client (Ghosts.Client.Universal) of a release of github.com/cmu-sei/GHOSTS, unpacked under
# /opt/ghosts where the ghosts-client role unpacks a client_url. A host made from it needs no
# client_url: the role finds the client, writes its configuration (the API's address, the
# hostname-based identity, the timeline) and starts it. The unit is there and not enabled, and the
# client never runs in the build, so the image has no client ID. /etc/grayspace/ghosts-client
# records the release.
#
# Built with Docker, not on a Proxmox node: the template is only a root filesystem tarball. The
# build downloads the client from GitHub.
#
#   task image:build:ghosts-lxc      # imports the Proxmox template, then packer init + build
#
# Output: output/grayspace-ghosts-lxc-<image_version>.tar.zst and its .sha256. Publish it at the URL
# in images/images.csv (the grayspace-ghosts-lxc row); bump image_version for every published build,
# and with every GHOSTS release it takes (ansible/versions.yml).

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
  default     = "24.04-9.9.2-1"
  description = "<Ubuntu release>-<GHOSTS release>-<build>; part of the file name, so a new build is a new file"
}
variable "base_image" {
  type        = string
  default     = "grayspace/pve-ubuntu:24.04"
  description = "Proxmox's Ubuntu template, docker import-ed (task image:build:ghosts-lxc; the Ubuntu LXC image's and the desktop's too)"
}
# The same as ansible/versions.yml (tests/test_packer.py checks)
variable "ghosts_client_version" {
  type    = string
  default = "9.9.2"
}
variable "ghosts_client_sha256" {
  type        = string
  default     = "f62ee750f4e2aa7c0911ee267440611ad7622de271bcaf0f03a181afa80ce0c5"
  description = "Of the release's ghosts-client-universal-linux-x64.zip"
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
  output    = "${path.root}/output/grayspace-ghosts-lxc-${var.image_version}"
}

source "docker" "ubuntu" {
  image       = var.base_image
  pull        = false
  export_path = "${local.output}.tar"
  run_command = ["-d", "-i", "-t", "--network=${var.network}", "--entrypoint=/bin/sh", "--", "{{.Image}}"]
}

build {
  sources = ["source.docker.ubuntu"]

  # The login message and /etc/grayspace/image, as every GraySpace image has them
  provisioner "file" {
    source      = "${path.root}/../../ansible/roles/grayspace-host/files/motd.sh"
    destination = "/tmp/motd.sh"
  }

  # The Ubuntu LXC template's provisioning, under this image's name
  provisioner "shell" {
    script           = "${path.root}/../ubuntu-lxc/scripts/provision.sh"
    environment_vars = concat(local.proxy_env, ["IMAGE_NAME=grayspace-ghosts-lxc", "IMAGE_VERSION=${var.image_version}"])
  }

  # After it: it ends by emptying /tmp
  provisioner "file" {
    source      = "${path.root}/files/ghosts-client.service"
    destination = "/tmp/ghosts-client.service"
  }

  provisioner "shell" {
    script = "${path.root}/scripts/provision.sh"
    environment_vars = concat(local.proxy_env, [
      "GHOSTS_CLIENT_VERSION=${var.ghosts_client_version}",
      "GHOSTS_CLIENT_SHA256=${var.ghosts_client_sha256}",
    ])
  }

  # Docker leaves /.dockerenv in the export: strip-dockerenv.py drops it (tar --delete corrupted a
  # large export) and checks every header on the way; zstd decompresses fastest, inside the create slot
  post-processor "shell-local" {
    inline = [
      "set -e",
      "docker run --rm -i --network=${var.network} ${join(" ", [for e in local.proxy_env : "-e '${e}'"])} -v '${abspath("${path.root}/../scripts")}:/scripts:ro' alpine:3.24 sh -c 'set -o pipefail; apk add -q zstd python3 >/dev/null && python3 -I /scripts/strip-dockerenv.py | zstd -19 -T0 -c' < '${local.output}.tar' > '${local.output}.tar.zst'",
      "rm '${local.output}.tar'",
      "cd '${path.root}/output' && sha256sum 'grayspace-ghosts-lxc-${var.image_version}.tar.zst' > 'grayspace-ghosts-lxc-${var.image_version}.tar.zst.sha256'",
    ]
  }
}
