#!/bin/bash
# Provisions the GraySpace Kali desktop template (kali-desktop-lxc.pkr.hcl), inside Kali's container
# image. The file provisioners put the GraySpace desktop's files in /tmp/files (packer/desktop-lxc)
# and Kali's own in /tmp/kali. No systemd runs here: units are enabled and disabled, not started.
set -euo pipefail
# Packer's Docker provisioner runs this with umask 0: files it writes would be world-writable
umask 022
export DEBIAN_FRONTEND=noninteractive

# Packages' maintainer scripts start nothing in the build
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod 0755 /usr/sbin/policy-rc.d

# Kali's tools ask whether unprivileged users may capture (Wireshark) and so on: the defaults
debconf-set-selections <<'SEL'
wireshark-common wireshark-common/install-setuid boolean false
kismet-capture-common kismet-capture-common/install-setuid boolean false
macchanger macchanger/automatically_run boolean false
SEL

# Kali's CDN, not http.kali.org: that redirects each download to a mirror, some of which a site's
# proxy refuses
sed -i 's#http://http\.kali\.org/kali#http://kali.download/kali#' /etc/apt/sources.list.d/*.sources /etc/apt/sources.list 2>/dev/null || true
grep -rq 'kali.download' /etc/apt/sources.list.d/ /etc/apt/sources.list 2>/dev/null
echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries

# GitHub release assets must be under 2 GiB (the post-processor checks): no documentation beyond
# copyrights, and no translations but English, here and in what the user installs later. Man pages stay
cat > /etc/dpkg/dpkg.cfg.d/90-grayspace <<'EOF'
# Written by GraySpace (packer/kali-desktop-lxc): keeps the image under GitHub's 2 GiB asset limit
path-exclude=/usr/share/doc/*
path-include=/usr/share/doc/*/copyright
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/en*
path-include=/usr/share/locale/locale.alias
EOF

apt-get update
apt-get -y dist-upgrade
# A bootable container, as Proxmox sets it up: systemd as init, sshd for root with Terraform's key,
# and ifupdown2 with dhclient (Proxmox's Debian setup, which Kali gets, writes /etc/network/interfaces)
apt-get install -y --no-install-recommends \
    systemd systemd-sysv dbus openssh-server ifupdown2 isc-dhcp-client \
    python3 python3-apt sudo locales ca-certificates curl wget \
    iproute2 iputils-ping traceroute mtr-tiny bind9-dnsutils tcpdump netcat-openbsd nmap whois \
    net-tools openssh-client htop lsof psmisc procps less man-db \
    vim nano tmux zip unzip rsync jq tree file git bash-completion openssl
# The tools: kali-linux-headless's are its dependencies (its recommends and theirs add libraries,
# 3 GB of them, not tools; its own are a few Python modules), plus the desktop's own
apt-get install -y --no-install-recommends \
    kali-linux-headless python3-requests gss-ntlmssp netbase \
    burpsuite wireshark
# The GraySpace desktop (packer/desktop-lxc), with Kali's Firefox ESR
apt-get install -y --no-install-recommends \
    xvfb x11vnc websockify dbus-x11 \
    fluxbox tint2 pcmanfm lxterminal mousepad firefox-esr \
    xdg-utils p11-kit-modules adwaita-icon-theme fonts-dejavu fonts-liberation

# Every service the tools bring stays off (postgresql for Metasploit, inetsim, and so on): the
# user starts what an exercise needs. sshd and the desktop's stay on
for unit in $(systemctl list-unit-files --state=enabled --type=service --no-legend | awk '{print $1}'); do
    case "$unit" in
        ssh.service|systemd-*|getty@.service|networking.service|dbus*|e2scrub*|cron.service|rsyslog.service) ;;
        *) systemctl disable "$unit" ;;
    esac
done
# Nothing upgrades or refreshes on its own (enclave hosts reach the real internet only while a job runs)
systemctl disable apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true

sed -i 's/^# *\(en_US.UTF-8 UTF-8\)/\1/' /etc/locale.gen
locale-gen
update-locale LANG=en_US.UTF-8

# The desktop's settings go to the user's home from /etc/skel; Kali's browser is Firefox ESR,
# which reads its policies from /etc/firefox-esr
cp -a /tmp/files/etc/systemd/system/. /etc/systemd/system/
install -d /etc/firefox/policies /etc/firefox-esr/policies
install -m 0644 /tmp/files/etc/firefox/policies/policies.json /etc/firefox/policies/policies.json
install -m 0644 /tmp/files/etc/firefox/policies/policies.json /etc/firefox-esr/policies/policies.json
cp -a /tmp/files/etc/skel/. /etc/skel/
cp -a /tmp/kali/usr/. /usr/
sed -i 's/\bfirefox\.desktop/firefox-esr.desktop/' /etc/skel/.config/tint2/tint2rc /etc/skel/.config/mimeapps.list
sed -i 's/{firefox}/{firefox-esr}/' /etc/skel/.fluxbox/menu
sed -i 's/^\(  \[exec\] (Files) {pcmanfm}\)$/\1\n  [separator]\n  [exec] (Burp Suite) {burpsuite}\n  [exec] (Wireshark) {wireshark}/' /etc/skel/.fluxbox/menu
install -m 0440 /tmp/files/etc/sudoers.d/user /etc/sudoers.d/user
# Fluxbox's default key bindings, and Ctrl+Alt+T for a terminal
install -d /etc/skel/.fluxbox
{ cat /etc/X11/fluxbox/keys; printf '\n# GraySpace\nControl Mod1 t :Exec lxterminal\n'; } > /etc/skel/.fluxbox/keys

# Desktop icons: the applications' own launchers under plain names (pcmanfm runs them without
# asking, libfm.conf quick_exec)
install -d /etc/skel/Desktop
while read -r app name; do
    sed -e '/^Name\[/d' -e "0,/^Name=.*/s//Name=${name}/" "/usr/share/applications/${app}.desktop" > "/etc/skel/Desktop/${app}.desktop"
    chmod 0755 "/etc/skel/Desktop/${app}.desktop"
done <<'EOF'
firefox-esr Firefox
lxterminal Terminal
org.xfce.mousepad Text Editor
pcmanfm Files
burpsuite Burp Suite
org.wireshark.Wireshark Wireshark
EOF

# The desktop user, with Kali's usual groups for capture and the like; no password (sudo needs
# none, and SSH is root's, with Terraform's key)
useradd --create-home --shell /bin/bash --groups sudo user
for group in wireshark kaboxer; do
    if getent group "$group" > /dev/null; then usermod -aG "$group" user; fi
done

systemctl enable ssh.service xvfb.service fluxbox.service x11vnc.service websockify.service

# What the image is, and the login message (the file provisioner put the script in /tmp)
sh /tmp/motd.sh grayspace-kali-desktop "$IMAGE_VERSION"

# Proxmox makes each container's host keys and machine ID
rm -f /etc/ssh/ssh_host_* /etc/machine-id /var/lib/dbus/machine-id
: > /etc/machine-id

rm -f /usr/sbin/policy-rc.d /etc/apt/apt.conf.d/80-retries
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/files /tmp/kali /tmp/* /var/tmp/* /root/.cache /root/.bash_history
# Python's bytecode (325 MB): Python compiles what it runs, in memory where it can't write
find / -xdev -type d -name __pycache__ -prune -exec rm -rf {} +
# -c: no O_CREAT, which fs.protected_regular refuses even to root in a sticky directory (/var/log/postgresql)
find /var/log -type f -exec truncate -c -s 0 {} +
