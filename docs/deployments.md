# Deployments

One GraySpace server runs several deployments at once. A deployment is a core (the simulated
internet: ISPs, routers and core services such as DNS and CAs) and the enclaves built on it,
deployed to a Proxmox node with its own `environment_id`. Deployments can share a Proxmox node or
cluster, or use different ones.

!!! note "The core was called the base"
    Since contract 1.26 the API says core: `/api/v1/core`, a draft's `core`, `core_jobs`,
    `last_core_job`. The `base` names stay as deprecated aliases until 2.0, and values keep
    theirs (the `base` rollout stage, job kinds such as `deploy_base`). CLI flags and file names
    still say base (`BASE=`, `--base`, `bases/`, `base_jobs.py`).

## Addressing a deployment

Each deployment has a base URL, `/deployments/{id}`, and its whole API sits under that URL
unchanged: the core is `/deployments/abc/api/v1/core`, its events are
`/deployments/abc/api/v1/events`, a console is `/deployments/abc/ws/console/{hostname}`. The
[Terrain API](api.md) contract is the same for every deployment. A client such as GHOSTS takes the
deployment's base URL as GraySpace's address:

```bash
TerrainProvider__BaseUrl=https://grayspace.example/deployments/abc   # TERRAIN_BASE_URL under Docker Compose
```

The routes without the prefix (`/api/v1/...`, `/ws/...`) reach the **default deployment**. That
alias is deprecated: its responses carry `Deprecation: true` and `X-GraySpace-Deployment: <id>`.
It keeps the web UI, existing GHOSTS configurations and scripts working while they move to
prefixed URLs.

## Sign-in

Every request through the server needs a bearer token (`Authorization: Bearer <token>`, or
`?token=` on a websocket): unauthenticated requests get 401, whatever the route. There are three
kinds:

