# The GraySpace Rocky LXC template: the multi-purpose Rocky Linux 10 container for enclave hosts.
#
# Proxmox's Rocky 10 template with sshd (the template has none), and the packages of the host roles
# that support Rocky (dns, file, mail, web, ghosts-client) with their services off: each role turns
# on its own, and skips the install (and the package index download) when the image has them.
# Proxmox sets the hostname, network (NetworkManager keyfiles, rewritten at every start), resolver,
# root's SSH key and new SSH host keys when it creates a container from it.
#
# Rocky 10's binaries need an x86-64-v3 CPU (AVX2), which a Docker build on the build machine
# can't count on (the other LXC images are Docker builds). So the build boots a Rocky build VM
# (cpu_model max under software emulation, host with KVM), unpacks Proxmox's template in it,
# provisions it in a chroot (scripts/provision.sh) and downloads the packed root filesystem; the
# build VM's own disk is thrown away.
#
#   task image:build:rocky-lxc
#
# Output: output/grayspace-rocky-lxc-<image_version>.tar.zst and its .sha256. Publish it at the URL
# in images/images.csv (the grayspace-rocky-lxc row); bump image_version for every published build.

packer {
  required_plugins {
    qemu = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

variable "image_version" {
  type        = string
  default     = "10-2"
  description = "<Rocky release>-<build>; part of the file name, so a new build is a new file"
}
# Proxmox's Rocky template, the image's base (with its sha512 from Proxmox's aplinfo)
variable "pve_template_url" {
  type    = string
  default = "http://download.proxmox.com/images/system/rockylinux-10-default_20251001_amd64.tar.xz"
}
variable "pve_template_sha512" {
  type    = string
  default = "025d346a9aa9b27b90c28147cece917659cb320508cf248f59c776a00fd3a7009a9e1e0812217c990398588bb11b5a38abca82c0991a161ba3f27e1c6ee190ac"
}
# The build VM: Rocky's cloud image
variable "cloud_image_url" {
  type    = string
  default = "https://dl.rockylinux.org/pub/rocky/10/images/x86_64/Rocky-10-GenericCloud-Base.latest.x86_64.qcow2"
}
variable "cloud_image_checksum" {
  type    = string
  default = "file:https://dl.rockylinux.org/pub/rocky/10/images/x86_64/Rocky-10-GenericCloud-Base.latest.x86_64.qcow2.CHECKSUM"
}
# kvm, or tcg without /dev/kvm (the task picks)
variable "accelerator" {
  type    = string
  default = "kvm"
}
# host with KVM, max without (the task picks): Rocky 10 needs x86-64-v3, which QEMU's default
# CPU model lacks
variable "cpu_model" {
  type    = string
  default = "host"
}
# The build VM's disk: room for the template, the root filesystem and its archive
variable "disk_size" {
  type    = string
  default = "12G"
}
# The build VM's downloads go through the builder's proxy, if it has one. The VM reaches the build
# host as 10.0.2.2 (QEMU's user network), not as localhost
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
  name      = "grayspace-rocky-lxc-${var.image_version}"
  build_dir = "${path.root}/output/build-${var.image_version}"
  proxy_env = ["http_proxy=${var.http_proxy}", "https_proxy=${var.https_proxy}", "no_proxy=${var.no_proxy}"]
}

source "qemu" "rocky" {
  iso_url        = var.cloud_image_url
  iso_checksum   = var.cloud_image_checksum
  disk_image     = true
  disk_size      = var.disk_size
  format         = "qcow2"
  disk_interface = "virtio"
  # The build VM's disk is thrown away
  skip_compaction  = true
  net_device       = "virtio-net"
  accelerator      = var.accelerator
  cpu_model        = var.cpu_model
  cpus             = 2
  memory           = 2048
  headless         = true
  output_directory = local.build_dir
  vm_name          = "build.qcow2"

  # The build's cloud-init seed: a build user removed at shutdown (ISO made with xorriso)
  cd_files = ["${path.root}/seed/meta-data", "${path.root}/seed/user-data"]
  cd_label = "cidata"

  communicator = "ssh"
  ssh_username = "packer"
  ssh_password = "packer"
  # Software emulation boots in minutes, not seconds
  ssh_timeout      = "45m"
  shutdown_command = "sudo shutdown -P now"
  shutdown_timeout = "15m"
}

build {
  sources = ["source.qemu.rocky"]

  provisioner "file" {
    source      = "${path.root}/scripts/provision.sh"
    destination = "/tmp/provision.sh"
  }
  # The login message and /etc/grayspace/image, as every GraySpace image has them: build-rootfs.sh
  # puts it in the chroot for provision.sh
  provisioner "file" {
    source      = "${path.root}/../../ansible/roles/grayspace-host/files/motd.sh"
    destination = "/tmp/motd.sh"
  }

  provisioner "shell" {
    script = "${path.root}/scripts/build-rootfs.sh"
    environment_vars = concat(local.proxy_env, [
      "IMAGE_VERSION=${var.image_version}",
      "PVE_TEMPLATE_URL=${var.pve_template_url}",
      "PVE_TEMPLATE_SHA512=${var.pve_template_sha512}",
    ])
    execute_command = "sudo -E sh -c '{{ .Vars }} {{ .Path }}'"
    # cloud-init in the build VM may still hold dnf when SSH comes up
    start_retry_timeout = "10m"
  }

  provisioner "file" {
    direction   = "download"
    source      = "/var/tmp/rootfs.tar.zst"
    destination = "${path.root}/output/${local.name}.tar.zst"
  }

  post-processor "shell-local" {
    inline = [
      "set -e",
      "rm -rf '${local.build_dir}'",
      "cd '${path.root}/output' && sha256sum '${local.name}.tar.zst' > '${local.name}.tar.zst.sha256'",
    ]
  }
}
