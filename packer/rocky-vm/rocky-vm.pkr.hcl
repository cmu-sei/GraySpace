# The GraySpace Rocky VM image: a multi-purpose Rocky Linux 10 server for enclave hosts that need a
# VM, or a RHEL-family server with SELinux enforcing.
#
# Rocky's GenericCloud image (NetworkManager, which cloud-init configures from Proxmox's NoCloud
# drive) with the QEMU guest agent (Terraform and Proxmox read the VM's addresses from it) and the
# packages of the host roles that support Rocky (dns, file, mail, web, ghosts-client; not ad-dc:
# Rocky's Samba has no domain controller) with their services off: each role turns on its own, and
# skips the install (and the package index download) when the image has them.
#
# Rocky 10 is built for x86-64-v3 (AVX2): Proxmox gives Rocky VMs that CPU type
# (terraform/slice/main.tf), and the build VM runs with cpu_model max under software emulation
# (QEMU emulates AVX2), or host with KVM.
#
# Built with QEMU in a container (packer/qemu-builder), with KVM when the host has /dev/kvm and
# software emulation (much slower) otherwise:
#
#   task image:build:rocky-vm
#
# Output: output/grayspace-rocky-vm-<image_version>.qcow2 and its .sha256. Publish it at the URL in
# images/images.csv (the grayspace-rocky-vm row); bump image_version for every published build.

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
  default     = "10-1"
  description = "<Rocky release>-<build>; part of the file name, so a new build is a new file"
}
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
# The image's virtual size, the cloud image's own (it can't shrink); instances grow it to their
# disk size (cloud-init's growpart)
variable "disk_size" {
  type    = string
  default = "10G"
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
  name      = "grayspace-rocky-vm-${var.image_version}"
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
  # Freed blocks reach the image (fstrim at the end), and the conversion compresses it
  disk_discard       = "unmap"
  disk_detect_zeroes = "unmap"
  disk_compression   = true
  net_device         = "virtio-net"
  accelerator        = var.accelerator
  cpu_model          = var.cpu_model
  cpus               = 2
  memory             = 2048
  headless           = true
  output_directory   = local.build_dir
  vm_name            = "${local.name}.qcow2"

  # The build's cloud-init seed: a build user removed at shutdown (ISO made with xorriso)
  cd_files = ["${path.root}/seed/meta-data", "${path.root}/seed/user-data"]
  cd_label = "cidata"

  communicator = "ssh"
  ssh_username = "packer"
  ssh_password = "packer"
  # Software emulation boots in minutes, not seconds
  ssh_timeout = "45m"
  # Everything but the build user is cleaned by the last provisioner; the user goes here, in one
  # root shell (sudo refuses a user it can't find)
  shutdown_command = "sudo sh -c 'userdel -rf packer; rm -f /etc/sudoers.d/90-cloud-init-users; shutdown -P now'"
  shutdown_timeout = "15m"
}

build {
  sources = ["source.qemu.rocky"]

  # The login message and /etc/grayspace/image, as every GraySpace image has them
  provisioner "file" {
    source      = "${path.root}/../../ansible/roles/grayspace-host/files/motd.sh"
    destination = "/tmp/motd.sh"
  }

  provisioner "shell" {
    script           = "${path.root}/scripts/provision.sh"
    environment_vars = concat(local.proxy_env, ["IMAGE_VERSION=${var.image_version}"])
    execute_command  = "sudo -E sh -c '{{ .Vars }} {{ .Path }}'"
    # cloud-init in the build VM may still hold apt when SSH comes up
    start_retry_timeout = "10m"
  }

  provisioner "shell" {
    script          = "${path.root}/scripts/cleanup.sh"
    execute_command = "sudo -E sh -c '{{ .Vars }} {{ .Path }}'"
  }

  post-processor "shell-local" {
    inline = [
      "set -e",
      "mv '${local.build_dir}/${local.name}.qcow2' '${path.root}/output/${local.name}.qcow2'",
      "rm -rf '${local.build_dir}'",
      "cd '${path.root}/output' && sha256sum '${local.name}.qcow2' > '${local.name}.qcow2.sha256'",
    ]
  }
}
