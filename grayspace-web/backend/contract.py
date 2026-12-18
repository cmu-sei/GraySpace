"""The Terrain API contract: the /api/v1 routes GHOSTS builds against.

The full app (main.py) serves these alongside routes private to the web UI. The contract spec,
openapi/grayspace-v1.json at the repository root, is generated from these routers alone, so a
change to a UI route never changes the contract. Next to it:

- openapi/grayspace-enclave-v1.json: JSON Schema of the enclave spec, and the same schema as
  openapi/grayspace-slice-v1.json, its name before contract 1.5 (deprecated)
- openapi/grayspace-events-v1.json: JSON Schema of /api/v1/events messages, which OpenAPI can't
  describe because it is a websocket
- openapi/grayspace-deployments-events-v1.json: the same for /api/v1/deployments/events

Since 1.6 one GraySpace runs several deployments (docs/deployments.md). Every route but the
control plane's is a deployment's, under its base URL /deployments/{deployment}; the spec says so
with servers. The control plane serves /api/v1/deployments (control/api.py) and, since 1.7,
sign-in, users, the audit log and nodes (control/accounts.py); since 1.9, the platform's Proxmox and
Crucible connections (control/platform_api.py); since 1.30, signing in at Keycloak; since 1.47, the
library of published enclaves (control/library_api.py).

Regenerate them after changing a contract route or model:

    cd grayspace-web/backend && python contract.py
"""
import json
import os
from pathlib import Path

# Importing the routers loads settings. The spec doesn't depend on their values, so supply
# placeholders for the required ones; a real .env or environment still takes precedence.
for _key in ("ENVIRONMENT_ID", "PROMETHEUS_URL", "PROXMOX_API_HOST", "PROXMOX_NODE"):
    os.environ.setdefault(_key, "unused")

from fastapi import FastAPI  # noqa: E402
from pydantic import TypeAdapter  # noqa: E402

from control import accounts, library_api, platform_api  # noqa: E402
from control import api as deployments  # noqa: E402
from control.models import DeploymentEvent  # noqa: E402
from models.events import Event  # noqa: E402
from models.slices import SliceSpec  # noqa: E402
from routers import base, ca_bundle, capabilities, images, instances, jobs, player, rollout, slices  # noqa: E402
from routers import map as map_router  # noqa: E402

OPENAPI = Path(__file__).resolve().parents[2] / "openapi"
SPEC = OPENAPI / "grayspace-v1.json"
ENCLAVE_SCHEMA = OPENAPI / "grayspace-enclave-v1.json"
# The same schema under its 1.4 name, for clients that pinned it; removed in 2.0
SLICE_SCHEMA = OPENAPI / "grayspace-slice-v1.json"
EVENTS_SCHEMA = OPENAPI / "grayspace-events-v1.json"
DEPLOYMENT_EVENTS_SCHEMA = OPENAPI / "grayspace-deployments-events-v1.json"

ROUTERS = [base.router, base.legacy_router, rollout.router, player.router, capabilities.router, slices.router, slices.legacy_router, instances.router, jobs.router, images.router,
           map_router.router, ca_bundle.router, deployments.router, accounts.auth_router, accounts.me_router, accounts.users_router,
           accounts.admin_router, platform_api.router, library_api.router]
# The control plane's own routes, at the server's root rather than under a deployment
ROOT_PREFIXES = ("/api/v1/deployments", "/api/v1/auth", "/api/v1/me", "/api/v1/users", "/api/v1/audit", "/api/v1/nodes", "/api/v1/directory",
                 "/api/v1/platform", "/api/v1/library")
SERVERS = [
    {"url": "/deployments/{deployment}", "description": "A deployment (GET /api/v1/deployments lists them)",
     "variables": {"deployment": {"default": "abc", "description": "The deployment's ID (its environment_id)"}}},
    {"url": "/", "description": "The default deployment. Deprecated: name the deployment"},
]


