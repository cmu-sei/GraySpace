#!/bin/bash
# Adds the GHOSTS client to the GraySpace GHOSTS template (ghosts-lxc.pkr.hcl), after the Ubuntu
# LXC template's own provisioning (packer/ubuntu-lxc/scripts/provision.sh): unpacked where and as
# the ghosts-client role unpacks a client_url (ansible/roles/ghosts-client/tasks/linux.yml), so the
# role finds it and skips its download. Nothing here belongs to an instance: the role writes
# ApiRootUrl, the identity's format, the timeline and the unit, and starts the client. The client
# never runs in the build, so the image has no client ID.
set -euo pipefail
# Packer's Docker provisioner runs this with umask 0: files it writes would be world-writable
umask 022

dir=/opt/ghosts
program="$dir/publish/linux-x64/Ghosts.Client.Universal"
url="https://github.com/cmu-sei/GHOSTS/releases/download/${GHOSTS_CLIENT_VERSION}/ghosts-client-universal-linux-x64.zip"

curl -fsSL -o /tmp/client-release.zip "$url"
echo "${GHOSTS_CLIENT_SHA256}  /tmp/client-release.zip" | sha256sum -c -
install -d -m 0755 "$dir"
# The archive stays out of the image: the role would take one in $dir for a client_url's download
unzip -q /tmp/client-release.zip -d "$dir"

# The unit names the program where this release has it; another layout must fail here, not on a guest
if [ ! -f "$program" ] || [ ! -f "$(dirname "$program")/config/application.json" ]; then
    echo "GHOSTS ${GHOSTS_CLIENT_VERSION} has no $program or its config/application.json" >&2
    exit 1
fi
chmod 0755 "$program"
install -m 0644 /tmp/ghosts-client.service /etc/systemd/system/ghosts-client.service

# What the role reads to know the image has a client, and which
printf 'version=%s\nurl=%s\n' "$GHOSTS_CLIENT_VERSION" "$url" > /etc/grayspace/ghosts-client

rm -rf /tmp/*
