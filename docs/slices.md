# Enclaves

An **enclave** is a named, versioned addition to the simulated internet: enterprise sites with their
segments and hosts, internet hosts such as a news site, DNS names and certificates. GraySpace
builds an enclave at the edge of the core, as an **instance**, and tears it down again. It does this
from its own CLI and UI, or for its clients, Scenario Builder and GHOSTS, through the Terrain API
([API](api.md)).

!!! note "Enclaves were called slices"
    Contract 1.5 renamed slices to enclaves. The API serves `/api/v1/enclaves`, and `/api/v1/slices`
    stays as a deprecated alias until 2.0. The spec takes `kind: Enclave` or `kind: Slice` (one
    version either way). `task enclave:*` runs `task slice:*`. The rest of this page, the examples
    (`examples/slices/`) and the code still use the old word in places.

| Term | Meaning |
|---|---|
| Core | The simulated internet: ISPs, routers, links, core DNS, CAs. Fixed while slices run; changed only through core versions |
| Slice | A spec: what an exercise needs (`apiVersion: grayspace/v1`, `kind: Slice`). Versioned by content hash |
| Instance | A slice version built on Proxmox. Its ID is the slice's `prefix` (e.g. `mb`) |
| Overlay | Runtime changes made in the web UI or by a core preset, kept in `active_mutations.json`. Separate from instances |

The spec says *what* is needed; GraySpace decides *how*: which router, which addresses, vnets,
images and configuration.

## Quick start

```bash
task backend:venv                                    # once: the backend's Python (3.10-3.13)
task slice:validate SLICE=examples/slices/meridian-bank.yaml BASE=grayspace/2026.11   # no deployment needed
task slice:validate SLICE=examples/slices/meridian-bank.yaml   # against the deployed core
task slice:plan     SLICE=examples/slices/meridian-bank.yaml   # allocation preview + terraform plan
task slice:up       SLICE=examples/slices/meridian-bank.yaml   # build it (or resume a failed build)
task slice:status   SLICE=examples/slices/meridian-bank.yaml   # state and manifest
task slice:down     SLICE=examples/slices/meridian-bank.yaml   # tear it down
```

`PREFIX=mb2` runs a second copy of the same slice. The CLI runs the same code as the API's jobs,
takes the same node lock, and writes to the same data directory, so the UI and API see what it did.

The examples in `examples/slices/`:

| Example | Shows |
|---|---|
| `meridian-bank.yaml` | Two NAT sites, a published web server with a GrayTrust certificate, 45 GHOSTS clients in two pools |
| `information-environment.yaml` | Internet hosts: Pandora as a news site (TLS) and a company web site, and a reader site |
| `routed-campus.yaml` | A routed site with a public /24, dual-homed to Lumen and Arelion over eBGP |
| `windows-office.yaml` | A mail server, a Samba AD domain controller and file server, and a Windows GHOSTS client (needs a local Windows image) |
| `residential-customer.yaml` | A household behind a home router on Comcast, with a desktop in the browser (`grayspace-desktop`) |
| `kali-workstation.yaml` | A red team's Kali desktop behind a home router on MTS (`grayspace-kali-desktop`), with a login user of its own |
| `mixed-distros.yaml` | An office on Debian 13 and Rocky Linux 10: a domain controller VM with the site's DNS, file, mail and web containers, an intranet web server VM (SELinux enforcing) and an archive share |

## Placement

```
 core router lum-chi (Lumen)                    instance "mb"
 customer_net 209.151.130.0/24, vnet v332
   .1  lum-chi ─────────────┬──────────── .2  mb-hq-edge (WAN)  ── NAT ──┬─ hq-lan 192.168.0.0/24
   .20–.254 DHCP (core)     │                 .3  (published: web01)     └─ hq-dmz 192.168.20.0/24
                            │                                                  └─ mb-web01 192.168.20.10
                            └──────────── .4  ie-news (internet host)
```

| Kind | What GraySpace builds | Reachability |
|---|---|---|
| NAT site | An Alpine edge router with its WAN at a free static address on a core router's customer network, and one vnet per segment. The edge masquerades the segments | Outbound to the whole simulated internet; inbound only to published hosts |
| Published host | A site host given a second static address on the WAN; the edge does 1:1 NAT for it (also from inside the site) | From the internet at that address |
| Internet host | A host directly on a core router's customer network, gateway `.1` | From the internet, no NAT |
| Routed site (`routed: true`) | A public /24 from the first attachment's ISP block, split across the segments; the edge runs FRR with a private ASN and peers with each core router it attaches to | Every host is public |
| Dual-homed site | A routed site with `attach:` as a list: one WAN per core router | Fails over when a core link is cut |

NAT sites and internet hosts change no core resource: core routers already route their customer
networks, and a container joins a vnet by bridge name. Routed sites add a BGP neighbor to each
core router they attach to (below).

