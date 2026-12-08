#!/bin/sh
# Leaves the image as a new instance expects it (rocky-vm.pkr.hcl); the build user is removed at
# shutdown. cloud-init makes new SSH host keys, a machine ID and the instance's user on first boot.
set -eu

sed -i '/^proxy=/d' /etc/dnf/dnf.conf
# The kernel the upgrade replaced (the build VM still runs it, which dnf protects by default; the
# image boots the new one). No autoremove: dnf install doesn't mark a package already there as
# wanted, so it would take what provision.sh asked for (iputils, from the base image)
old=$(rpm -q --last kernel-core | sed 1d | awk '{print $1}')
if [ -n "$old" ]; then
    dnf remove -y --setopt=protect_running_kernel=False $old
fi
dnf clean all
rm -rf /var/cache/dnf/*

cloud-init clean --logs --seed --machine-id
# The build VM's own connection (cloud-init names it after the NIC: an instance with an ens3 would
# pick it up); each instance gets its own from Proxmox's drive
rm -f /etc/NetworkManager/system-connections/cloud-init-*.nmconnection
# ssh_pwauth wrote this for the build; instances log in with Terraform's key
rm -f /etc/ssh/sshd_config.d/50-cloud-init.conf /etc/ssh/ssh_host_*
rm -rf /var/lib/grayspace /tmp/* /var/tmp/* /root/.cache /root/.bash_history
journalctl --rotate > /dev/null 2>&1 || true
journalctl --vacuum-time=1s > /dev/null 2>&1 || true
find /var/log -type f \( -name '*.gz' -o -name '*-[0-9]*' \) -delete
find /var/log -type f -exec truncate -c -s 0 {} +

# Freed blocks reach the qcow2 (disk_discard), so the compressed image stays small
fstrim -av || true
sync