DESCRIPTION = """What the simulated internet offers and how it is doing, and the enclaves built at its edge: the
deployed core version, its inventory (routers, links and core services with their addresses and status)
and DNS (every zone and record), shipped versions and their snapshots, capabilities, attachment points, enclaves,
instances and their manifests, jobs, images and roles, the CA bundle and the map layer. The core itself is deployed,
configured and destroyed through the API too.

One GraySpace runs several deployments, each a core and the enclaves on it. `GET /api/v1/deployments` lists them;
every other route is a deployment's, under its base URL `/deployments/{deployment}` (so the core is
`/deployments/abc/api/v1/core`). Without the prefix, a route reaches the default deployment: that alias is
deprecated. A client such as GHOSTS takes the deployment's base URL as its GraySpace address.

Every route needs a bearer token, sent as `Authorization: Bearer <token>`: the server's service token
(`GRAYSPACE_API_TOKEN`), which may do everything, or a person's: a session token from `POST /api/v1/auth/login`
or a Keycloak sign-in (`GET /api/v1/auth/oidc/login`), or, where the server trusts a Keycloak realm, that
realm's access token for the `grayspace` audience.
A person sees only the deployments they own or are a member of (others are 404), and may only do what their
access there allows (403 otherwise): `GET /api/v1/me` gives their role, and each deployment's `my_access`
what they may do in it.
Live updates come over the deployment's `/api/v1/events` websocket (`grayspace-events-v1.json`); deployments
being created, changed and removed over `/api/v1/deployments/events` (`grayspace-deployments-events-v1.json`).

**From nothing deployed to a core and a slice** (paths relative to the deployment's base URL):

0. `POST /api/v1/deployments` with `{"id": "abd"}` (at the server's root), unless the deployment exists. It runs on the
   default Proxmox connection; `placement` chooses another, or another node (`GET /api/v1/platform`).
1. `GET /api/v1/core/preflight?version=grayspace/2026.11&scope=tier1`: is the site ready? Fix every `error`.
2. `POST /api/v1/core/deploy` with `{"version": "grayspace/2026.11", "scope": "tier1"}`: returns a job.
3. `GET /api/v1/jobs/{id}` (or its streamed `/log`, or `/events`) until it succeeds; then `GET /api/v1/core` is `healthy`.
4. `PUT /api/v1/enclaves/{slug}` with an enclave spec (`grayspace-enclave-v1.json`); fix any error findings.
5. `POST /api/v1/instances` with `{"enclave": "<slug>"}`: returns a job; when it succeeds, `GET /api/v1/instances/{id}` is the manifest.

Or in one job: `PUT /api/v1/draft` with the core and the enclave instances the deployment should have
(`{"core": {"version": "grayspace/2026.11", "scope": "tier1"}, "enclaves": [{"slug": "<slug>", "prefix": "bk"}]}`),
`GET /api/v1/deploy/plan` to see what would change, then `POST /api/v1/deploy`: a rollout job that destroys what the
draft no longer has, deploys or updates the core, and creates the instances, each as a child job (`GET /api/v1/jobs?parent={id}`).
Change the draft and deploy again to change the deployment. Since 1.8 the draft's core may name a
preset (`preset`), a saved set of runtime changes the rollout applies once the core is built. Since 1.10
the draft's `player` is the deployment's Player view: its applications, teams, and which core and enclave VMs
each team sees (`GET /api/v1/player/guests`); the rollout applies it last, in its `player` stage.
Since 1.11 a Proxmox connection may set `apply_parallelism` and `plan_parallelism`, Terraform's parallelism for the
deployments placed on it (applies and destroys: how many guests are created at once; plans).
Since 1.12 a deployment's `options.use_custom_image` is deprecated and ignored: every deployment's Alpine guests use
the GraySpace image.
Since 1.13 the core has no `grafana` guest (the web app has the dashboards): `GET /api/v1/player/guests` no longer
lists it, and a draft's Player guest that names it is dropped (since 1.17 without a warning, when the draft is read or saved).
Since 1.14 `GET /api/v1/player` has the view's `url` in Player's UI.
Since 1.15 the draft's `player.assign` gives every guest of the core or of an enclave instance to teams; `player.guests`
lists the guests whose teams differ.
Since 1.16 `GET /api/v1/core/preview` (then `/api/v1/base/preview`) is a shipped version's map before it is deployed, and a Crucible connection may
set `player_url`, Player's UI when it isn't the Player API URL without /api.
Since 1.18 the core has no clients: a core version is ISPs, routers, links, DNS servers and CAs, and hosts on the
simulated internet are enclaves (`grayspace/2026.11`; `grayspace/2026.10` is retired). The inventory's `clients`, a
version summary's `clients` and the capabilities' `host_features` are deprecated and always empty or 0, `guest.update`
no longer comes for a `client`, and `client.move` is no longer a core action (a preset that has one lists it in its
`problems`), and a draft's Player guest that names one is dropped without a warning. An image with the `desktop`
feature (`grayspace-desktop`) is a desktop in the browser.
Since 1.19 enclaves have no presets: an enclave is what its spec builds, and a variant is another enclave. The routes
`/api/v1/enclaves/{slug}/presets` and `/api/v1/instances/{id}/presets` are gone, a draft's `enclaves[].preset` is
deprecated and ignored, an instance and a planned instance no longer have `preset` and `active_preset`, and the plan has
no `preset:<id>` stages. An instance's actions are live changes its reset undoes. Core presets are unchanged.
Since 1.20 `POST /api/v1/enclaves/{slug}/validate` takes `instance`, a draft's prefix, to check the spec as that
instance: when it is live and built from the enclave, its prefix, DNS names and links are its own, not conflicts.
Since 1.21 a role can name the image types it runs on (`image_types`, e.g. `[vm]` for `ad-dc`), and a host whose image
is another type gets `INCOMPATIBLE_ROLE`.
Since 1.22 a rollout resumes only while the draft is the one it deployed: after the draft changes, retrying it is refused
(409; deploy instead), and `GET /api/v1/deploy/plan` has `resumable_rollout`, the last rollout when it can still be
retried. A destroyed instance is no longer managed by the draft, however it was destroyed.
Since 1.23 a Proxmox connection chooses the proxy its deployments' guests install packages through (`proxy_mode`: `site`,
the site file's, by default; `none`; or `custom`, with `proxy` and `no_proxy`).
Since 1.24 the hosts of a site with a domain controller (an `ad-dc` host) use it as their resolver (an allocated host's
`resolver`); the DC keeps the core resolver, its DNS's forwarder. A site's `resolver` is still the core's.
Since 1.25 the core has no GHOSTS VM: enclave hosts run GHOSTS clients (the `ghosts-client` role), which report to a
GHOSTS server outside the simulated internet. A deployment's `options.deploy_ghosts` is deprecated and ignored,
`GET /api/v1/player/guests` no longer lists `ghosts`, a draft's Player guest that names it is dropped without a warning,
and the core preflight has no `ghosts-vm` check.
Since 1.26 the base is called the core. Its routes are at `/api/v1/core` (`/api/v1/core/presets` and `/actions` too), and
`/api/v1/base` is their deprecated alias. Responses name it `core` as well as `base`: a draft's and a plan's `core`,
a deployment's `core` and its summary's `last_core_job`, a manifest's `core`, capabilities' `core`, `core_jobs` and
`core_jobs_unavailable_reason`, and the Player guests' `core`. A draft takes `core` or `base` (both, only if they are the same),
and enclave validation and presets `?core=` or `?base=`. The `base` names are deprecated and go in 2.0. Values keep their
names until then: the `base` rollout stage, job kinds such as `deploy_base`, a job's `base` target, the `base` Player
scope and DNS origin, and the `base` enclave.
Since 1.27 the core actions (`POST /api/v1/core/actions`) include `interface.down` and `interface.up`, with a target
`hostname:interface`: a router's interface on a link between two routers (one end of the link: its peer's interface
stays up, and the BGP session and OSPF adjacency over the link time out) or on its customer network, which cuts off
the enclave instances attached there (the answer's `attached_instances`). Reset changes brings it up, and a preset
may hold `interface.down`. A link with an interface shut down is held by the core, like one with conditions: an
instance's link actions on it get `LINK_OWNED`, and an enclave can't take it over.
Since 1.28 a Proxmox connection can put the Proxmox firewall on the management NIC of every guest of its deployments, so
users of the simulation can't reach the management network (`management_firewall`: `off`, `audit` or `enforce`), with
the addresses GraySpace reaches the guests from (`management_sources`, required) and what the guests may reach there
(`management_allow`, e.g. the proxy and the management resolver, reachable only while GraySpace configures them).
Since 1.29 management isolation is the default: a new Proxmox connection is `enforce` unless it sets `management_firewall`,
so creating one needs `management_sources` (or `management_firewall: off`), and a connection always reports its mode
(`off` for one made before 1.29 without it). Under enforce, the core preflight's `mgmt_firewall` check is an error while the
datacenter firewall is off, and a connection's test checks the datacenter firewall and the credentials' firewall
permissions. The guests' IP filter follows their DHCP leases. Only admins see and use a Proxmox connection that isn't at
`enforce`: for everyone else `GET /api/v1/platform` leaves it out (its `default_proxmox` is then the first that is), and a
deployment placed on it, or with no placement while none is, gets 422. A connection's `ghosts_api` lists where
`ghosts-client` hosts may report: an enclave's GHOSTS API (`role_vars.ghosts-client.api_url` or `api_host`) gets a
management rule only when it is one of these, and validation warns otherwise (`GHOSTS_API_NOT_ALLOWED`).
Since 1.31 an image's `os_family` may be `rocky` (Rocky Linux 10, the `grayspace-rocky-lxc` and `grayspace-rocky-vm`
images), which the `dns`, `file`, `mail`, `web` and `ghosts-client` roles support; `ad-dc` doesn't (Rocky's Samba has
no domain controller). Rocky VMs get an x86-64-v3 CPU, so the Proxmox nodes need AVX2. The catalog also has Debian 13
images (`grayspace-debian-lxc`, `grayspace-debian-vm`), `os_family` `debian` as before.
Since 1.32 an image's `os_family` may be `kali`: the `grayspace-kali-desktop` image (feature `desktop`), a Kali
workstation with its command line tools, Burp Suite and Wireshark, which the `ghosts-client` role supports.
Since 1.33 an image has an `os_version`, the OS release (e.g. `24.04`; none for application containers), and the
shipped images' descriptions say what an image adds without repeating its OS release or the roles it supports: a
role's `os_families` and `image_types` say which images it runs on.
Since 1.34 a deployment's member with build access may set its `router_password` on its own (`PATCH /api/v1/deployments/{id}`
with only that field), while nothing is deployed; the password needs at least 5 characters and no control characters,
and an empty one clears it (the site's `TF_VAR_router_password` then applies). The core preflight checks it apart from
the other settings, as `router_password`. A deployment's `core.status` is `unreachable` when its backend didn't answer
(it was `unknown`, which also means a deployed core whose health can't be read).
A core preflight check may have a `detail`, why it matters or when it applies. The `ssh` check is a warning, not an error:
GraySpace uploads no snippets, so the file storage needs only `vztmpl` content.
Since 1.35 a Proxmox connection can name a SOCKS5 proxy its deployments reach the guests on the management network
through (`management_proxy`, `socks5://host:port`, no credentials): Ansible, the server's SSH (consoles and runtime
actions), Prometheus and desktops, for a server that reaches the cluster only over HTTPS, such as through a tunnel whose
client runs beside it. The Proxmox API is reached as before. A connection's test checks that the proxy answers SOCKS5.
Since 1.36 Player opens a deployment's desktop hosts in GraySpace's desktop page,
`/d/{deployment}/desktop/{hostname}` at the server's public address, in a new tab, rather than in Proxmox's console. A
member of a Player team that sees a desktop may open it (its websocket, `/ws/desktop/{hostname}`) without being the
deployment's member, when they sign in through Keycloak in the realm Player uses; nothing else of the deployment is
theirs. `GET /api/v1/deployments/{id}/desktops/{hostname}` says whether the caller may open a desktop and how, and
`GET /api/v1/player` lists the desktops with the Player teams that see them (`desktops`).
Since 1.37 an enclave has at least one site: validating one without any is the error `NO_SITE` (path `sites`), so it
can't be created. A draft that would create or replace an instance with one has a problem in `GET /api/v1/deploy/plan`
and can't be rolled out, so no destroy stage runs first. Internet hosts go beside a site, not instead of one. An
enclave saved without a site is still stored, and gets the finding when it is validated.
Since 1.38 a core deploy that fails once it has made guests leaves the core deployed (`core.status` is its health, not
`not_deployed`, without waiting for the server to restart), so it can be retried or destroyed. A rollout no longer
resumes after the core or an instance was destroyed: its retry is refused (409; deploy instead) and
`resumable_rollout` is null, as after a change to the draft.
Since 1.39 `GET /api/v1/capabilities` offers an enclave only where it can attach: an ISP's `locations` are those where
one of its routers has a customer network, and an ISP without any is left out. Attaching elsewhere was already the
error `NO_CUSTOMER_NET`.
Since 1.40 a deployment's `summary.active_job` is the job as it was started: during a rollout the rollout itself, whose
`stage` says where it is (`base`, `create:<id>`), not the job that stage runs; an enclave's job only when it was
started on its own; and a queued destroy of the core while its enclaves are destroyed first.
Since 1.41 each core CA's web app has its own accounts, which users of the simulated internet register themselves: a
user issues, sees and revokes their own certificates there and nobody else's. An account is one CA's. The page is
served over HTTPS on port 8443, with a certificate the CA issues to itself (step-ca has 443), and port 80 redirects
there. What GraySpace issues on a CA (an enclave's certificates, the web UI's CA view) belongs to `grayspace`, a name
no account can take, so no user of a CA's page sees or revokes an enclave's certificate; GraySpace lists every
certificate with its `owner` (the web UI's `GET /api/v1/ca/{hostname}/certificates`, not a route of this contract) and
revokes any. Revoking is step-ca's: no CRL or OCSP is configured, so it stops renewal, and clients accept a revoked
certificate until it expires. A deployed core's CAs change at their next configure.
Since 1.42 `GET /api/v1/jobs/{id}/progress` is what a job has made of each guest so far, as a tree: the core's ISPs with
their routers and services, an enclave's hosts, and for a rollout a branch for each stage that builds something. A
guest is `pending`, `creating`, `created`, `configuring`, `done` or `error`. It is read from the job's Terraform and
Ansible output, so it follows the log; `tree` is null before the stage that makes the guests and for jobs that build
nothing.
Since 1.43 an instance's manifest has each site's edge router as a guest (`sites[].edge_host`: its status, management
address and image).
Validating a spec that resolves returns a `preview` with the findings: the sites (edge router, uplinks, segments) and
hosts (addresses, image, roles, DNS names) an instance would get. It is planned, not reserved: creating the instance
allocates again.
The map layer's `site` and `internet-host` features carry the `slug` of the enclave their instance was built from.
Since 1.44 a deployment can retry a failed rollout by itself: its options `auto_retry` (off unless set) and
`auto_retry_attempts` (2; at most 5), which change at any time. The retry is a job like one a person asks for
(`retry_of`, resuming at the failed stage), by `auto-retry`, with `retry_number`, `retry_limit` and `not_before`: it is
queued until then (a minute after the first failure, five after later ones), so deploys and core jobs answer 409
meanwhile, and cancelling it stops it. Not retried: a cancelled rollout, one past its limit, a failure at a check (the
preflight, the guard, an enclave's validation), and a rollout whose draft changed or whose work was destroyed since,
which ends `cancelled` with the reason in `error`. A rollout interrupted by a restart is retried the same way.
Since 1.45 a host of an enclave may have `role_vars` of its own, shaped like the enclave's: its value for a variable
replaces the enclave's for that host, whole (every copy, with `count`). A role's variable with `per_host: false` in
`GET /api/v1/roles` is the enclave's alone (`ghosts-client`'s `api_url` and `api_host`, `ad-dc`'s), and a host that
sets one is the error `ENCLAVE_WIDE_ROLE_VAR`. `MISSING_ROLE_VAR` is per host: the enclave's value or its own
satisfies it. A host's variables for a role it doesn't have are ignored, with the warning `UNUSED_ROLE_VARS`.
Since 1.46 a host of an enclave may have a `login`: an account for its users (`user`, optional `password` and
`ssh_keys`, `sudo` off unless true), made when the host is configured, on Linux hosts (on a Windows or OCI host it is
the error `UNSUPPORTED_FEATURE`). Without a `password` the account takes the deployment's router password, like every
other guest account; one given is stored in the spec in clear, for everyone who can read the enclave. The web console
opens as the login user, and a desktop host's session is its own.
Since 1.47 enclaves are published for every deployment: `/api/v1/library/enclaves`, at the server's root, lists them
with their numbered versions (who published each, when, from which deployment, and the core it was valid on) and
returns a version's spec to anyone signed in. `POST /api/v1/library/enclaves` publishes a deployment's stored spec
(builders and admins, who must see the deployment): it must resolve without errors on that deployment's core, and
`?dry_run=true` reports the findings and the variables that look like secrets or site addresses without publishing.
`POST /api/v1/library/enclaves/{slug}/versions/{number}/use` copies a version into a deployment's own store (build
access), so drafts, rollouts and instances use it as any stored enclave and later changes to the library never reach
the deployment; the copy's origin is the enclave's `library` (`GET /api/v1/enclaves`), kept beside the spec, whose
hash it doesn't change. A slug the deployment has for something else is refused (409): `store_as` names another. A
slug's publisher and admins publish new versions of it and unpublish it (`DELETE`); copies stay.
Validating with `core_only=true` checks a spec against the core alone, without what live instances hold or capacity.
Since 1.48 an admin does more to any deployment. `PATCH /api/v1/deployments/{id}` takes `owner`, to hand it to another
builder or admin; the owner before stays as a member, with build access (use for a user).
`DELETE /api/v1/deployments/{id}?force=true` removes one whose backend doesn't answer, going by the Terraform state files
in its work tree: refused (409) while any of them has resources, can't be read or is locked by a Terraform run, so no
guest is left behind. `POST /api/v1/deployments/{id}/jobs/{job}/force-cancel` cancels a job and, if it is still running
a few seconds later, restarts the deployment's backend, which stops the job's Terraform or Ansible and frees the
cluster's lock. `GET /api/v1/nodes` says who holds a cluster's lock from the holder's own record (`lock`: the
deployment, and its job or a command line's task, and since when); `lock_holder` was a guess before, which could name
a job that was waiting for the lock.
A deployment's `summary.usage` is what it allocates on its node: the guests of its deployed core and of its enclave
instances, with the cores, memory and disk they were given (`guests`, `cores`, `memory_mib`, `disk_gib`). These are
allocations, not use, which is the node's `capacity` from Proxmox. `GET /api/v1/nodes` has each deployment's on the
node (`usage`, null for one whose backend didn't answer: unknown, not nothing) and the file storage's capacity
(`capacity.filestore`, `filestore_total`, `filestore_free`). The core preflight's `capacity` check counts cores too.

Tear down in reverse: `DELETE /api/v1/instances/{id}`, then `DELETE /api/v1/core`. Long-running work is always a
job: poll it, read its log, cancel it, or retry it from the stage that failed."""