Only routers with a customer network can take attachments (105 of 134 in `grayspace/2026.11`).
Each has 18 static addresses (`.2`–`.19`), less what the core places there, shared by all
instances: a NAT site takes one, plus one per published host; an internet host takes one.
`GET /api/v1/attachment-points` lists the routers and their free addresses.

An enclave has at least one site (`NO_SITE` otherwise): its instance's vnets are its sites'
segments, and the instance's Terraform workspace can't be applied without one. Internet hosts are
added beside a site, not instead of one.

## The spec

```yaml
apiVersion: grayspace/v1
kind: Slice
slug: meridian-bank          # lowercase, digits, hyphens; not "base"
prefix: mb                   # hostname prefix and instance ID, ≤ 8 characters
description: …
owner: ghosts                # optional; the UI shows ghosts-owned slices read-only
sites:
  - name: hq
    attach: { isp: Lumen, location: Chicago }      # or { router: lum-chi }; a list dual-homes (routed only)
    routed: false
    segments:
      - name: hq-lan                               # cidr omitted: a /24 from the slice pool
      - name: hq-dmz
        cidr: 192.168.20.0/24                      # explicit private ranges are honored (NAT sites)
hosts:
  - name: web01
    segment: hq-dmz                                # or internet: { isp: …, location: … | router: … }
    image: grayspace-ubuntu-lxc
    roles: [web]
    publish: true
  - name: ws
    count: 40                                      # ws-01 … ws-40
    segment: hq-lan
    image: grayspace-ubuntu-lxc
    roles: [ghosts-client]
    size: { cores: 1, memory: 1024, disk: 8 }      # default: the image's size
    labels: { ghosts.pool: tellers }               # free-form, returned in the manifest
    crucible: true                                 # in the Player view by default (every copy)
    role_vars:                                     # this host's own values, over the enclave's (every copy)
      ghosts-client: { timeline: … }
    login: { user: teller, sudo: false }           # an account for the host's users (every copy); see Login users
  - name: news
    internet: { isp: Arelion, location: Ashburn }
    image: ghosts-pandora
    env: { MODE_TYPE: website, SITE_NAME: The Daily Chronicle }   # OCI images only
dns:
  domains:
    - { domain: meridian-bank.com, hosting_server: dns-cloudflare }
  records:
    - { name: www.meridian-bank.com, host: web01 }              # A: the host's public address
    - { name: meridian-bank.com, type: MX, data: "10 mail.meridian-bank.com." }
tls:
  - { host: web01, names: [www.meridian-bank.com], ca: ca-graytrust }
conditions:
  links: { "lum-chi:lum-ash": { latency_ms: 80, packet_loss_percent: 2 } }   # core links, while the instance lives
role_vars:
  ghosts-client: { client_url: …, api_url: …, api_host: … }
```

