#!/bin/sh
# A GraySpace guest's login message is the static /etc/motd and nothing else. Guests are on a
# simulated internet with no route to the real one, so what a distribution runs or fetches for the
# message fails or waits there: Ubuntu's release check (91-release-upgrade), which showed "Failed
# to connect to https://changelogs.ubuntu.com/meta-release-lts" at every login, its news timer and
# Ubuntu Pro's news and ESM services.
#
#   motd.sh <image name> <image version>
#       An image build (packer/*/scripts/provision.sh): records the image in /etc/grayspace/image,
#       writes /etc/motd and removes the dynamic parts.
#   motd.sh
#       Configure (the role's motd.yml): removes the dynamic parts only, for guests made from an
#       image built before this. The role writes /etc/motd.
#
# Prints a "changed:" line for each thing it changes (motd.yml's changed_when), nothing when the
# guest is already as it leaves it. POSIX sh: it runs under BusyBox (Alpine), dash and bash.
# GRAYSPACE_ROOT (the tests): the tree to work on instead of /.
set -eu
umask 022

# The first line of every /etc/motd; templates/motd.j2 has the same (tests/test_motd.py)
BANNER='GraySpace'
root=${GRAYSPACE_ROOT:-}

changed() { echo "changed: $*"; }

case $# in
    0) ;;
    2)
        mkdir -p "$root/etc/grayspace"
        printf 'name=%s\nversion=%s\n' "$1" "$2" > "$root/etc/grayspace/image"
        { echo "$BANNER"; printf '  %-12s %s %s\n' 'Image:' "$1" "$2"; echo; } > "$root/etc/motd"
        chmod 0644 "$root/etc/grayspace/image" "$root/etc/motd"
        changed "wrote /etc/grayspace/image and /etc/motd"
        ;;
    *)
        echo "usage: $0 [<image name> <image version>]" >&2
        exit 2
        ;;
esac

# Debian, Ubuntu and Kali: pam_motd runs /etc/update-motd.d at every login (Ubuntu's header, help
# text, news, release check and Pro status; Debian's and Kali's uname), and Ubuntu's shows
# /etc/legal once to each user. Deleted conffiles stay deleted when their package is upgraded; the
# exclusion keeps packages installed later from adding their own.
if [ -d "$root/etc/dpkg/dpkg.cfg.d" ]; then
    conf="$root/etc/dpkg/dpkg.cfg.d/90-grayspace-motd"
    rules='# Written by GraySpace (motd.sh): the login message is /etc/motd alone
path-exclude=/etc/update-motd.d/*
path-exclude=/etc/legal'
    if [ ! -f "$conf" ] || [ "$(cat "$conf")" != "$rules" ]; then
        printf '%s\n' "$rules" > "$conf"
        changed "wrote ${conf#"$root"}"
    fi
fi
# The release check's and the news' cached messages go with their scripts
for f in "$root"/etc/update-motd.d/* "$root/etc/legal" "$root/run/motd.dynamic" \
    "$root/var/cache/motd-news" "$root/var/lib/ubuntu-release-upgrader/release-upgrade-available"; do
    if [ -e "$f" ] || [ -L "$f" ]; then
        rm -f "$f"
        changed "removed ${f#"$root"}"
    fi
done

# Ubuntu's news timer (motd.ubuntu.com, twice a day) and Ubuntu Pro's: apt news and the ESM cache
# (fetched at every apt update) and its timer. Masked, which a package upgrade doesn't undo; apt's
# hook that starts the two ignores the failure
masked=""
for unit in motd-news.timer motd-news.service apt-news.service esm-cache.service ua-timer.timer ua-timer.service; do
    if [ ! -e "$root/usr/lib/systemd/system/$unit" ] && [ ! -e "$root/lib/systemd/system/$unit" ]; then
        continue
    fi
    if [ "$(readlink "$root/etc/systemd/system/$unit" 2> /dev/null || true)" = /dev/null ]; then
        continue
    fi
    rm -f "$root/etc/systemd/system/$unit" "$root"/etc/systemd/system/*.wants/"$unit"
    ln -s /dev/null "$root/etc/systemd/system/$unit"
    masked="$masked $unit"
    changed "masked $unit"
done
# A running guest (configure, a VM build): stop what was started. No systemd runs in a container build
if [ -n "$masked" ] && [ -z "$root" ] && [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    # shellcheck disable=SC2086
    systemctl stop $masked 2> /dev/null || true
fi

# Kali: kali-motd (from /etc/profile.d/kali.sh) prints its developers' messages; this is its own
# switch for an admin to turn them off
if [ -x "$root/usr/bin/kali-motd" ] && [ ! -e "$root/etc/kali-motd/disable-all" ]; then
    mkdir -p "$root/etc/kali-motd"
    : > "$root/etc/kali-motd/disable-all"
    changed "wrote /etc/kali-motd/disable-all"
fi
