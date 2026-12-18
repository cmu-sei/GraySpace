#!/bin/sh
# Provisions the GraySpace Rocky VM image (rocky-vm.pkr.hcl), as root in the build VM.
set -eu

# The builder's proxy, as the VM reaches it: QEMU's user network puts the build host at 10.0.2.2
for v in http_proxy https_proxy; do
    eval "p=\${$v:-}"
    if [ -n "$p" ]; then
        export "$v=$(echo "$p" | sed -e 's#//localhost\b#//10.0.2.2#' -e 's#//127\.0\.0\.1\b#//10.0.2.2#')"
    fi
done
if [ -n "${http_proxy:-}" ]; then
    printf 'proxy=%s\n' "$http_proxy" >> /etc/dnf/dnf.conf
fi

cloud-init status --wait > /dev/null || true

# Nothing refreshes on its own: first boots would race Ansible for dnf's lock, and enclave hosts
# reach the real internet only while a job runs
systemctl disable --now dnf-makecache.timer

dnf -y upgrade
# Base: the guest agent and what Ansible and an operator use (htop is EPEL's, not Rocky's).
# python3-libselinux and policycoreutils-python-utils: Ansible's file modules and the roles'
# SELinux labels; libicu: the GHOSTS client's .NET runtime
dnf install -y --setopt=install_weak_deps=False \
    qemu-guest-agent python3 python3-dnf python3-libselinux policycoreutils-python-utils chrony \
    ca-certificates curl wget libicu \
    iproute iputils traceroute mtr bind-utils tcpdump nmap-ncat nmap whois \
    lsof psmisc less vim-enhanced nano tmux zip unzip tar rsync jq tree file acl attr
# The host roles' packages (ansible/roles/*/tasks, in Rocky's names: grayspace-host's
# gs_rpm_names): file, dns, mail, web, ghosts-client. Not ad-dc: Rocky's Samba has no DC
dnf install -y --setopt=install_weak_deps=False \
    samba \
    bind bind-utils \
    postfix dovecot \
    nginx

# Every role turns on its own service. Filtering is the enclave edge's job, not the host's
systemctl disable --now smb nmb named nginx postfix dovecot
if rpm -q firewalld > /dev/null 2>&1; then
    dnf remove -y firewalld
fi

# Proxmox attaches a NoCloud drive (configdrive2 for Windows only); don't probe clouds on boot
cat > /etc/cloud/cloud.cfg.d/90-grayspace.cfg <<'CFG'
# GraySpace: instances get their seed from Proxmox's cloud-init drive
datasource_list: [NoCloud, ConfigDrive, None]
CFG

# What the image is, and the login message (the file provisioner put the script in /tmp)
sh /tmp/motd.sh grayspace-rocky-vm "$IMAGE_VERSION"
