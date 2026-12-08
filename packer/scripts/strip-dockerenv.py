"""Copies a `docker export` tar stream from stdin to stdout without Docker's /.dockerenv.

The LXC templates' post-processors pipe their export through this before zstd. GNU tar's in-place
`tar --delete` duplicated a record's worth of data into a large export (the Kali desktop's), which
left a header mid-file. A streaming copy rewrites every header instead. Entries keep their PAX
headers, so extended attributes (security.capability, which Proxmox restores) survive.
"""

import sys
import tarfile

with (
    tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as source,
    tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as target,
):
    for member in source:
        if member.name.removeprefix("./") == ".dockerenv":
            continue
        target.addfile(member, source.extractfile(member) if member.isreg() else None)
