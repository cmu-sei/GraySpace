#!/bin/sh
# Makes the GraySpace Rocky LXC template's root filesystem (rocky-lxc.pkr.hcl), as root in the
# Rocky build VM: Proxmox's template, provisioned in a chroot by provision.sh, packed for Proxmox.
set -eu
umask 022

# The builder's proxy, as the VM reaches it: QEMU's user network puts the build host at 10.0.2.2
for v in http_proxy https_proxy; do
    eval "p=\${$v:-}"
    if [ -n "$p" ]; then
        export "$v=$(echo "$p" | sed -e 's#//localhost\b#//10.0.2.2#' -e 's#//127\.0\.0\.1\b#//10.0.2.2#')"
    fi
done

cloud-init status --wait > /dev/null || true
dnf install -y -q zstd xz tar

root=/var/tmp/rootfs
curl -fsSL -o /var/tmp/template.tar.xz "$PVE_TEMPLATE_URL"
echo "$PVE_TEMPLATE_SHA512  /var/tmp/template.tar.xz" | sha512sum -c -
mkdir -p "$root"
tar --numeric-owner -C "$root" -xJf /var/tmp/template.tar.xz
rm /var/tmp/template.tar.xz

# The chroot resolves names and reaches the proxy as the build VM does
if [ -n "${http_proxy:-}" ]; then
    printf 'proxy=%s\n' "$http_proxy" >> "$root/etc/dnf/dnf.conf"
fi
resolv_kept=""
if [ -e "$root/etc/resolv.conf" ] || [ -L "$root/etc/resolv.conf" ]; then
    mv "$root/etc/resolv.conf" "$root/etc/resolv.conf.grayspace-build"; resolv_kept=1
fi
cp /etc/resolv.conf "$root/etc/resolv.conf"
# Fresh proc and sysfs, not the build VM's: its /sys/fs/selinux would make the chroot's tools act
# as if SELinux were on (and keep the unmount busy)
mount --rbind /dev "$root/dev"
mount -t proc proc "$root/proc"
mount -t sysfs sysfs "$root/sys"

install -m 0755 /tmp/provision.sh "$root/tmp/provision.sh"
install -m 0755 /tmp/motd.sh "$root/tmp/motd.sh"
chroot "$root" /usr/bin/env -i PATH=/usr/sbin:/usr/bin IMAGE_VERSION="$IMAGE_VERSION" /bin/bash /tmp/provision.sh

# Lazily if something the chroot started (dnf's gpg-agent) still holds them
umount "$root/sys" "$root/proc" || umount -l "$root/sys" "$root/proc"
umount -R "$root/dev" || umount -Rl "$root/dev"
rm -f "$root/etc/resolv.conf" "$root/tmp/provision.sh" "$root/tmp/motd.sh"
if [ -n "$resolv_kept" ]; then mv "$root/etc/resolv.conf.grayspace-build" "$root/etc/resolv.conf"; fi
sed -i '/^proxy=/d' "$root/etc/dnf/dnf.conf"

# Numeric owners and no SELinux labels (containers run without SELinux), as Proxmox's templates
tar --numeric-owner -C "$root" -cf - . | zstd -19 -T0 -q -o /var/tmp/rootfs.tar.zst
rm -rf "$root"