TAGS = [
    {"name": "deployments", "description": "The deployments this GraySpace runs, each a core and its enclaves under its own "
     "base URL. Served at the server's root"},
    {"name": "auth", "description": "Sign-in with a local account, your sessions and password, and who you are. At the server's root"},
    {"name": "users", "description": "Local accounts: create, change role, disable, reset a password (admins). At the server's root"},
    {"name": "admin", "description": "The audit log and the Proxmox nodes (admins). At the server's root"},
    {"name": "platform", "description": "The Proxmox and Crucible connections deployments run on, defined once by admins. At the server's root"},
    {"name": "library", "description": "Enclaves published for every deployment: list, read, publish from a deployment, copy into one, "
     "unpublish. At the server's root"},
    {"name": "core", "description": "The deployed core: version, health, inventory, DNS and shipped versions; "
     "and its lifecycle as jobs: preflight, deploy, configure, destroy"},
    {"name": "rollout", "description": "The draft (the core and enclave instances a deployment should have) and the rollout job "
     "that makes the deployment match it"},
    {"name": "player", "description": "The deployment's Player view: what the draft's player section can use, and what is applied"},
    {"name": "capabilities", "description": "What a slice can use on a core version, and where it can attach"},
    {"name": "enclaves", "description": "Stored enclave specs, versioned by content: store, validate, plan"},
    {"name": "instances", "description": "Enclaves built on the core: create, inspect (the manifest), act on at runtime, destroy"},
    {"name": "jobs", "description": "Every deploy, create, destroy and plan: progress, streamed log, cancel, retry"},
    {"name": "images", "description": "The image catalog and the roles slice hosts can take"},
    {"name": "map", "description": "The map layer as GeoJSON, for any map renderer"},
    {"name": "ca", "description": "The core CAs' root certificates"},
    {"name": "base (deprecated)", "description": "The core routes under their name before 1.26, when the core was the base. Removed in 2.0"},
    {"name": "slices (deprecated)", "description": "The enclave routes under their 1.4 name, for existing clients. Removed in 2.0"},
]