`role_vars` are the enclave's: every host with a role reads the same values. A host may have
`role_vars` of its own (contract 1.45), shaped the same: its value for a variable replaces the
enclave's for that host, and the role's other variables stay the enclave's. A value is replaced
whole (a host's `mail.users` is its list, not added to the enclave's), and a counted host gives
every copy the same. Some variables are one value for the enclave, since something beside the host
reads them (`per_host: false` in the role's metadata and in `GET /api/v1/roles`): `ghosts-client`'s
`api_url` and `api_host`, which make every client's management route and firewall rule, and
`ad-dc`'s `realm`, `domain` and `admin_password`. `examples/slices/mixed-distros.yaml` names its
two file servers' shares this way.

The JSON Schema is `openapi/grayspace-slice-v1.json`. Storing a spec that changes content makes a
new version (`sha256:…` of its content, defaults left out); instances pin a version.

### Login users

A host's `login` (contract 1.46) is an account for the people who use the host, beside the one
GraySpace configures it through (`root` on a container, `grayspace` on a VM, which stay as they
are):

```yaml
login:
  user: analyst             # lowercase letters, digits, - and _; at most 32 characters
  password: …               # optional, 5 to 128 characters; see below
  ssh_keys: [ssh-ed25519 AAAA… analyst@laptop]   # optional public keys, without options
  sudo: true                # optional, default false: sudo for everything, without a password
```

- Configure makes the account (`grayspace-host`'s `login.yml`) with a home and a shell, on Linux
  hosts of any family. On a Windows host or an OCI image `login` is the error
  `UNSUPPORTED_FEATURE`: Windows accounts aren't built yet. A counted host gives every copy the
  same account.
- **Password.** Without `password` the account takes the deployment's router password, as every
  other guest account does, and no secret is in the spec: the job passes it to Ansible in its
  environment, never in a file, and the guest sets it with `chpasswd` over stdin. A `password` in
  the spec is stored in the spec as written, in clear, and anyone who can read the enclave
  (`GET /api/v1/enclaves/{slug}`, the builder, an export) reads it: use one only for an account
  whose password the exercise hands out anyway. The server keeps spec files and the variables it
  writes for Ansible readable by itself alone (0600).
- **Keys.** The account accepts the core's SSH key, so the web console (Console on the host)
  opens as the login user instead of `root` or `grayspace`, and the `ssh_keys` given. The file
  is written whole at every configure.
- **sudo** is off unless `sudo: true`, which lets the account run anything as root without a
  password (as `grayspace` on VMs); configure installs `sudo` where the image lacks it.
- **Names.** `root`, `grayspace`, `administrator`, `user` (the desktop images' session account)
  and the usual system accounts (`daemon`, `www-data`, `sshd`, `postfix`, …) are refused when the
  spec is read (`INVALID_SPEC`); configure fails on any other account the guest already has below
  UID 1000. A mailbox of the host's `mail` role can't be the login user (`DUPLICATE_NAME`).
- **Desktops.** On a host whose image has the `desktop` feature (`grayspace-desktop`,
  `grayspace-kali-desktop`) the desktop is the login user's: configure names it in a drop-in for
  each of the image's units (the display, the session, VNC and websockify, which otherwise run as
  `user`) and restarts them, and its home has the desktop's settings and icons from the image's
  `/etc/skel`, as `user`'s has. `user` stays on the host, unused, with no password. The desktop's
  credential and proxy don't change.
- The check stage logs in as the account with the core's key and fails if it can't, or if a
  desktop's display and session aren't running as it.
- A spec is pinned by its instance, so an account changes with a new instance. A configure that
  runs again applies the password, keys and sudo as the spec has them; it never removes an account.

### Defaults and allocation

- Segments without a CIDR get /24s from `SLICE_POOL` (`192.168.0.0/16`), skipping every network the
  core uses and the management subnet (`MGMT_SUBNET`, `10.0.0.0/16`). Instances are isolated by NAT,
  so they may reuse private ranges; only public addresses are global.
- On a segment, `.1` is the edge and hosts are numbered from `.10`.
- `attach` by ISP and/or location picks the matching router with the most free static addresses.
- Hosts use the core resolver nearest their attachment router.
- Hostnames are `<prefix>-<name>`; edges are `<prefix>-<site>-edge`.
- Slice vnets are `<environment_id>s000` … `s999`, allocated across instances, never in the core's
  positional `v100…` sequence. `environment_id` must be at most 4 characters (Proxmox allows 8).
- Routed sites get the first free /24 in their ISP's `public_block` and a private ASN from 64512.

### Findings

Validation never changes the spec; it returns findings, with a `suggestion` where one fits (another
router, a free prefix, the expanded name of a counted host). An error blocks an instance; a
warning doesn't.

| Code | When |
|---|---|
| `INVALID_SPEC` | The spec doesn't parse (with the field path), or a field is ignored (warning) |
| `NO_SITE` | The enclave has no sites (contract 1.37) |
| `DUPLICATE_NAME` | A site, segment, host, hostname or domain is defined twice, or a host's login user is one of its `mail` role's mailboxes |
| `UNKNOWN_ROUTER` | No such router, ISP or location in the deployed core, or the router isn't at the ISP/location given |
| `NO_CUSTOMER_NET` | The router (or every router matching) has no customer network |
| `NO_STATIC_ADDRESSES` | Not enough free static addresses on the router, counting other instances |
| `CIDR_OVERLAP` | A segment overlaps a core network or another segment, or the pool is exhausted |
| `CIDR_OVERLAPS_MGMT` | A segment overlaps the management subnet (an error), or the pool does (a warning) |
| `INVALID_CIDR` | A NAT segment isn't RFC 1918 or is smaller than /28; a routed segment gives a CIDR |
| `SEGMENT_FULL` | More hosts than a segment holds |
| `UNKNOWN_SEGMENT`, `UNKNOWN_HOST`, `UNKNOWN_DOMAIN`, `UNKNOWN_LINK` | A reference to something the spec or core doesn't have |
| `UNKNOWN_IMAGE`, `UNKNOWN_ROLE` | Not in the catalog (`GET /api/v1/images`, `/roles`) |
| `INCOMPATIBLE_ROLE` | The role doesn't support the image's OS family or type (a role's `image_types`, e.g. `ad-dc` runs only on VMs); OCI images take no roles |
| `MISSING_ROLE_VAR` | A role's required `role_vars` entry is missing: every host with the role needs the enclave's value or its own. The path is the enclave's (`role_vars.<role>.<name>`) when no host has one, and the host's (`hosts[n].role_vars.<role>.<name>`) when others set their own. Also `ghosts-client`'s `client_url` while one of its hosts is on an image without the client built in (any but `grayspace-ghosts-lxc`) and has none of its own |
| `ENCLAVE_WIDE_ROLE_VAR` | A host's `role_vars` set a variable that is one value for the enclave (`per_host: false`): set it in the enclave's |
| `UNUSED_ROLE_VARS` | A host's `role_vars` name a role the host doesn't have (warning; they are ignored). A role that doesn't exist is `UNKNOWN_ROLE`, a warning here and in the enclave's `role_vars` |
| `UNSUPPORTED_FEATURE` | A feature this GraySpace doesn't build (see `slice_features` in `/capabilities`), dual-homing a NAT site, a certificate for an image that can't serve one, or a `login` on a Windows or OCI host |
| `HOSTNAME_TAKEN`, `PREFIX_TAKEN` | Used by the core or another live instance |
| `UNKNOWN_TLD`, `UNKNOWN_HOSTING_SERVER`, `UNKNOWN_CA` | Not in the deployed core |
| `DNS_NAME_TAKEN` | The domain or name belongs to another instance or the overlay |
| `UNREACHABLE_RECORD` | A record points at a host with only a private address, or a certificate names something no record of the enclave resolves: a name without a record (a wildcard record covers the names under it, and a wildcard name is covered by any record under its domain), or the domain itself without a record of its own (warning; `suggestion` is a name the enclave has) |
| `LINK_OWNED` | The link has conditions from another instance or the overlay |
| `CAPACITY` | The node lacks the memory or storage (errors), or CPUs are oversubscribed or Proxmox is unreachable (warnings) |
| `GHOSTS_API_NOT_ALLOWED` | With the management firewall on, the `ghosts-client` hosts' GHOSTS API isn't one the Proxmox connection lists in `ghosts_api` (warning): they get no rule to it |

## Images and roles

The image catalog is `images/images.csv`, separate from core versions; sites add **local images**
(`POST /api/v1/images`), such as Windows templates built with `packer/windows/` and registered as
`template:<vmid>`. Each image a live instance uses is downloaded once, by `terraform/images/`,
however many instances use it; images no live instance uses are removed after a destroy. GraySpace's
own images (`grayspace-*`, built in `packer/`) are uploaded instead when `TF_VAR_alpine_image_transfer`
is `upload`: the machine running Terraform fetches them, as the core then does its Alpine image, for
a server the node may not reach. By default (`download`) the node downloads them from their GitHub
release like any other image.

`grayspace-desktop` (`packer/desktop-lxc/`) is a desktop in the browser: Fluxbox with desktop icons
and a panel for Firefox, a terminal, a text editor and a file manager, plus the usual admin and
network tools, for the user `user` (passwordless sudo). The web UI's desktop proxy reaches it over
management (websockify on 6080): hosts made from an image with the `desktop` feature have a
**Desktop** button in the Enclaves page, for anyone with operate access. Configure locks each
desktop to its own credential, which only the proxy sends: an HMAC of the instance and hostname
under the deployment's key (`desktop.key` in its data directory, made on first use; replacing it
changes every password at the next configure). The browser never sees it, and the check stage
fails if a desktop answers without it. Desktops made before this keep answering anyone until
their instance is created again. The session is `user`'s, or the host's login user's when the spec
gives it one (Login users).

`grayspace-ubuntu-lxc` (`packer/ubuntu-lxc/`) is the container for Ubuntu hosts: Proxmox's Ubuntu
24.04 template with the packages of the roles that run in a container (`dns`, `file`, `mail`, `web`,
`ghosts-client`) and their services off, so configuring needs no package index download either. It
replaced Proxmox's stock `ubuntu-22.04-lxc`, which the catalog no longer has.

`grayspace-ghosts-lxc` (`packer/ghosts-lxc/`) is that container with the GHOSTS client built in:
the Universal client of a GHOSTS release (9.9.2, pinned with its checksum in `ansible/versions.yml`;
the image's version, `24.04-9.9.2-1`, carries it), unpacked in `/opt/ghosts` where the
`ghosts-client` role unpacks a `client_url`. Its hosts need no `client_url` and download nothing:
the role finds the client (`/etc/grayspace/ghosts-client` says which), writes its configuration and
starts it. Nothing of an instance is in the image: no API address, and no client ID, since the
client never runs in the build. The image has the `ghosts-client` feature, which is what the plan
reads; a host with the role on any other image still needs `client_url` (`MISSING_ROLE_VAR`), and
the builder says so, naming the image.

`grayspace-ubuntu-vm` (`packer/ubuntu-vm/`) is the VM for hosts whose roles need one (`ad-dc`), or
any Ubuntu server host: Ubuntu 24.04 with the QEMU guest agent (stock cloud images lack it, and
Terraform waits for the agent to report the VM's addresses), cloud-init for Proxmox's drive, and the
packages of the host roles (`ad-dc`, `dns`, `file`, `mail`, `web`, `ghosts-client`) with their
services off. Each role turns on its own and skips its install when the image has every package
(`grayspace-host`'s `packages.yml`), so configuring needs no package index download. systemd-resolved
runs without its stub listener, which would hold port 53 against Samba's DNS. It replaced the stock
Ubuntu cloud image (`ubuntu-24.04-vm`), which the catalog no longer has: every shipped Linux image is
now GraySpace's own, and a site that wants another adds it as a local image.

`grayspace-debian-lxc` (`packer/debian-lxc/`) and `grayspace-debian-vm` (`packer/debian-vm/`) are
the same pair for Debian 13 (trixie) hosts: Proxmox's Debian 13 template and Debian's generic cloud
image, with the same roles' packages, the QEMU guest agent in the VM and its services off. Proxmox
sets up a Debian container's network with ifupdown and dhclient, rewriting `/etc/network/interfaces`
at every start, so configure keeps management's lease from setting the default route and resolver
with dhclient hooks instead (`grayspace-host`'s `mgmt_dhcp.yml`, one way per network stack); the VM
uses systemd-networkd as Ubuntu's does. Debian 13 has Dovecot 2.4, whose settings the `mail` role
writes in its new names.

`grayspace-rocky-lxc` (`packer/rocky-lxc/`) and `grayspace-rocky-vm` (`packer/rocky-vm/`) are Rocky
Linux 10, for RHEL-family hosts: Proxmox's Rocky 10 template (with sshd, which it lacks) and Rocky's
GenericCloud image (SELinux enforcing), with the packages of the roles that support Rocky (`dns`,
`file`, `mail`, `web`, `ghosts-client`; not `ad-dc`, since Rocky's Samba has no domain controller).
Roles name Debian packages, and `grayspace-host` installs Rocky's names for them with dnf. Rocky 10
is built for x86-64-v3, so Rocky VMs get that CPU type (others keep `x86-64-v2-AES`) and the Proxmox
nodes need AVX2. NetworkManager runs their network, from keyfiles Proxmox rewrites at every container
start, so configure keeps management's lease from setting the default route and resolver with a
dispatcher script and `dns=none`. Both images are built in a Rocky VM (`packer/qemu-builder/`), not
with Docker: Rocky's binaries don't run on a build machine without AVX2.

`grayspace-kali-desktop` (`packer/kali-desktop-lxc/`) is an attacker workstation: Kali's container
image (the last release, by digest) with systemd, sshd and ifupdown, Kali's command line tools
(`kali-linux-headless`, without its recommends: Metasploit, nmap, Hydra, John, sqlmap, Impacket,
NetExec and the rest), Burp Suite and Wireshark, on the same desktop as `grayspace-desktop` (its
files, with Kali's Firefox ESR) and with the same credential. Its OS family is `kali`, which only
`ghosts-client` supports: the server roles stay off it. Proxmox sets it up as a Debian container.
The tools' services (PostgreSQL for Metasploit, INetSim) are off until the user starts them. The
image is large (about 7 GB installed, without documentation or translations beyond English): it
asks for a 24 GB disk and 4 GB of memory.

Every GraySpace image records what it is in `/etc/grayspace/image` (`name=` and `version=`) and has
one login message, the static `/etc/motd`: GraySpace and the image. Guests have no route to the
real internet, so what a distribution runs or fetches for its own message is removed (Ubuntu's
`update-motd.d` scripts, whose release check showed "Failed to connect to
https://changelogs.ubuntu.com/meta-release-lts" at every login, its news timer, Ubuntu Pro's news
and ESM services and `/etc/legal`; Debian's and Kali's `10-uname`, and Kali's `kali-motd`), in a way
package upgrades don't undo. Configure writes `/etc/motd` again with what the guest is (the
deployment, the enclave and instance, the hostname, its site, roles, addresses and DNS names) and
removes the same parts, so guests made from images built before this are fixed by configuring them
again. Image builds and configure run one script for it,
`ansible/roles/grayspace-host/files/motd.sh`. Windows hosts have no such message.

Roles are Ansible roles with a `meta/grayspace.yml` describing them, the OS families they support,
the image types they run on when not every type (`image_types`: `ad-dc` needs a VM) and the `role_vars` they read
(each with a description, whether it is required, its default, and `per_host: false` when hosts can't set their own):

| Role | OS families | Does |
|---|---|---|
| `web` | ubuntu, debian, rocky | nginx with a placeholder page; HTTPS when the host has a certificate |
| `ghosts-client` | ubuntu, debian, rocky, kali, windows | Uses the GHOSTS client the image has (`grayspace-ghosts-lxc`), or downloads it from `client_url` (needed for hosts on any other image; a host on `grayspace-ghosts-lxc` keeps the image's client either way). Writes `application.json` with `ApiRootUrl` = `api_url` and `Id.Format: hostname`, runs it as a service. `api_host` stays reachable over management. With the management firewall on, only a GHOSTS API the Proxmox connection lists in `ghosts_api` is reachable |
| `mail` | ubuntu, debian, rocky | Postfix and Dovecot for `domain` (default the slice's first domain), mailboxes from `users` |
| `dns` | ubuntu, debian, rocky | Authoritative for `<prefix>.internal` (every host of the site), forwarding to the host's resolver: BIND, or Samba's DNS on a host that also has `ad-dc` (both need port 53) |
| `file` | ubuntu, debian, rocky | A Samba share (`share_name`, `guest_ok`) |
| `ad-dc` | ubuntu, debian | A Samba AD domain controller (`realm`, `domain`, `admin_password`); needs a VM image. The other hosts of its site use it as their resolver (the first DC, if several), and it forwards to the core resolver; it serves and registers only its simulated address |

GraySpace also applies internal roles: `grayspace-host` on every managed guest (no management
default route, the simulated route and resolver, the GraySpace CA roots, certificates at
`/etc/ssl/grayspace/host.{crt,key}`, the login message), `edge-nat` on NAT edges and `edge-bgp` on
routed edges.
OCI images (Pandora) take their settings through `env` at creation and have no management NIC;
images with the `tls-kestrel` feature serve their certificate over HTTPS on 443 (and HTTP on 80).

## Jobs

Everything that builds or tears down runs as a job; the API returns the job, and
`GET /api/v1/jobs/{id}` and `/log` follow it. Jobs run one at a time and hold the **node lock**
(`terraform/.grayspace.lock`, or `GRAYSPACE_LOCK_FILE`), which `task apply`, `task destroy` and
`task configure` take too. With several deployments on one Proxmox cluster, they all share one lock,
so jobs run one at a time across the cluster ([Deployments](deployments.md)).

**Create** stages, each idempotent and recorded when done, so a retry resumes where it failed:

| Stage | Does |
|---|---|
| validate | The pinned spec against the deployed core, other instances and capacity |
| allocate | Addresses, vnets, hostnames, prefixes and ASNs, persisted in the instance |
| render | Issues certificates from the core CAs (OCI hosts take theirs at creation), writes `terraform/slice/instances/<id>.tfvars.json` and the images input |
| apply | `terraform/images/`, then the instance in workspace `<id>` of `terraform/slice/`, each until `terraform plan -detailed-exitcode` exits 0 (6 attempts) |
| wait | SSH on every managed guest's management address |
| configure | Routed sites: BGP neighbors on their core routers (`slice-attach.yml`). Then `ansible-playbook -i inventory/proxy.ini -i slice-inventory/<id>.ini slice.yml`: packages come over management, through the guests' proxy when there is one (`TF_VAR_proxy`, or the Proxmox connection's; the GHOSTS API stays direct), and are skipped when the image has them |
| dns | Domains (delegated from the core's TLD) and records on the core's hosting servers |
| conditions | The spec's link conditions |
| check | Each edge reaches its core router; one host per site resolves a name in the core, reaches an internet host and fetches each certificate's name over HTTPS; each public address answers from its core router; each desktop refuses a client without its credential and accepts the proxy's |
| ready | The manifest |

**Destroy** works from any state: revoke certificates, delete records and domains, release link
conditions, remove BGP attachments, `terraform destroy`, delete the workspace, remove unused images,
free the allocations. Its first `terraform destroy` doesn't refresh (a refresh waits up to the guest
agent's 15 minutes on a VM without one), and retries do. **Plan** shows the allocation, `terraform plan` from a scratch workspace,
and the capacity needed, without allocating anything.

Instance states: `pending → provisioning → configuring → ready`, plus `failed`, `destroying`,
`destroyed`. Job states: `queued → running → succeeded | failed | cancelled`. Cancel interrupts the
running command within a few seconds (Terraform gets SIGINT, so it saves its state and releases its
lock), or stops the job at the next stage boundary; `POST /jobs/{id}/retry` runs a failed or cancelled job again.

Jobs run where a GraySpace checkout, its Terraform state and its environment file are: the
GraySpace container (each deployment's work tree) or a devcontainer. Without them `/capabilities`
reports `jobs: false`; slices can still be stored and validated there.

## The manifest

`GET /api/v1/instances/{id}`: sites (router, ISP, location, WAN address, segments, and the edge
router as a guest in `edge_host`: Proxmox status, management address, image), hosts
(hostname, address, public address, management address, DNS names, roles, labels, Proxmox status),
DNS records and certificates. GHOSTS pre-registers machines from `hosts`.

## Runtime actions

`POST /api/v1/instances/{id}/actions` on a ready instance:

| Action | Target | Params |
|---|---|---|
| `link.condition`, `link.clear` | A core link ID (`r1:r2`) | `latency_ms`, `jitter_ms`, `packet_loss_percent`, `bandwidth_mbps` |
| `link.down`, `link.up` | A core link ID | |
| `dns.record.set`, `dns.record.delete` | | `name` (in the instance's domains), `type`, `host` or `data`, `ttl` |
| `host.start`, `host.stop` | A host of the instance | |

What an action changes belongs to the instance: quick reset and "revert to core" leave it alone,
and destroying the instance undoes it. A core link takes conditions from one owner at a time, the
overlay or one instance (`LINK_OWNED`); the overlay's link-traffic routes refuse links an instance
holds.

## The map layer and events

`GET /api/v1/map` is the map as GeoJSON (RFC 7946): routers (positions fanned out per city), links
(great-circle LineStrings split at the 180° meridian), and slice sites, internet hosts and their
attachment lines, each with a stable `id`, a `kind`, colors and state (sites and internet hosts
also with their instance and its enclave's `slug`). The web UI draws it;
GHOSTS draws the same layer on its own map. `?instance=` limits the slice features.

`/api/v1/events` is a websocket (token in the `Authorization` header or `?token=`) of
`feature.update` messages keyed by feature id, `guest.update` when a core router's, client's or
core service's Proxmox status changes, and `job.update`, `instance.update` and `action.applied`. The schema is `openapi/grayspace-events-v1.json`.

## API

The Terrain API contract is `openapi/grayspace-v1.json`. Every contract route needs the bearer
token `GRAYSPACE_API_TOKEN`, as does every write route of the web UI and its console and desktop
sessions; without a configured token they return 503. Browsers may call the API only from
`GRAYSPACE_CORS_ORIGINS`.

| Route | |
|---|---|
| `GET /core`, `/core/versions`, `/core/versions/{name}` | The deployed version and its health (`not_deployed` when nothing is); shipped versions and their topology snapshots |
| `GET /core/preflight?version=&scope=` | Whether the site can deploy: settings, Proxmox API and node, storages and their content types, bridges (node or SDN vnet), SDN, SSH to the host, capacity, live instances a version change would break, and, with Crucible on, a Keycloak token and the Player API |
| `POST /core/deploy {version, scope, configure, mgmt_gateway}` | A job: preflight, parse, guards, Terraform until converged, Ansible, refresh, then a wait for routers and BGP. Re-running it changes nothing |
| `POST /core/configure`, `DELETE /core?destroy_instances=` | Jobs: Ansible again; destroy the core (refused while instances are live, unless their destroy jobs are queued first) |
| `GET /core/inventory` | What the deployment built: ISPs; routers with interfaces and addresses; links with both ends' addresses and state; clients and core services (DNS servers, CAs) with addresses; Proxmox status throughout |
| `GET /core/dns` | Every zone the simulated DNS serves with its records (all but the SOA), and the resolvers. Each zone and record has an `origin`: `base`, `overlay` (web UI or core preset) or `instance` |
| `GET /capabilities`, `/attachment-points` | What a slice can use: images, roles, `slice_features`, `jobs` (slice jobs) and `core_jobs`, management subnet, slice pool, DNS, CAs, ISPs, capacity (CPU, memory, storage); routers with free static addresses |
| `GET /enclaves`, `GET/PUT/DELETE /enclaves/{slug}` | Stored enclaves and versions. `PUT` returns the version and findings. Also at the deprecated `/slices` |
| `POST /enclaves/{slug}/validate`, `/plan` | Findings, with a preview of the sites and hosts an instance would get (planned, nothing is held); a plan job. `?core_only=true` checks against the core alone, without what live instances hold or capacity |
| `POST /instances`, `GET /instances`, `GET/DELETE /instances/{id}` | Create (a job), list, manifest, destroy (a job) |
| `POST /instances/{id}/actions` | Runtime actions |
| `GET /jobs`, `/jobs/{id}`, `/jobs/{id}/log`; `POST /jobs/{id}/cancel`, `/retry` | Progress, streamed log, cancel, retry |
| `GET/POST /images`, `DELETE /images/{name}`, `GET /roles` | The catalog and local images |
| `GET /ca/bundle` | The core CAs' root certificates (PEM) |
| `GET /map` | The map layer |

### Published enclaves

An enclave's spec lives in its deployment's store. The server also keeps a library of **published**
enclaves that every deployment can add ([Deployments, The enclave library](deployments.md#the-enclave-library);
`/api/v1/library/enclaves`, at the server's root, not under a deployment):

- **Publish** one of a deployment's stored enclaves (the builder's Enclaves step, Publish…; builders
  and admins). It must have no errors on that deployment's core, which is recorded with the
  version: on another core the same spec may get `UNKNOWN_*` findings. Everyone who signs in can read
  a published spec, so the form first lists the role variables and container environment variables
  that look like secrets or addresses of the site.
- **Add** a published version to a deployment (the Published list in the same step, which checks it
  against this deployment's core first). The server copies the spec into the deployment's store and
  the draft pins the copy's version, so nothing else changes: instances are built from the store
  as before, and later versions or unpublishing never reach a deployment. The enclave's `library`
  (`GET /enclaves`) says which published enclave and version it is a copy of; that is kept beside
  the spec, whose hash it doesn't change.
- A copy is read-only in the builder. **Customize** makes an enclave of the deployment's own from it
  under a new slug; a newer published version is offered as it appears and goes on top of the copy.
- When the deployment already has the slug for something else, the copy is stored under another.
  The slug is part of the spec, so that copy's version (hash) differs from the published one.

The examples in `examples/slices/` aren't published by default.

## Living alongside the core

- **Node lock.** `task apply`, `task destroy`, `task configure` and slice jobs take one flock, so
  they never run at once. SDN applies are cluster-wide: an apply from any state also applies the
  others' pending SDN changes.
- **Core guard.** `task apply` and `task destroy` run `scripts/check_slice_attachments.py` under the
  lock: destroy is refused while any instance exists, and apply is refused if a router an instance
  uses would lose its customer network or change its vnet, if a core address would collide with an
  instance's address, or if the core would use a routed site's prefix. Destroy the instances first.
- **Ownership.** Terraform owns everything it sets on slice guests. Runtime actions use only what
  Terraform doesn't model (tc, interface state, DNS records, start and stop). Moving a slice host
  is a spec change.
- **The overlay is separate.** Slice DNS, certificates and link conditions live in the instance
  records, not `active_mutations.json`.
- **TLD delegations** live in `/var/bind/delegations.<tld>`, included by each TLD zone, so domains
  created at runtime survive `task configure`.
- **Routed attachments** are merged into the core routers' BGP neighbors by the dynamic inventory,
  so `task configure` keeps them. `task configure` re-applies the core's own tc latency on router
  links, which clears slice link conditions; re-apply them with actions.
- **Core version switches** need the instances destroyed first; the guard enforces it.
- **Crucible.** `crucible: true` on a host (every copy of a counted host) or a site (its edge router)
  is a hint: in a deployment with a Player view, it puts the guest in the view's default team unless
  the deployment's Player view step assigns it otherwise ([deployments.md, The Player view](deployments.md#the-player-view)).
  `/capabilities` reports `crucible` when the deployment has a view; without one, marks give a
  `CRUCIBLE_OFF` warning. An adopted tree whose core Terraform module still makes the view
  (`TF_VAR_configure_crucible=true`) registers marked guests in its team as before
  (`terraform/slice/crucible.tf`), and destroying the instance removes them without a refresh, since
  the Crucible provider's refresh can panic.

## Settings

| Setting | Default | |
|---|---|---|
| `GRAYSPACE_API_TOKEN` | — | Required for the API; `scripts/setup-env.sh` generates one |
| `GRAYSPACE_CORS_ORIGINS` | — | Other browser origins allowed, comma-separated |
| `DATA_PATH` | `<tfvars dir>/grayspace-data` | Slices, instances, jobs, local images. In a checkout, `terraform/grayspace-data` (the guard and dynamic inventory read it there; `GRAYSPACE_DATA_PATH` overrides theirs) |
| `CODEBASE_PATH` | `/workspaces` | The checkout jobs run Terraform and Ansible from |
| `ENVIRONMENT_FILE` | `.environment`, then `environment`, in the checkout | The `TF_VAR_*` and `PROXMOX_VE_*` settings jobs use |
| `SLICE_POOL`, `MGMT_SUBNET` | `192.168.0.0/16`, `10.0.0.0/16` | |
| `SLICE_MGMT_GATEWAY`, `SLICE_MGMT_RESOLVER` | — | For guests whose DHCP lease doesn't show the management gateway or DNS |
| `SLICE_APPLY_ATTEMPTS`, `SLICE_SSH_TIMEOUT` | 6, 600 s | |
| `TERRAFORM_APPLY_PARALLELISM`, `TERRAFORM_PLAN_PARALLELISM` | 10, 30 | Terraform's `-parallelism` for applies and destroys, and for plans. A Proxmox connection's own values (Admin > Platform) override them |
| `SLICE_CERTIFICATE_VALIDITY` | `720h` | Up to the CAs' maximum, which `task configure` sets to 2160h |

## Verifying on a deployment

These need a Proxmox deployment. The first deployment (2026-10-16) ran step 1, and everything
passed except the Pandora host's HTTPS check. Steps 2 and 3 haven't been run:

1. `task slice:up SLICE=examples/slices/information-environment.yaml`; the job's check stage
   proves a reader browses `https://www.dailychronicle.com` and that `198.41.0.2` answers from
   `are-ash`. Then `task slice:down …` and `task plan` reports no changes.
2. `task slice:up SLICE=examples/slices/routed-campus.yaml`. On `rc-campus-edge`, take the WAN to
   `lum-chi` down (`ip link set eth0 down`) and confirm `rc-www` still answers from a core router
   (through `are-chi`). Run `task configure` and check that `vtysh -c "show bgp summary"` on
   `lum-chi` still lists `209.151.130.2`.
3. Register a Windows template and run `examples/slices/windows-office.yaml`.