- **A session**, for a person. `POST /api/v1/auth/login` with `{"username", "password"}` of a local
  account returns a token, and so does signing in at Keycloak (see [Keycloak](#keycloak-oidc)). It
  lasts `GRAYSPACE_SESSION_TTL` seconds unused (12 hours by default) and ends with
  `POST /api/v1/auth/logout`. The web UI signs in this way.
- **A Keycloak access token**, where the server trusts a realm (`GRAYSPACE_OIDC_AUTHORITY`): an app,
  a script or Swagger UI calling as a Keycloak user. It must be the realm's, unexpired, and for the
  `grayspace` audience (`GRAYSPACE_OIDC_AUDIENCE`).
- **The service token**, `GRAYSPACE_API_TOKEN`: scripts, `task`, GHOSTS and Scenario Builder. It
  may do everything, as an admin. The server also uses it to call each deployment's worker.

Local accounts are kept by the control plane in `<deployments root>/users.json`, with scrypt
password hashes; sessions in `sessions.json`, by their token's hash. The workers never see users:
the control plane checks the caller, then calls the worker with the service token and the
caller's name in `X-Grayspace-User`.

| Route | |
|---|---|
| `GET /api/v1/auth/providers` | Sign-in sources: `local`, `oidc` (Keycloak). No token needed |
| `POST /api/v1/auth/login` | A session for a local account. Five failures in a row, per account or per address, start a wait that doubles each time (429 with `Retry-After`) |
| `GET /api/v1/auth/oidc/login?return_to=` | Sign in at Keycloak: the browser opens it, and Keycloak returns it to `/api/v1/auth/oidc/callback`, then the UI's `/signin/sso`. No token needed |
| `POST /api/v1/auth/oidc/session` | The session a Keycloak sign-in made, for the code in `/signin/sso`'s URL fragment, from the browser that signed in. Each code works once, for a minute. No token needed |
| `POST /api/v1/auth/oidc/logout` | End this session; answers Keycloak's sign-out address (`end_session_url`) for the browser |
| `POST /api/v1/auth/logout` | End this session |
| `POST /api/v1/auth/password` | Change your password (12 characters or more); your other sessions end |
| `GET /api/v1/auth/sessions`, `DELETE .../{id}` | Your sessions; end one |
| `GET /api/v1/me` | Who you are: role, server-wide permissions, `must_change_password` |
| `GET, POST /api/v1/users`, `GET, PATCH, DELETE /api/v1/users/{username}` | Local accounts (admins). A new one gets a one-time password, shown once |
| `POST /api/v1/users/{username}/reset-password` | A new one-time password (admins); their sessions end |
| `GET /api/v1/directory` | Who can be added to a deployment: username, name and role (builders and admins) |
| `GET /api/v1/audit` | Every write through the server and every sign-in, newest first (admins) |
| `GET /api/v1/nodes` | The Proxmox nodes of every connection, and where adopted trees run: capacity, deployments, whether a job holds the cluster's lock (admins) |
| `/api/v1/platform[...]` | The Proxmox and Crucible connections deployments run on (see [Platform connections](#platform-connections)) |

- **The first admin.** `GRAYSPACE_BOOTSTRAP_ADMIN=<username>` in the environment file creates the
  account on first start. Its one-time password is in the server's log; it must be changed at
  first sign-in, and until it is, only `/me`, `/auth/password` and `/auth/logout` work. More
  accounts: Admin > Users in the UI, or `task user:create NAME=<name> ROLE=admin|builder|user`
  (`task user:reset-password NAME=<name>` too; in the container, from the image's tree:
  `docker compose exec -w /opt/grayspace grayspace task ...`).
- **Disabling** an account, changing its role or resetting its password ends its sessions.

### Keycloak (OIDC)

Crucible's identity server can sign people in. With `GRAYSPACE_OIDC_AUTHORITY` set to the realm
(its issuer, e.g. `https://keycloak.example/realms/crucible`), the server accepts the realm's
access tokens for its audience; with `oidc` in `GRAYSPACE_AUTH_PROVIDERS` too, the sign-in page
offers "Sign in with SSO" (that needs `GRAYSPACE_PUBLIC_URL` too). With only `oidc` there, local
accounts can't sign in and none can be made (the bootstrap admin and seed users aren't either). A
source the settings can't support is left out with a warning in the log, and the server won't start
with none left.

- **Signing in** is the authorization code flow with PKCE, run by the server as a public client
  (`GRAYSPACE_OIDC_CLIENT_ID`, `grayspace.ui`; `GRAYSPACE_OIDC_CLIENT_SECRET` for a confidential one).
  Keycloak returns the browser to `<GRAYSPACE_PUBLIC_URL>/api/v1/auth/oidc/callback`, which checks the
  ID and access tokens and makes an ordinary session, so websockets, the proxy and the workers work
  as for a local account. The token reaches the page by a one-time code in the URL fragment, never in
  a URL a server logs. `GRAYSPACE_PUBLIC_URL` is the address people open GraySpace at (scheme, host,
  port and any base path, e.g. `https://grayspace.example` or `https://crucible.example/grayspace`;
  with `GRAYSPACE_BASE_PATH` set, one naming only the origin gets the base path, docs/install.md,
  Serving under a path); it is never taken from request headers, which a caller could choose. The API must be on the UI's origin, as it is behind nginx, since the flow keeps its
  state in the API's cookies.
- **The account** is made at first sign-in, with `source` `oidc` and no password: its name is the
  token's `preferred_username` (`GRAYSPACE_OIDC_USERNAME_CLAIM`), lowercased, and must be a valid
  username. If a local account has the name, sign-in is refused, unless `GRAYSPACE_OIDC_ADOPT_LOCAL`
  is true: then the local account becomes the Keycloak user's, keeping its deployments and losing its
  password. (A development server's seed users, `GRAYSPACE_SEED_USERS`, become local again at the
  next start with local accounts on, so it can switch between the two.) A Keycloak user is bound to their `sub`: another user with the same name is refused until
  an admin deletes the account.
- **The role is Keycloak's**, every time: at each sign-in, and for an access token at least once a
  minute. `GRAYSPACE_OIDC_ROLE_MAP` maps Keycloak roles (`GRAYSPACE_OIDC_ROLES_CLAIM`, by default the
  realm roles `realm_access.roles`) to GraySpace's, in any case; the highest wins, and with none,
  `GRAYSPACE_OIDC_DEFAULT_ROLE` (`user`). By default `Administrator` is admin and `Content Developer`
  builder. A change ends the user's sessions. In Admin > Users their role and password can't be
  changed. Disabling stays GraySpace's: a disabled Keycloak user is refused. Deleting one only
  removes them until their next sign-in, without their deployments.
- **Signing out** of a Keycloak sign-in signs out of Keycloak too, so the next sign-in asks for the
  password again.
- **Swagger UI** (`/control/docs`; nginx serves it, `/control/openapi.json` and the OAuth redirect
  without a token: they describe the control plane's routes, which still need one) signs in at Keycloak as `GRAYSPACE_OIDC_SWAGGER_CLIENT_ID`
  (`grayspace.api`, a public client with PKCE whose redirect URIs cover the API's own address) and
  sends the access token.
- **Reaching Keycloak.** The server fetches the realm's discovery document and signing keys at
  startup and keeps them. Checking a bearer token never waits for Keycloak: an unknown or old key
  starts a fetch in the background (at most every 30 seconds), and the token is refused until it's
  done, so a rotated key works within moments. It trusts the system's certificate store;
  `GRAYSPACE_OIDC_CA_BUNDLE`, a CA file or a directory of them (`.pem`, `.crt`), adds to it for a
  Keycloak with a private CA. `GRAYSPACE_OIDC_AUTHORIZATION_URL`, `_TOKEN_URL` and
  `_END_SESSION_URL` override discovery's when the browser and the server reach Keycloak at
  different addresses.

The realm needs, for GraySpace at `https://grayspace.example` (under a base path, the same with it:
`https://crucible.example/grayspace/*` and `https://crucible.example/grayspace/control/docs/*`, with
the web origin `https://crucible.example`):

| Keycloak | |
|---|---|
| Client `grayspace.ui` | OpenID Connect, public, standard flow, PKCE `S256`; redirect URI and post-logout redirect URI `https://grayspace.example/*`; web origin `https://grayspace.example` |
| Client `grayspace.api` | The same for Swagger UI: redirect URI `https://grayspace.example/control/docs/*` (or the API's own address) |
| Client scope `grayspace` | An audience mapper adding `grayspace` to access tokens; a default scope of both clients, and of any other client that calls GraySpace with a user's token |
| Realm roles | `Administrator` and `Content Developer`, or the roles in `GRAYSPACE_OIDC_ROLE_MAP` |

## Access

Roles are the server's:

- **admin**: everything, on every deployment, and the accounts, the audit log and the nodes.
- **builder**: creates deployments, and builds and deploys the ones they own or have build access to;
  publishes enclaves to [the enclave library](#the-enclave-library).
- **user**: views and uses the deployments they are a member of, but never changes what is deployed.

A deployment's creator is its **owner**. The owner (or an admin) adds **members**, with `build`
access (builders only) or `use` access: `PUT /api/v1/deployments/{id}/members`, or the deployment's
Settings in the UI. The UI's admin area (the user menu, for admins) manages users, and shows every
deployment ([Admin: every deployment](#admin-every-deployment)), the
API keys, the image and role catalog, the enclave library, the nodes and the audit log. Anyone else can't
see the deployment: it is missing from the list and its routes are 404. Each deployment's
`my_access` says what the caller may do there:

| Permission | What it allows | Who |
|---|---|---|
| `read` | Every `GET`, the topology and events websockets | members, owner |
| `operate` | Consoles and desktops; instance actions (link conditions, DNS records, host stop and start); traffic shaping; interface zones; shutting down interfaces; DNS and certificate changes; Reset changes (`POST /api/v1/changes/discard`); applying presets | members, owner |
| `build` | Deploy and configure the core; enclaves; creating and destroying instances; job cancel and retry; saving and deleting presets; images; core container power; restarting the worker | build members, owner |
| `members:manage`, `delete` | Rename, members, where it runs (connection, node) and its Player view; destroy the core; remove the deployment | owner |

The control plane classes every worker route (`control/access.py`) and refuses with 403 what the
caller's access doesn't allow; a test fails when a worker route isn't in the table. One
exception: a member of a Player team that sees a desktop may open that desktop, and nothing else of
the deployment ([The Player view](#the-player-view), Desktops). Making a
deployment the default is for admins. Deployments from before owners get the bootstrap admin as
their owner on first start.

## The deployments resource

`/api/v1/deployments`, at the server's root, needs a token like every other route:

| Route | |
|---|---|
| `GET /api/v1/deployments` | The deployments you can see, with their worker's state, their core's status, a summary (live and failed instances, the active job, the last core job), owner, members and `my_access` |
| `POST /api/v1/deployments` | Create one (builders, admins): `{"id": "abd", "name": "Exercise 2", "placement": {"connection": "site", "node": "pve2"}}`. You become its owner |
| `GET /api/v1/deployments/{id}` | One deployment, with its work tree and the worker log's tail |
| `PATCH /api/v1/deployments/{id}` | Rename it, make it the default or change its `owner` (admins), or (while nothing is deployed) change where it runs or its Player view |
| `PUT /api/v1/deployments/{id}/members` | Who else may see and use it |
| `POST /api/v1/deployments/{id}/restart` | Restart its worker |
| `GET /api/v1/deployments/{id}/desktops/{hostname}` | Whether you may open a desktop host and how (`access`: `deployment`, or `player` for a Player team's member), with its worker's state: the desktop page asks (contract 1.36) |
| `POST /api/v1/deployments/{id}/jobs/{job}/force-cancel` | Admins: cancel a job, and restart the worker if it is still running a few seconds later ([Admin: every deployment](#admin-every-deployment)) |
| `DELETE /api/v1/deployments/{id}` | Remove it; refused while it has a core or enclave instances. `?force=true` (admins) when its worker doesn't answer: by its Terraform state files |
| `/api/v1/deployments/events` | Websocket: the deployments you can see created, changed, removed, and their workers' state (`grayspace-deployments-events-v1.json`) |

From nothing to a second deployment's core:

```bash
H="Authorization: Bearer $GRAYSPACE_API_TOKEN"
curl -H "$H" -X POST https://grayspace.example/api/v1/deployments -d '{"id": "abd"}' -H 'Content-Type: application/json'
curl -H "$H" "https://grayspace.example/deployments/abd/api/v1/core/preflight?version=grayspace/2026.11&scope=tier1"
curl -H "$H" -X POST https://grayspace.example/deployments/abd/api/v1/core/deploy -d '{"version": "grayspace/2026.11", "scope": "tier1"}' -H 'Content-Type: application/json'
```

- **IDs.** The ID is the deployment's `environment_id`, which prefixes every Proxmox resource it
  creates. It is 1 to 4 lowercase letters and digits and starts with a letter. Four is the most
  because Proxmox SDN IDs are at most 8 characters, and slice vnets add 4 to the ID. The
  preflight's `environment-id` check refuses an ID that another deployment already uses on the
  cluster.
- **Settings.** Every deployment's environment file sources the site's (`.environment`, or
  `/config/environment` in the container), then sets its own values:
  - `placement`: a Proxmox connection and one of its nodes (the default connection and its default
    node when unset). The connection's host, port and credentials, and the node's storage and
    bridges, replace the site's: the file unsets the site's Proxmox settings first, so no site
    credential reaches another cluster.
  - `options`: `player` (a Player view) with `player_connection`
    when there is more than one Crucible connection. `use_custom_image` is accepted and ignored
    (contract 1.12): every Alpine guest uses the GraySpace image
  - `router_password`, write-only: only whether it is set is returned. The root password of the
    core's containers, set by Terraform when it creates them, so it changes only while nothing is
    deployed. Builders set it in the Core step's options: a member with build access may send it
    on its own (contract 1.34). At least 5 characters (Proxmox's minimum); empty clears it, and
    the site's `TF_VAR_router_password` applies. The core preflight's `router_password` check is
    an error while neither is set

  `proxmox` and `credentials` from before connections are refused (422). The response's `proxmox`
  is where the deployment runs, resolved from its placement.

## Admin: every deployment

Admin > Deployments lists every deployment the server runs, whoever owns it: its name and ID, owner,
members, connection and node, its state (and whether saved changes aren't deployed), its live and
failed enclave instances, the job that is queued or running, and when it last changed. The headers
sort it and the search narrows it. `GET /api/v1/deployments` gives an admin the same list. What an
admin does there asks first, and each is in the audit log with what it did (`detail`):

- **Change the owner**: `PATCH /api/v1/deployments/{id}` with `{"owner": "cara"}` (contract 1.48).
  The new owner is a builder or an admin who can sign in: an owner builds, and users don't. The owner
  before stays as a member with build access (use access when they are a user by now), unless they
  are a member already; the new owner leaves the members. Members are changed in the deployment's
  Settings, as its owner does.
- **Destroy resources**: every enclave instance and then the core
  (`DELETE /deployments/{id}/api/v1/core?destroy_instances=true`), after the deployment's ID is
  typed. The deployment, its draft and its enclave library stay.
- **Remove**: as its owner does, while nothing is deployed. The worker says what is deployed, so a
  deployment whose worker doesn't answer can't be removed that way. **By force**
  (`DELETE /api/v1/deployments/{id}?force=true`, admins) goes by the Terraform state files in its
  work tree instead: the core's (`terraform/terraform.tfstate`), each enclave instance's workspace
  (`terraform/slice/terraform.tfstate.d/<id>/`), the images' and the Player view's
  (`terraform/images/`, `terraform/player/`), and any other module's. It is refused (409, naming the
  file) while any of them has resources, can't be read, or is locked by a Terraform run (one that
  is running, or one that died and may have made what its state doesn't say). The worker is stopped
  and the files are read again before anything is deleted, so a job that was running can't add to
  them afterwards. No path removes a deployment that still has guests: destroy them first, through
  its worker or with Terraform in its work tree. While the worker does answer, what it says is
  checked as well.
- **Force-cancel a job**: `POST /api/v1/deployments/{id}/jobs/{job}/force-cancel`. The worker is
  asked to cancel the job, as Cancel on the job's page does, and gets 6 seconds. A job that has
  stopped by then needed nothing more (`restarted` is false); a queued job is only cancelled. If the
  job is still running, or the worker didn't take the cancel, the worker is restarted: it interrupts
  the job's Terraform or Ansible and kills what doesn't stop, the cluster's lock goes with it, and
  when it starts again the job is `cancelled` (`failed`, as interrupted, when the cancel never
  reached it). Every other job running in that deployment stops too, as on any restart. Guests
  the job was making may be half made: retry the job or destroy them.

A job's commands run in sessions of their own, so that the job can interrupt Terraform and
everything it started. A worker that stops interrupts them itself. One that is killed (it didn't
stop within 45 seconds) or that crashes can't, and Terraform would go on changing the cluster
without the lock, which went with the worker. So each running command is listed in the deployment's
`run/commands/`, and the control plane stops what is still listed whenever a worker is gone and
before the next one starts: an interrupt first, as a job would send, and a kill after 25 seconds.

### Who holds a cluster's lock

Whoever takes a cluster's lock ([One job at a time per cluster](#one-job-at-a-time-per-cluster))
writes into the lock file who they are, and empties it before letting go: an API job its
deployment, job ID, process and when (`services/slices/runner.py`); `task apply`, `task destroy`
and `task configure` their deployment (`TF_VAR_environment_id`), command and process
(`scripts/with-node-lock.sh`). Waiting for the lock doesn't touch the file. `GET /api/v1/nodes` has
it as each node's `lock` while the lock is held, and Admin > Deployments and a node on Admin >
Platform show it, with a link to the job. A record is believed only while the lock is held and its
process is alive: a holder that was killed leaves its record behind, and an adopted tree on older
code holds the lock without writing one, so then the lock shows as held without a holder. Before
contract 1.48 the holder was a guess, a deployment on the node with a running job, which could be a
job waiting for the lock.

### What deployments allocate

Admin > Platform has **Resources** on each Proxmox connection: for every node, what it uses now (CPU,
memory, the guests' storage and the file storage for images and templates, as Proxmox reports
them) beside a table of the deployments on it with what each **allocates**: its guests and the
cores, memory and disk they were given, and the share of the node's CPUs, memory and block storage
that is. Admin > Deployments shows the same figures in its Allocated column.

Allocations are not use. They are what Terraform asked Proxmox for when it made each guest: Proxmox
overcommits cores and thin-provisions disks, so the shares can pass 100% on a node that is far from
full, and a guest that sits idle still counts in full. What the guests of one deployment actually
use isn't reported. Nothing is limited by these figures: there are no quotas.

A deployment's figure (`summary.usage` in `GET /api/v1/deployments`, and `usage` by deployment in
`GET /api/v1/nodes`, contract 1.48) is its deployed core's guests (each router at the size the
core's Terraform sets, the DNS servers and CAs at their sizes in the tfvars, and Prometheus) plus
every enclave instance that isn't destroyed, at its allocation: its hosts and an edge router for
each site. An instance that is being created or failed partway counts, since its guests may exist.
One calculator gives it (`services/usage.py`), which the core preflight's capacity check and an
enclave plan's `capacity_required` use too; a simulated deployment reports it from the same tfvars
and instance records. A deployment whose worker doesn't answer shows as **unknown**, never as
nothing, and is left out of a node's total, which says so.

## Platform connections

Admins define the Proxmox clusters and Crucible instances once, in Admin > Platform; deployments
choose one. Builders read them (to choose), admins (`platform:manage`) change them:

| Route | |
|---|---|
| `GET /api/v1/platform` | Both lists, with the deployments using each. Secrets are named, never returned |
| `PUT /api/v1/platform/defaults` | `{"default_proxmox": "<id>"}`: the connection new deployments get |
| `POST /api/v1/platform/proxmox` | `{"id", "name", "host", "port", "auth": "token"\|"password", "api_token" or "username"/"password", "ssh_username", "ssh_password", "nodes": [{"name", "blockstore", "filestore", "mgmt_bridge", "vm_bridge"}], "default_node", "apply_parallelism", "plan_parallelism", "proxy_mode": "site"\|"none"\|"custom", "proxy", "no_proxy", "management_firewall": "off"\|"audit"\|"enforce", "management_sources", "management_allow", "ghosts_api", "management_proxy"}` |
| `PATCH, DELETE /api/v1/platform/proxmox/{id}` | Fields left out stay; a secret sent empty is cleared |
| `POST /api/v1/platform/proxmox/{id}/test` | The API and the credentials, each node's storage and bridges, SSH, the management proxy |
| `GET /api/v1/platform/proxmox/{id}/discover` | The cluster's nodes, storage, bridges and SDN vnets, to fill the node form |
| `POST, PATCH, DELETE /api/v1/platform/crucible[/{id}]` | `{"id", "token_url", "auth_url", "client_id", "client_scopes", "username", "password", "player_api_url", "vm_api_url", "caster_api_url", "service_user_id", "player_url"}`; `player_url` is Player's UI, for the views' links, when it isn't `player_api_url` without `/api` |
| `POST /api/v1/platform/crucible/{id}/test` | A token from Keycloak for the account, and the Player API accepting it |

- **Kept in** `<deployments root>/platform.json`, and the secrets in `platform-secrets.json` (0600).
- **Seeded** from a file on start, optionally: see [Seeding connections](#seeding-connections).
- **From an older site file.** On the very first start (no `platform.json` yet), a site file with
  Proxmox settings (`TF_VAR_proxmox_host_addr`, `PROXMOX_VE_*`, `TF_VAR_proxmox_*`, `TF_VAR_mgmt_*`)
  still makes the connection `site` from them, and its Crucible settings the Crucible connection
  `site` when `TF_VAR_configure_crucible` is true. This is deprecated: use the seed. Deployments from
  before connections get a placement: one on the site's host keeps `site`, with its node added; one
  with other storage on the same node, or another cluster, gets a connection of its own. One on
  another cluster without its own credentials (it used the site's) gets none, and a warning: give
  the connection credentials. The site file's Proxmox and Crucible lines are ignored for managed
  deployments; adopted trees keep their own environment file.
- **Changes.** A connection deployments use can't be deleted, nor a node one uses removed. The host
  and port, and a used node's storage and bridges, change only while those deployments have nothing
  deployed. New credentials reach them at once: their environment files are written again and their
  workers restart, after the running job when one runs (`restart_pending`).
- **Parallelism.** `apply_parallelism` is Terraform's `-parallelism` for the applies and destroys of
  the deployments on the cluster: how many guests are created at once. Each create takes the
  storage's cluster lock (`cfs-lock 'storage-<id>'`) and gives up after about 10 seconds of waiting,
  so too many at once fail with `got lock request timeout`; busy shared storage needs fewer.
  `plan_parallelism` is for plans, which only read. An apply until converged plans to a file at
  `plan_parallelism`, refreshing the state there, and applies that file at `apply_parallelism`, so
  the slower apply only makes changes. Unset (or sent as 0), the server's defaults
  apply: `TERRAFORM_APPLY_PARALLELISM` (10) and `TERRAFORM_PLAN_PARALLELISM` (30). The deployment's
  environment file exports them as `GRAYSPACE_APPLY_PARALLELISM` and `GRAYSPACE_PLAN_PARALLELISM`,
  which jobs and `task apply` read; they change any time, and the next job uses them.
- **The guests' proxy.** What the guests of the cluster's deployments install packages through
  while Ansible configures them (over management; `ansible/inventory/proxy.ini`). `proxy_mode`
  `site` (the default) takes the site file's `TF_VAR_proxy` and `TF_VAR_no_proxy`; `none` exports
  them empty, so guests go direct even where the site has a proxy; `custom` exports `proxy` (an
  `http://` or `https://` URL) and `no_proxy`. Where `TF_VAR_proxy` isn't set at all, guests use the
  controller's own `http_proxy`, `https_proxy` and `no_proxy`, as before. It is only the guests':
  Terraform and the server reach Proxmox and the internet as their own environment says, and a node
  that downloads images uses the cluster's (`datacenter.cfg`). It changes any time; the next
  configure uses it.
- **Management isolation.** `management_firewall` puts the Proxmox firewall on every guest's
  management NIC; see [Management isolation](#management-isolation).
- **The management network through a proxy.** `management_proxy` (`socks5://host:port`) is how the
  server reaches the guests where it reaches the cluster only over HTTPS; see
  [Reaching management through a tunnel](#reaching-management-through-a-tunnel).
- **A Player view.** With `options.player`, the deployment's environment file carries the Crucible
  connection's settings and `GRAYSPACE_PLAYER=true`; the builder's Player view step then defines the view
  ([The Player view](#the-player-view)). Turning it on is allowed any time; turning it off only once
  the view is gone (409 otherwise: deploy the draft without a Player view first).

### Seeding connections

Admins needn't make every connection by hand. `GRAYSPACE_PLATFORM_SEED` in the server's environment
names a YAML or JSON file of Proxmox and Crucible connections, the bodies of the two `POST`s above as
lists, made on start (a fuller one is `examples/platform-seed.yaml`):

```yaml
default_proxmox: lab            # the connection new deployments get, when the seed makes it
proxmox:
  - id: lab
    host: pve-n1.example.com
    ssh_username: root
    nodes: [{name: pve1, blockstore: local-lvm, filestore: local, mgmt_bridge: vmbr0, vm_bridge: vmbr1}]
    management_sources: [10.0.0.2]
    ghosts_api: ["192.0.2.20:5000"]
crucible:
  - id: crucible
    token_url: https://crucible.example/keycloak/realms/crucible/protocol/openid-connect/token
    player_api_url: https://crucible.example/player/api
    client_id: grayspace-terraform
    username: grayspace-service
```

`GRAYSPACE_PLATFORM_SEED_SECRETS`, optionally, names a second file with their passwords and tokens
by ID (`proxmox: {lab: {api_token, password, ssh_password}}`, `crucible: {crucible: {password}}`), so
that they can come from a secret store such as a Kubernetes Secret. They may be in the seed too; the
secrets file wins, and an empty value there leaves the secret unset. Quote `"off"`: YAML reads a bare
`off` as false (the seed takes `management_firewall: off` as `"off"` anyway).

- **Once each.** A connection is made the first time the server starts with it in the seed, and is
  the admins' from then on: changing it in the seed changes nothing, and one an admin deletes isn't
  made again (`platform.json` lists the IDs the seed made, as `seeded`). One that already exists,
  made in the UI, is left as it is; an ID a connection of the other kind has is refused. Adding a
  connection to the seed makes it at the next start. `default_proxmox` is set when the seed makes
  that connection, so an admin's later choice stays.
- **Checked while there is something to make.** Once every connection the seed lists is made, the
  seed isn't checked again and its secrets file isn't needed. If the seed file itself is gone, the
  server logs a warning and starts; a file that is there but can't be read still stops it, since it
  may list connections to make. A seed that lists no connection, has an unknown key or names a default
  it doesn't list is always checked, so a misspelled `proxmox:` isn't taken for a used-up seed.
- **Checked as the API checks.** A new Proxmox connection's management firewall is `enforce` unless
  the seed says otherwise, so it needs `management_sources`, as when an admin makes one. Unknown keys
  are refused, so that a misspelled one isn't dropped. A seed that can't be read or used stops the
  server with the reason in its log, which names the key or line but never quotes a value (quote
  values that start with `*`, `&`, `!`, `@` or a backtick);
  connections made before the one refused stay made, and the corrected seed carries on from there.
- **GHOSTS** is the Proxmox connections' `ghosts_api`: where `ghosts-client` hosts may report.
- **Not in simulation**, whose connections are made for it.

### Reaching management through a tunnel

GraySpace reaches the Proxmox API, and also every guest on the management network: Ansible and the
server's own SSH (consoles, runtime actions, checks) on port 22, Prometheus on 9090 and enclave
desktops on 6080. Where the server runs on another network, with only HTTPS through to the cluster
(a Kubernetes cluster elsewhere, say), the API works and the rest doesn't. A Proxmox connection's
`management_proxy` names a SOCKS5 proxy, `socks5://host:port`, that the server reaches the
guests through instead, such as a tunnel's client beside it.

- **What goes through it.** The deployment's environment file exports `GRAYSPACE_MGMT_PROXY`, which
  the worker's SSH, Prometheus, desktop and port checks use (`services/mgmt_net.py`), and
  `ANSIBLE_SSH_ARGS` with `ansible.cfg`'s `ssh_args` and `-o ProxyCommand="nc -X 5 -x host:port %h %p"`
  (OpenBSD netcat, in the image), so jobs and `task configure` in a shell both reach the guests
  through it. The Proxmox API, Terraform and the guests' own traffic (their package proxy) are
  unchanged. It changes any time: the deployments' environment files are written again and their
  workers restart.
- **The proxy.** SOCKS5 without authentication (netcat sends none), so it belongs on an address only
  the server reaches, such as `127.0.0.1` in the server's pod. The connection's test checks that it
  answers. Through it, a closed or disallowed destination fails at once when the proxy only replies
  once it has connected, as wstunnel does. One that doesn't answer at all takes the proxy's own
  connect timeout (wstunnel's is 10s), as a Prometheus does before the core is configured: the
  core's health waits 2.5s for BGP state and reports it unknown, so the deployment still answers,
  and Prometheus queries pause for 30s after one fails (`services/prometheus_client.py`).
- **Management isolation** sees the traffic come from the far end of the tunnel, so put that
  address in `management_sources`.
- **A deployment without a connection** (an adopted tree) takes both variables from its own
  environment file: set `GRAYSPACE_MGMT_PROXY` and `ANSIBLE_SSH_ARGS` there.

One tunnel that fits is [wstunnel](https://github.com/erebe/wstunnel), over the HTTPS front end the
cluster's API already has, such as nginx on a node:

1. **The server side.** A small container on the management network runs
   `wstunnel server ws://<address>:8080 --restrict-config restrictions.yaml`. Give it a static
   management address outside the DHCP range, and a second NIC on a host-only bridge of the node
   (`bridge-ports none`), so that the node reaches it without an address on management itself and
   it listens only there. An unprivileged Debian container needs `features: nesting=1`. Its
   restrictions allow only a secret path and GraySpace's ports on management:

    ```yaml
    restrictions:
      - name: grayspace-mgmt
        match:
          - !PathPrefix "^<secret>$"    # openssl rand -hex 24
        allow:
          - !Tunnel
            protocol: [Tcp]
            port: [22, 9090, 6080]
            cidr: [10.0.0.0/16]
    ```

2. **The front end.** One more location in the node's nginx, before `location /`:

    ```nginx
    location ^~ /<secret>/ {
        proxy_pass http://<the server's host-only address>:8080;   # no trailing slash
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        access_log off;                       # the path is the tunnel's password
    }
    ```

    `curl -sk https://127.0.0.1/<secret>/` on the node answers `Invalid protocol request` from
    wstunnel once it works; Proxmox's page means the location doesn't match.

3. **The client** runs beside the server, sharing its network: in Kubernetes the GraySpace Helm
   chart's `mgmtTunnel` (a second container in the pod), with Docker
   `docker run --network container:grayspace ghcr.io/erebe/wstunnel:<version> /home/app/wstunnel client
   -L socks5://127.0.0.1:1080 --http-upgrade-path-prefix <secret> wss://<node>:443`. Keep its version
   the server's. Then set the connection's `management_proxy` to `socks5://127.0.0.1:1080`.

## Management isolation

Every guest, core and enclave, has a NIC on the shared management network, and without more a user
with a console on any guest reaches all of it: the other guests and deployments, Prometheus, the
controller, the Proxmox hosts. Management isolation is GraySpace's default security model: with a
Proxmox connection's `management_firewall` at `enforce`, the default for a new connection, the Proxmox
firewall on each guest's management NIC (enforced on the host, so root in the guest can't change
it) lets through only what GraySpace needs:

| Flow | Allowed |
|---|---|
| SSH (Ansible, checks, jobs; Windows hosts too) | in, from `management_sources` |
| The exporters (9100, 9342) on core routers | in, from Prometheus |
| Prometheus (9090) | in, from `management_sources`; out to the core routers' exporters |
| An enclave desktop's websockify (6080) | in, from `management_sources` |
| The proxy, the management resolver, anything else listed | out, to `management_allow`, only while a GraySpace job runs Ansible |
| A `ghosts-client` host's GHOSTS API | out, to `api_host` (or `api_url`'s host) and `api_url`'s port, when the connection's `ghosts_api` lists it |
| DHCP on management | both ways |
| Package installs without a proxy (80, 443) | out, to anywhere, only while a GraySpace job runs Ansible |

Everything else on management is dropped both ways: guest to guest, guest to the controller, the
gateway and the Proxmox hosts. The simulation's NICs never meet the firewall, so its routing and
the trainees' own firewalls are untouched. Consoles (noVNC, xterm.js), `pct exec`, the guest agent
and Crucible go through the Proxmox API, not the guest's network, and keep working. OCI hosts have
no management NIC.

- **Settings** (Admin > Platform, a Proxmox connection; contract 1.28, enforce by default since
  1.29). `management_firewall`: `enforce`, the default for a new connection; `audit` (the rules are
  in place, and a final logged ACCEPT shows in each guest's firewall log what enforce would drop);
  or `off`, for a cluster where the datacenter firewall can't be on, where users of the simulation
  reach management from any guest (Admin > Platform marks it "management open"). A connection made
  before 1.29 without the setting is off, and so is the imported `site` connection unless the site
  file sets `TF_VAR_mgmt_firewall` (with `TF_VAR_mgmt_sources`, which it imports too).
  `management_sources`, required unless off, so for a new connection: the addresses GraySpace reaches the guests from, as they see it; a NAT's address when there
  is one (a guest's `$SSH_CONNECTION` shows it). `management_allow`: what guests may reach there, as
  `address[/prefix][:port][/udp]`, at least the proxy by address and the management resolver
  over UDP and TCP (`<resolver>:53/udp`, `<resolver>:53`); the proxy's hostname must resolve
  through it. The resolver is the one the management DHCP hands out, which isn't necessarily its
  gateway: read it on a guest (`DNS=` in `/run/systemd/netif/leases/*`, or `/etc/resolv.conf`).
  Audit first: every guest's firewall log then lists what enforce would drop. The
  deployment's environment file exports them as `TF_VAR_mgmt_firewall`, `TF_VAR_mgmt_sources` and
  `TF_VAR_mgmt_allow` (JSON); a site without connections sets those itself. `ghosts_api`: where
  enclaves' `ghosts-client` hosts may report, as `address[/prefix][:port]` (the GHOSTS API, e.g.
  `192.0.2.20:5000`; `GRAYSPACE_GHOSTS_API` in the environment file). A spec is a builder's, so its
  `api_url` or `api_host` gets a rule only when it is one of these; otherwise the hosts get none,
  and validation warns (`GHOSTS_API_NOT_ALLOWED`).
- **Only isolated connections for non-admins** (contract 1.29). Builders and users see only the
  Proxmox connections at `enforce` (`GET /api/v1/platform` leaves the others out), and can't put a
  deployment on another: a placement naming one is refused as unknown, and without a placement a new
  deployment goes to the default connection if it enforces, else the first that does, else it is
  refused. Admins (and the service token) see and use every connection. Simulated deployments have
  no management network, so there the rule doesn't apply. A deployment already on such a connection
  keeps running; only an admin can change its placement or options.
- **Applied by the core deploy.** The core's Terraform (`terraform/mgmt_firewall.tf`) makes the
  deployment's cluster IP sets and security groups (`<environment_id>-mgmt`, `-exp`, `-prom`,
  `-dsk`, `-egress`) and the core guests' rules. Enclave instances render the mode and groups from
  the core's state (`services/mgmt_firewall.py`), and a core deploy that turns the firewall on,
  changes the mode or turns it off re-applies every live instance whose inputs change (after the
  core when turning it on, before when turning it off, since Proxmox keeps a group a guest names).
  `task apply` applies the core only: deploy from the UI or `POST /api/v1/core/deploy` to bring
  the enclaves along. Turning it on changes running guests live, without a restart.
- **The IP filter** (enforce): each guest may send only from its management address, which the
  module writes into the guest's `ipfilter-net<N>` from the address the guest reports (the one the
  jobs' `mgmt_ips` use). It follows the DHCP leases: every minute
  (`MGMT_IPFILTER_REFRESH_SECONDS`, 0 to turn it off), and before every Ansible run, the worker
  reads each running guest's management address from Proxmox (the container's, or the guest
  agent's, by the management NIC's MAC) and, when it has changed, replaces the old one in the
  guest's set and in the core's cluster sets (`-rtr`, `-prom`). That is what the next plan reads, so
  Terraform sees no change. A guest whose set holds no address yet has its IP filter off until the
  next apply.
- **The egress window.** Guests need the proxy and the resolver only while Ansible installs
  packages, and a trainee with root who could reach the proxy would reach the real internet
  through it. So `management_allow` and direct 80/443 (for installs without a proxy) are in the
  egress group, every rule off: jobs that run Ansible open them for the run and close them after,
  whatever happens, and `task configure` does the same (`scripts/mgmt_egress.py run --
  ansible-playbook main.yml`; `scripts/mgmt_egress.py close` after a crash). A worker closes a
  window a crashed job left open when it starts. Outside a job a guest reaches nothing on
  management; a `ghosts-client` host keeps its GHOSTS API.
- **Checks.** Preflight errors without `management_sources`, and while the datacenter firewall is
  off it errors under enforce (nothing would apply the rules) and warns under audit. A
  connection's Test (Admin > Platform) checks the datacenter firewall and that the credentials have
  `Sys.Modify` on `/` and `VM.Config.Network` on `/vms`. Under enforce, an enclave's check stage
  verifies from one host per site that Prometheus and the edge's SSH don't answer over management.
- **The datacenter firewall** must be on, and turning it on is an admin's step when preparing the
  cluster, never GraySpace's (docs/install.md, Prepare Proxmox).

## Building a deployment: the draft and the rollout

A deployment's **draft** is what it should have: a core (version, scope, whether to configure)
and the enclave instances (slug, version, prefix). The UI's builder saves it; nothing changes
until it is deployed. Under the deployment's base URL:

| Route | |
|---|---|
| `GET /api/v1/draft` | The saved draft. Before anyone saves one, a draft of what is deployed (`adopted: true`) |
| `PUT /api/v1/draft` | Save it; unknown versions, enclaves and repeated prefixes are refused (422) |
| `GET /api/v1/deploy/plan` | What deploying would do, the stages in order, `problems` that stop it, and the node's capacity |
| `POST /api/v1/deploy` | Queue a **rollout** job (build access) |

The UI's builder (Build, and Configuration once the core is live) edits the draft in five steps:
Core, Enclaves (each spec in a form or as YAML; the form asks for the `role_vars` of the roles its
hosts use, once per role, since every host with a role reads the same values; a host's Vars button opens its own values over them, and its Login button its login user), DNS (the enclaves' `dns`), Certificates (their
`tls`) and Review & deploy. Before the core is deployed, it checks enclaves against the draft's
core version with `POST /api/v1/enclaves/{slug}/validate?core=<version>&scope=<scope>`.
Review lists, under each enclave the plan creates or replaces, what its instance is made of: each
site's edge router (uplink addresses and the core routers they attach to, its address on each
segment, NAT or routed), the hosts with their roles and planned addresses, the DNS domains and
records, and the certificates; a long list shows its first rows and a **Show all** toggle. The
sites, hosts and addresses are the validation's `preview`, the allocation as planned now: the
create job allocates again, and gets other addresses only if something took these in between. An
instance the plan keeps has the same list folded, with a link to its page for what it has.

A rollout's stages are `destroy:<id>` for the instances the draft no longer has (or has at
another version, or that failed), then `base` when the draft's core differs from the deployed one,
then `create:<id>` for each instance to build. Each stage runs a child job (`destroy_instance`,
`deploy_base`, `create_instance`) with its own record and log; the rollout's `children` lists them
and `GET /api/v1/jobs?parent=<id>` returns them. It stops at the first child that fails; retrying
the rollout resumes there, the child at the stage it failed. Cancelling it cancels the running child.
The rollout's page (and Review, under Details) shows the log of the step it is at and moves on with
it; a step's Log button shows that step's log in place, and the deploy's own log lists what it did.

`GET /api/v1/jobs/{id}/progress` is what a job has made of each guest so far, as a tree: the core, its
ISPs, their routers and services; an enclave and its hosts; for a rollout, a branch for each stage
that builds something. A guest is `pending`, `creating`, `created`, `configuring`, `done` or
`error` (with what Terraform or Ansible said). It is read from the job's output as it is printed
(`services/progress.py`: Terraform's `<address>: Creating...` and `Error:` blocks, Ansible's task
results and play recap), so it says what the log says: the plays run their hosts freely, so a guest
being configured has a count of tasks, not a share, and an error can turn into done when the apply
is tried again. Kept beside the job's log (`<data>/jobs/<id>.progress`).
A job's page shows it as a tree above the steps: the core and each enclave, an ISP or a site as one
row with its count until it is opened or one of its guests fails, each guest coloured by its state.
Choosing a guest shows the lines of its job's log that name it.
A rollout carries out the plan of the draft it deployed, so it resumes only while the draft is still
that one (who saved it and when don't count): after the draft changes, a retry is refused and Deploy
plans the draft as it is. The same goes once the core or an instance has been destroyed since: the
retry would resume at a stage whose work is gone. The plan's `resumable_rollout` names the last
rollout while it can be retried. Review shows a failed rollout only then: one Retry can't help is
left to Jobs.

The deployments list and the header say what a deployment is doing: Deploying (a rollout or a core
deploy), Destroying, Configuring, Adding enclave or Removing enclave (an instance's job started on
its own), from the summary's `active_job`, which is the job as it was started: during a rollout the
rollout, not the job of the stage it is at (contract 1.40). Once something is deployed and the saved
draft differs from it, they add **Changes pending**, and Review says so in place of the last
deploy's result. The list can lag a change by up to 25 seconds; Review reads the plan itself.

A deployment can retry a failed rollout by itself: its `auto_retry` option (Settings, or when it is
made; off unless set) and `auto_retry_attempts` (2, at most 5). Both change at any time, also while
a job runs: they are exported in the deployment's environment file (`GRAYSPACE_AUTO_RETRY`,
`GRAYSPACE_AUTO_RETRY_ATTEMPTS`, which an adopted tree sets in its own file) and read when a rollout
fails. The retry is the job a person's Retry would make, by `auto-retry`, with its `retry_number`
and `retry_limit`, and it waits, queued, until its `not_before`: a minute after the first failure,
five after later ones. While it waits, deploys and core jobs answer 409 as for any queued rollout,
the deployment's other jobs wait behind it, and Cancel stops it; its page counts down. Not retried:
a cancelled rollout; one past its limit (a person's Retry starts the count again); a failure at a
check (the platform preflight, the guard, an enclave's validation), which needs a change first; and
a rollout that no longer applies, because the draft changed or something was destroyed since. That
last one is checked again when the wait is over, and the retry then ends cancelled, saying why. A
rollout interrupted by a restart of its backend is retried the same way.

A core deploy that fails after it started making guests (at apply or configure) leaves a core that
is deployed, if incomplete: the deployment opens on its overview, which says the last core job
failed and leads to the rollout to retry, and Destroy removes what was made. A failure before that
(preflight, the guard) deploys nothing.

Only instances the draft **manages** are ever destroyed: those rollouts created, and the ones the
first draft was made from. An instance stops being managed when it is destroyed, by a rollout or
not. Instances made outside it (by GHOSTS, or `POST /api/v1/instances`) are
listed as `unmanaged` and left alone; a draft prefix that one of them uses is a problem.

### Reset changes

Runtime changes (traffic shaping, interface zones, backbone interfaces shut down, DNS domains and records,
certificates issued and revoked) are tracked, with who made each and when.
`GET /api/v1/changes` lists the ones since the active core preset; `POST /api/v1/changes/discard`
(Reset changes, operate access) undoes them back to that preset. A certificate issued is revoked; one revoked
stays revoked, since a CA can't take a revocation back. An instance's runtime actions are its own:
`POST /api/v1/instances/{id}/actions {"action": "reset"}` clears the link conditions actions set,
brings up the links they took down, deletes the DNS records they added and starts stopped hosts.
`POST /api/v1/reset/quick` and the `/api/v1/scenarios/changes`, `/scenarios/mutations/count` and
`/scenarios/discard-changes` routes are deprecated in favor of `/changes`.

### Presets

A preset is a named set of runtime changes, applied after a reset (`services/presets.py`; the web
UI's side is in docs/web-app.md, Presets). A preset belongs to a core version and is the
server's: every deployment on the version sees it. It is a list of actions in the shape
`POST /api/v1/core/actions` takes: `link.condition`, `interface.zone`, `interface.down` (target `hostname:interface`:
one end of a backbone link, or a router's customer network, whose answer names the enclave instances it cuts off), `dns.domain.create` and `dns.record.set`. Every change to the core is made by
`services/base_changes.py`: the web UI's routes (links, interface zones, DNS) turn their
request into one of these actions, `POST /api/v1/core/actions` (operate access) takes one directly
(`link.clear` and `interface.up` too; the Interfaces tab's port button uses it), and applying a preset replays them,
so a preset does what the UI does.

| Route | Access |
|---|---|
| `GET /api/v1/core/presets[?core=<version>]`, `GET /api/v1/core/presets/{name}` | read |
| `POST /api/v1/core/presets` (save the tracked changes), `PUT`, `DELETE /api/v1/core/presets/{name}` | build |
| `POST /api/v1/core/presets/{name}/apply` (`none`: the core as deployed) | operate |

The draft names one (`core.preset`; contract 1.8). The rollout adds a `preset` stage after the
core when the draft's preset differs from the one active or the core was just built. A null preset
leaves runtime changes alone.

**Enclaves have no presets** (contract 1.19). An enclave is what its spec builds: a variant of one
is another enclave. An instance's actions (link conditions, DNS records, stopping hosts) are live
changes, and its reset undoes them. The draft's `enclaves[].preset` is deprecated and ignored, the
`/api/v1/enclaves/{slug}/presets` and `/api/v1/instances/{id}/presets` routes are gone, and a
rollout planned before skips its `preset:<id>` stages. Files that were saved in
`<data>/slices/<slug>/presets/` are ignored; delete them if you like.

**Retired core versions.** `grayspace/2026.10` was retired with its clients; `grayspace/2026.11`
is the same internet without them, so its routers, links, DNS servers and CAs, and the presets that
name them, are unchanged. A draft or preflight that names 2026.10 says what replaces it. Core presets
stay where they were saved: move them to the new version on the server, e.g.
`mv <deployments root>/presets/grayspace/2026.10 <deployments root>/presets/grayspace/2026.11`
(`/data/deployments` in the container; `deployments/` in a checkout). A preset that has a
`client.move` lists it in its `problems`; applying it applies the rest and reports that action as an error.

### The enclave library

Enclaves are stored per deployment. To share one, a builder **publishes** it to the server's
library, and any deployment **adds** a published version, which copies it into that deployment's
own store (contract 1.47; `control/library.py`, `control/library_api.py`). The copy is the
deployment's: drafts, rollouts and instances use it as any stored enclave, and nothing that
happens to the source or to the library afterwards reaches it.

The library is the control plane's, at `<deployments root>/library/enclaves/<slug>/`: an index of
numbered versions (who published each, when, a note, the core version it was valid on, the
deployment it came from) and a copy of each spec. Workers never read or write it. Files are 0600
in 0700 directories, every change holds one lock, and a file that can't be read is a 503, not an
empty library. A version's number is never used again, also after it is unpublished.

| Route (at the server's root) | Who |
|---|---|
| `GET /api/v1/library/enclaves`, `/{slug}`, `/{slug}/versions/{number}` (with the spec) | anyone signed in |
| `POST /api/v1/library/enclaves {deployment, slug, version, publish_as, note}` (`?dry_run=true`) | builders and admins with build access to the deployment |
| `POST /api/v1/library/enclaves/{slug}/versions/{number}/use {deployment, store_as}` | build access to the deployment |
| `DELETE /api/v1/library/enclaves/{slug}/versions/{number}`, `DELETE /api/v1/library/enclaves/{slug}` | its publisher, admins |

**Publishing** takes a spec the deployment has stored (the latest version unless one is named).
The server reads it from the deployment's worker, as the caller, and has the worker check it
against the deployment's core (its draft's) alone: what live instances hold and the node's
capacity are left out (`POST /enclaves/{slug}/validate?core_only=true`). It must have no errors
there (422 with the findings otherwise), and that core is recorded with the version, since a spec
names ISPs, locations, DNS servers, CAs, images and roles that another core may not have. Whoever
publishes a slug first is its publisher; new versions of it are theirs and admins' to publish
(`publish_as` publishes a spec under another slug than its own, e.g. a renamed copy as the next
version of the enclave it was made from). The same content isn't published twice (409).

!!! warning "A published spec is shared with every user"
    Everyone who signs in can read a published spec, with its `role_vars` and its containers'
    `env` as they are. A dry run (`?dry_run=true`, which the UI's Publish form does first) lists
    in `sensitive` the variables that look like secrets (a name with password, secret, token, key
    or credential) or like addresses of the site (a URL or an IP address in the value), without a
    secret's value. It is a warning: nothing is refused for it.

**Adding** a version stores it through the deployment's own `PUT /api/v1/enclaves/{slug}`, as the
caller, with where it came from (`?library=<slug>@<number>`). That goes in the store's index beside
the spec, so the spec and its hash are what was published, and `GET /api/v1/enclaves` returns it
as the enclave's `library`. The answer has the stored `version`, which the draft pins. A newer
version of the same published enclave goes on top of the copy. A slug the deployment has for
anything else is refused (409): `store_as` names another, and since the slug is part of the spec,
the renamed copy has another hash than the published one. In the builder a copy is read-only;
Customize makes an enclave of the deployment's own from it under a new slug.

**Unpublishing** removes a version, or the enclave, from the library only. Copies stay. Admin >
Enclave library lists what is published, by whom and from where. Publishes, copies and unpublishes
are in the audit log with what they did.

### The Player view

A deployment with the Player option has a Player view of its own, defined in its draft
(`player`, contract 1.10; the builder's Player view step) and made in its own Terraform workspace,
`terraform/player/` (`services/player.py`):

```json
"player": {
  "view_name": "abc-grayspace", "description": "Exercise Bravo",
  "applications": [{"name": "VMs", "template_id": "e4698c62-..."}, {"name": "Chat", "url": "https://chat.example"}],
  "teams": [{"name": "Blue", "role": "View Member", "applications": ["VMs", "Chat"]}, {"name": "Red", "applications": ["VMs"]}],
  "default_team": "Blue",
  "assign": [{"scope": "base", "teams": ["Red"]}, {"scope": "enclave:mb", "teams": ["Blue"]}],
  "guests": [{"name": "lum-chi", "teams": ["Blue", "Red"]}, {"instance": "mb", "name": "ws", "teams": ["Red"]},
             {"instance": "mb", "name": "hq", "site": true, "teams": []}]
}
```

- **Guests** are core hostnames (routers, core services, `prometheus`), or an enclave's hosts and sites as its spec names them: a counted host is every copy,
  a site its edge router, whatever the instance's prefix.
- **Rules** (`assign`, contract 1.15) give every guest of the core (`base`) or of an enclave
  instance (`enclave:<prefix>`) to teams, including hosts a spec adds later. A guest in `guests`
  has the teams it names instead (`"teams": []` leaves it out); the builder lists only the guests
  that differ from their rule. A host or site the spec marks `crucible: true` also goes to
  `default_team`, unless `guests` names it.
- **Teams** get the view's applications in the order they list them. The Crucible connection's
  service user is admin of the view, through a team of its own, `Admin`. Nobody else is put on a
  team: who joins which team is for Player (or Scenario Builder).
- **The rollout** applies it in a `player` stage, last, once every VM exists, and whenever the
  draft's view changed or the core or an instance was rebuilt (VM IDs change). A draft without
  `player` removes the view, first. A core destroy removes it first too; an instance job outside a
  rollout updates it (`POST /instances`, `DELETE /instances/{id}`).
- **Desktops** (hosts of a catalog image with the `desktop` feature: `grayspace-desktop`,
  `grayspace-kali-desktop`) open in GraySpace's desktop page in a new tab, not in Proxmox's
  console, which for a container is a text terminal: their Player VM's `url` is
  `<GRAYSPACE_PUBLIC_URL>/d/<deployment>/desktop/<hostname>` (base path included), not
  embeddable. The page has no header or navigation; signed out, it goes straight to Keycloak when
  the server signs in there (with Player in the same realm, without a prompt) and comes back.
  Without `GRAYSPACE_PUBLIC_URL` desktops keep the console, and the stage says so.
- **Who opens a desktop** (contract 1.36; `control/desktop_access.py`): anyone with `operate` on
  the deployment, and a member of a Player team that sees it, who needn't be the deployment's
  member: a Keycloak account (Player's user ID is its subject, so GraySpace must sign in through the
  realm Player uses), on a team Player's API puts them on in the view
  (`GET /users/{subject}/views/{view}/teams`, with the Crucible connection's account). The teams
  that see each desktop are what the `player` stage applied (`desktops` in `GET /api/v1/player`);
  a VM's teams changed in Player itself don't count until the next apply. Answers are kept a
  minute. Such a trainee opens only that desktop's websocket: the deployment isn't in their list,
  its other routes are 404, and each desktop they open is in the audit log.
- **What the step offers:** `GET /api/v1/player/guests` (the core's guests by group and ISP, the
  draft's enclaves with their hints), `/player/templates` (Player's application templates),
  `/player/roles`; `GET /api/v1/player` is what was applied (`<data>/player.json`).
- **Before this workspace** the core's Terraform module made the view (`modules/crucible`, one team Blue with
  every core guest, enclave guests through `terraform/slice/crucible.tf`). A deployment that still
  has it gets a draft `player` reproducing it; the first rollout destroys the old view (and the
  instances' registrations in it) through the provider's delete path, and makes this one. Applies
  refresh: the provider (2.7) manages a view's teams and applications as a whole, so it must see
  what was changed in Player itself (2.5.0 panicked reading a view back, and never refreshed).
  Destroys skip the refresh, as does that of a core whose state still holds Crucible resources.
  Teams and applications go to the provider in name order, as it matches them by position.
  An apply that adds applications runs twice: first with teams given only instances of the
  applications the view already has (`instance_applications`), then in full, as the provider (2.7,
  2.8) adds an instance of an application made in the same apply with an empty ID ("invalid UUID
  length: 0").

## How it runs

The server is a control plane (`grayspace-web/backend/control/`, `uvicorn control.main:app`). It
runs each deployment as its own backend process, the same backend a single-deployment GraySpace
runs, on a unix socket. The control plane keeps the registry, restarts workers that exit, and
forwards each deployment's routes to its worker.

Everything a deployment has is in its directory under the deployments root (`/data/deployments`
in the container, `deployments/` in a checkout, `aspire/.data/deployments` under `task dev`):

```
deployments/
  default                  the default deployment's ID
  locks/<proxmox host>.lock
  platform.json            the Proxmox and Crucible connections; platform-secrets.json their secrets
  presets/<base>/<version>/ core presets, shared by the deployments on each version
  <id>/deployment.json     the record
  <id>/secrets.json        write-only settings (the router password)
  <id>/environment         generated environment file (sources the site's)
  <id>/work/               the deployment's GraySpace tree: Terraform state, tfvars, inventory,
                           .ssh/, slice and image state, terraform/grayspace-data/
  <id>/run/                the worker's socket, log and pid, and the commands its jobs are running
```

The work tree is a copy of GraySpace's code (`scripts/sync-worktree.sh`). The copy is refreshed on
every worker start and leaves state and generated files alone, so the usual tasks work in it too:

```bash
cd deployments/abd/work && task plan
docker compose -f container/compose.yaml exec -w /data/deployments/abd/work grayspace task plan   # in the container
```

### An existing deployment

With `GRAYSPACE_ADOPT_PATH` set, the control plane **adopts** that single-deployment tree as the
default deployment on its first start (no deployments yet), under the tree's own
`TF_VAR_environment_id`. The Aspire AppHost's deployment mode adopts the checkout this way. An
adopted tree keeps its own environment file, state and data where they were. The control plane
never refreshes or deletes it; `DELETE` only forgets it. The tree is then listed in
`forgotten-trees.json` in the deployments root, and neither the control plane nor the container adopts
it again while its Terraform state has nothing; once it has resources again (`task apply` there), the
next start adopts it and drops the entry. The start logs why it skips a listed tree; removing the
entry adopts it at the next start.

A new installation starts with no deployments, and the first one made becomes the default. The
container adopts only an earlier installation's `/data/work`, and only when its Terraform state has
resources and there are no deployments at all. An adopted `/data/work` stays its deployment, and the
entrypoint still refreshes that tree's code while a record points at it. To bring a checkout's
deployment into the container, see [Move an existing deployment into the
container](install.md#move-an-existing-deployment-into-the-container).

### One job at a time per cluster

Proxmox applies SDN changes cluster-wide. Every deployment on a cluster therefore takes the same
lock, `locks/<proxmox host>.lock`, for its jobs: core deploys, configures and destroys, and enclave
instances. A long core deploy in one deployment holds up the other deployments' jobs on that
cluster until it finishes. Deployments on different clusters run their jobs in parallel.

Generated environment files set `GRAYSPACE_LOCK_FILE` to the cluster's lock, so `task apply` in a
work tree waits too, as does an earlier container's adopted `/data/work` (its `.environment` is the
entrypoint's). An adopted checkout's own `.environment` doesn't set it. Until you add
`export GRAYSPACE_LOCK_FILE=<deployments root>/locks/<proxmox host>.lock` there, `task apply` in that
checkout doesn't wait for the API's jobs, and `GET /api/v1/deployments` warns about it.

Deployments the control plane runs also set `TF_VAR_write_home_ssh_key=false`, because they share
a user and would overwrite each other's `~/.ssh/terraform_key`. Each one's key is in its work
tree's `.ssh/`.

## Development

`task dev` runs the control plane with two simulated deployments, `dev` and `dev2`. Set
`GraySpace:Deployments` in `aspire/GraySpace.AppHost/appsettings.json` to change the list. Each
worker simulates the topology and has its own data. The router-metrics simulator follows the
first deployment's stopped guests.

```bash
curl -H 'Authorization: Bearer dev-token' localhost:8000/api/v1/deployments
curl localhost:8000/deployments/dev2/api/v1/topology/routers
```

The debugger attaches to the control plane, not to the workers it starts. To debug one worker,
set `GRAYSPACE_WORKER_DEBUG=<id>:<port>`, which runs that worker under `debugpy`
(`pip install debugpy`), and attach to the port.