def contract_app() -> FastAPI:
    app = FastAPI(
        title="GraySpace Terrain API",
        description=DESCRIPTION,
        version="1.48.0",
        openapi_tags=TAGS,
        servers=SERVERS,
    )
    for router in ROUTERS:
        app.include_router(router)
    openapi = app.openapi

    def with_root_servers():
        spec = openapi()
        for path, item in spec["paths"].items():
            if path.startswith(ROOT_PREFIXES):
                item["servers"] = [{"url": "/", "description": "The GraySpace server"}]
        return spec

    app.openapi = with_root_servers
    return app


def spec_text() -> str:
    return json.dumps(contract_app().openapi(), indent=2) + "\n"


def _spec_schema(name: str, title: str) -> str:
    schema = SliceSpec.model_json_schema()
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"https://grayspace/schemas/{name}", "title": title, **schema}
    return json.dumps(schema, indent=2) + "\n"


def enclave_schema_text() -> str:
    return _spec_schema("grayspace-enclave-v1.json", "GraySpace enclave spec (apiVersion grayspace/v1, kind Enclave)")


def slice_schema_text() -> str:
    return _spec_schema("grayspace-slice-v1.json", "GraySpace slice spec (apiVersion grayspace/v1, kind Slice). Deprecated: grayspace-enclave-v1.json")


def events_schema_text() -> str:
    schema = TypeAdapter(Event).json_schema(by_alias=True)
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "https://grayspace/schemas/grayspace-events-v1.json",
              "title": "GraySpace /api/v1/events messages", **schema}
    return json.dumps(schema, indent=2) + "\n"


def deployment_events_schema_text() -> str:
    schema = DeploymentEvent.model_json_schema()
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "https://grayspace/schemas/grayspace-deployments-events-v1.json",
              "title": "GraySpace /api/v1/deployments/events messages", **schema}
    return json.dumps(schema, indent=2) + "\n"


OUTPUTS = {SPEC: spec_text, ENCLAVE_SCHEMA: enclave_schema_text, SLICE_SCHEMA: slice_schema_text, EVENTS_SCHEMA: events_schema_text,
           DEPLOYMENT_EVENTS_SCHEMA: deployment_events_schema_text}

if __name__ == "__main__":
    OPENAPI.mkdir(exist_ok=True)
    for path, text in OUTPUTS.items():
        path.write_text(text())
        print(f"Wrote {path}")
