#!/bin/bash
# Provisions the GraySpace Rocky LXC template (rocky-lxc.pkr.hcl), in a chroot of Proxmox's Rocky 10
# template in the build VM (build-rootfs.sh). No systemd runs here: units are enabled and disabled,
# not started.
set -euo pipefail
umask 022

dnf -y upgrade
# Base: sshd (Proxmox's template has none) and what Ansible and an operator use (htop is EPEL's,
# not Rocky's). libicu: the GHOSTS client's .NET runtime
dnf install -y --setopt=install_weak_deps=False \
    openssh-server python3 python3-dnf ca-certificates curl wget libicu \
    iproute iputils traceroute mtr bind-utils tcpdump nmap-ncat nmap whois \
    lsof psmisc less vim-enhanced nano tmux zip unzip tar rsync jq tree file acl attr
# The host roles' packages (ansible/roles/*/tasks, in Rocky's names: grayspace-host's
# gs_rpm_names): file, dns, mail, web, ghosts-client. ad-dc needs a VM and Debian or Ubuntu
dnf install -y --setopt=install_weak_deps=False \
    samba \
    bind bind-utils \
    postfix dovecot \
    nginx

systemctl enable sshd
# Every role turns on its own service; nothing refreshes on its own (first boots would race Ansible
# for dnf's lock, and enclave hosts reach the real internet only while a job runs)
systemctl disable smb nmb named nginx postfix dovecot dnf-makecache.timer
# Proxmox makes each container's host keys
rm -f /etc/ssh/ssh_host_*

# What the image is, and the login message (build-rootfs.sh put the script in the chroot's /tmp)
sh /tmp/motd.sh grayspace-rocky-lxc "$IMAGE_VERSION"

# No autoremove: dnf install doesn't mark a package already in the template as wanted, so it would
# take what this asked for (iputils)
dnf clean all
rm -rf /var/cache/dnf/* /tmp/* /var/tmp/* /root/.cache /root/.bash_history
find /var/log -type f -exec truncate -c -s 0 {} +
