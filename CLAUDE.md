# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

GraySpace is an internet backbone simulation and modeling system that creates a multi-provider network with BGP/OSPF routing. The topology (ISP relationships, router topologies, and network services) is a graph defined in CSV files. The infrastructure is deployed via Terraform to Proxmox (LXC containers) and configured with Ansible.

## Architecture

The core (the provider network GraySpace builds: ISPs, routers, links and core services such as DNS and CAs) was called the base. Since contract 1.26 the API says core (`/api/v1/core`, a draft's `core`, `core_jobs`, `last_core_job`), with the `base` names as deprecated aliases until 2.0; values keep theirs (the `base` rollout stage, job kinds such as `deploy_base`, the `base` Player scope and DNS origin). CLI flags and file names still say base (`BASE=`, `--base`, `bases/`, `base_jobs.py`).

### Data Flow

1. **Topology CSVs** (`bases/<name>/<version>/*.csv`, e.g. `bases/grayspace/2026.11`) define the network as nodes (ISPs, Routers, CoreServices, Locations, Images) and relationships (router-to-router links, OPERATED_BY, LOCATED_IN, HOSTED_BY). Everything else on the simulated internet is an enclave: the core's clients (`clients.csv`, `client_of.csv`) were retired with `grayspace/2026.10`, and the loader refuses a directory that still has them
2. **scripts/generate_tfvars.py** loads a core version's CSVs through `scripts/topology.py` and generates `terraform.tfvars.json` with deployment scope (full or tier1)
3. **Terraform** provisions LXC containers on Proxmox using the generated tfvars, creates SDN networks, and outputs Ansible inventory files
4. **Ansible** configures routers with FRR (BGP/OSPF), sets up monitoring (Prometheus, which the web app reads), and configures services

### Key Components

**Topology Model** (`bases/<name>/<version>/*.csv`, loaded by `scripts/topology.py`):

- Nodes: Router, ISP, CoreService, Location, Image
- Relationships: router-to-router links in `connections.csv`, typed per row as INTERNAL_LINK, PEERS_WITH or PROVIDES_TRANSIT_TO (with IP assignments and OSPF areas); OPERATED_BY (router-to-ISP); LOCATED_IN (router-to-location); HOSTED_BY (core service-to-router)
- Each CSV header declares its columns' names and types (`hostname:ID(Router)`, `asn:int`, `roles:string[]`); loading validates references, IDs and types
- See `docs/graph_model.md` for detailed schema

**Terraform** (`terraform/`):

- `main.tf` - Core infrastructure (SSH keys, the management container: prometheus)
- `routers.tf` - Router LXC containers with dynamic network interfaces
- `networks.tf` - Proxmox SDN zones (simple and VLAN) and vnets for interconnecting routers
- `lxc_services.tf`, `vm_services.tf`, `oci_services.tf` - Service deployment for different container types
- `vars.tf` - Input variables loaded from `terraform.tfvars.json`
- Variables loaded from `terraform.tfvars.json` (generated) and environment variables (TF_VAR_*)

**Slices** (`docs/slices.md`): additions at the edge of the core (sites, internet hosts, DNS, certificates), built as instances from a spec:

- `grayspace-web/backend/services/slices/` - spec resolution and allocation (`plan.py`), file store (`store.py`), rendering (`render.py`), job runner and stages (`runner.py`, `stages.py`); shared by the API and `slicectl.py` (the CLI behind `task slice:*`)
- `terraform/slice/` - one workspace per instance (`crucible.tf` registers its guests in the core's Player view, from the core state's `crucible` output); `terraform/images/` - one download per image across instances
- `ansible/slice.yml` (per-instance inventory in `ansible/slice-inventory/`, never `ansible/inventory/`), `ansible/slice-attach.yml` (routed sites' BGP neighbors on core routers), roles in `ansible/roles/` (catalog metadata in `meta/grayspace.yml`; they read their variables from `gs_role_vars`, the fact `grayspace-host`'s `facts.yml` makes of the enclave's `role_vars` and the host's own, never `slice_role_vars`; a variable with `per_host: false` is the enclave's alone)
- `images/images.csv` - the slice image catalog; `examples/slices/` - example specs, validated against every shipped core version by the backend tests
- `scripts/with-node-lock.sh` (one flock for apply, destroy, configure and jobs), `scripts/converge.sh` (plan to a file and apply it until `plan -detailed-exitcode` is 0), `scripts/check_slice_attachments.py` (core guard)

**Deployments** (`docs/deployments.md`): one GraySpace runs several deployments (a core and its enclaves each, own `environment_id`), on one Proxmox cluster or several:

- `grayspace-web/backend/control/` - the control plane, `uvicorn control.main:app`: the registry (`/api/v1/deployments`, `registry.py`), one backend worker (`main:app`) per deployment on a unix socket (`supervisor.py`, settings from `worker_env.py`), and forwarding of `/deployments/{id}/...` to it (`proxy.py`); un-prefixed `/api` and `/ws` reach the default deployment (deprecated alias)
- Each deployment lives in `<deployments root>/<id>/` (`deployments/` in a checkout, `/data/deployments` in the container): record, write-only secrets, a generated environment file that sources the site's, and a work tree (`work/`, refreshed by `scripts/sync-worktree.sh`) with its own state, inventory, keys and data. With `GRAYSPACE_ADOPT_PATH` (the Aspire AppHost's deployment mode sets it to the checkout), that tree is adopted as the default deployment on first start; the container adopts only an earlier installation's `/data/work` with live state and no deployments at all (a new installation starts empty, the first deployment made is the default), and `container/entrypoint.sh` refreshes `/data/work` only while a record points at it
- Logs and health: workers' output goes to `run/worker.log` and the control plane's output, prefixed `[<id>]` (`control/worker_log.py`, `GRAYSPACE_WORKER_LOG_STDOUT`); the control plane logs a worker that stops and starts answering once each (`control/reachability.py`). Files under the deployments root that can't be read or written raise `store.StorageError` (a missing one is empty), which is a 503, never an empty file: users and sessions are read-modify-write, so an empty read would be saved over the accounts. `control/storage_health.py` writes a probe file at start and every minute and logs changes; `/health/live` (the container's `/health`, 200 always) says `storage`, `/health/ready` is 503 while it fails
- Jobs on one Proxmox cluster share `locks/<proxmox host>.lock` (`GRAYSPACE_LOCK_FILE`): SDN applies are cluster-wide
- The draft and the rollout (docs/deployments.md, Building a deployment; `services/rollout.py`, `routers/rollout.py`): `PUT /api/v1/draft` (core and enclave instances), `GET /api/v1/deploy/plan`, `POST /api/v1/deploy` queues a `rollout` job whose stages (`destroy:<id>`, `base`, `create:<id>`) each run a child job inline under the node lock; it stops at the first failure and its retry resumes there, while the draft is the one it deployed and nothing was destroyed since (after a change or a destroy, deploy instead; `resumable_rollout` in the plan, `rollout.not_resumable`). A job's progress per guest (`services/progress.py`, `GET /api/v1/jobs/{id}/progress`) is parsed from the Terraform and Ansible lines its commands print (`JobContext._line`), from the stage that makes or configures the guests; simulated jobs print such lines (`progress.simulate`). A core deploy that fails at apply or configure reads the tfvars as its refresh stage would (`base_jobs.show_partial`), so the core counts as deployed and the overview, with Destroy, opens. With a deployment's `auto_retry` option (`GRAYSPACE_AUTO_RETRY`, `GRAYSPACE_AUTO_RETRY_ATTEMPTS` in its environment file, read at each failure: no restart), a failed or interrupted rollout queues its own retry (`rollout.auto_retry`, `runner.AFTER_FAILURE`), which waits queued until its `not_before` (`runner._wait_to_start`; 1 minute, then 5) and is cancelled if it no longer applies. Only instances the draft manages (`<data>/rollout.json`) are destroyed. Runtime changes are tracked with who made them (`X-Grayspace-User`, `services/request_user.py`; `GET /api/v1/changes`) and Reset changes is `POST /api/v1/changes/discard`; an instance's own actions reset with `{"action": "reset"}`
- Presets (docs/deployments.md, Presets; `services/presets.py`, `services/base_changes.py`, `routers/presets.py`): named sets of runtime changes to the core, applied after a reset. They belong to a core version and are the server's (`<deployments root>/presets/<base>/<version>/`, `PRESETS_PATH`), as lists of actions; every core change, from the UI's routes, `POST /api/v1/core/actions` or a preset, goes through `base_changes.apply()`. The draft names one (`core.preset`) and the rollout applies it in its `preset` stage. Enclaves have no presets (contract 1.19: a variant is another enclave; `enclaves[].preset` is ignored, an old rollout's `preset:<id>` stages are skipped). They replaced the scenarios; `/api/v1/scenarios/changes`, `/mutations/count` and `/discard-changes` remain as deprecated aliases
- The enclave library (docs/deployments.md, The enclave library; `control/library.py`, `library_api.py`, `/api/v1/library/enclaves` at the root): enclaves published for every deployment, the control plane's alone in `<deployments root>/library/enclaves/<slug>/` (an index of numbered versions and each spec; 0600 in 0700 directories, one lock, `StorageError`; numbers are never reused). Anyone signed in lists and reads; builders and admins publish a spec of a deployment they can see (`library:publish`; read from its worker and validated there with `core_only` on the draft's core; `?dry_run=true` returns `library.sensitive`, what looks like a secret or a site address); a slug's first publisher and admins (`library:manage`) publish new versions and unpublish. `.../versions/{n}/use` copies a version into a deployment's store through the worker's `PUT /enclaves/{slug}?library=<slug>@<n>` (`proxy.call`, build access): the origin goes in the store's index beside the spec (`store.put_slice(spec, library)`, `SliceSummary.library`), never in the spec, and a slug holding anything else is a 409 (`store_as` renames, which changes the hash). Builder: `pages/builder/Published.tsx` (copies are read-only, Customize); Admin > Enclave library. Routes tell the audit log what they did with `audit.annotate`
- Admin > Deployments (docs/deployments.md, Admin: every deployment; `pages/admin/DeploymentsPage.tsx`, `control/api.py`): every deployment with its owner, state, job and lock, and what only admins do, each checked server-side and audited with a `detail` (`audit.annotate(request.scope, detail=...)`): `owner` on the deployment's PATCH (a builder or admin; the owner before stays as a member), `DELETE ?force=true` when the worker doesn't answer (`registry.state_problems`: every `terraform.tfstate` under the work tree must be readable, unlocked and without resources; the worker is stopped and they are read again before anything is deleted), and `POST /api/v1/deployments/{id}/jobs/{job}/force-cancel` (the worker's cancel, 6 seconds, then a worker restart; `Runner.start` marks the job cancelled). A job's commands run in their own sessions, so a worker that is killed or crashes leaves them running without the node lock: each is listed in `<id>/run/commands/<pgid>` (`services/commands.py`, `GRAYSPACE_JOB_COMMANDS`) and `supervisor.stop_commands` interrupts, then kills, what is still listed when a worker is gone and before the next starts. The node lock's holder writes `{deployment, job, pid, since}` (the CLI: `command` in place of a job) into the lock file after taking it and empties it on release (`runner.node_lock`, `scripts/with-node-lock.sh`; opened without truncating, so a waiter leaves it); `GET /api/v1/nodes` reports it as `lock` only while the lock is held and the record's process lives
- What deployments allocate (docs/deployments.md, What deployments allocate; `services/usage.py`): one calculator of `{guests, cores, memory_mib, disk_gib}`, for the deployed core (routers and Prometheus at the sizes the `.tf` files set, which `tests/test_usage.py` reads from them; DNS servers and CAs from the tfvars) plus each live instance's allocation (`plan.required_capacity`), used by the core preflight's capacity check too. The worker's summary has it as `usage` (simulated deployments as well: it reads the tfvars and instance records), `DeploymentSummary.usage` and `GET /api/v1/nodes` (`usage` by deployment, null when its worker didn't answer: unknown, never zero; `capacity.filestore*` from `probes.filestore`) carry it, and Admin shows it: the Allocated column of Deployments, and a connection's Resources on Platform (`NodeResources`), beside the node's actual use from Proxmox. Allocations, not use, and no quotas
- Platform connections (docs/deployments.md, Platform connections; `control/platform.py`, `platform_api.py`, `probes.py`): admins define Proxmox clusters (host, credentials, nodes with storage and bridges) and Crucible instances once, in Admin > Platform (`/api/v1/platform`, `platform:manage`); a deployment's `placement` names a connection and node, and `options.player` a Player view. `<deployments root>/platform.json` and `platform-secrets.json` (0600). Its environment file sources the site's, unsets the site's Proxmox and Crucible settings and exports the connections'. The site file is imported once as the connections named `site`, and older records are migrated (`migrate_records`)
- Reaching management through a tunnel (docs/deployments.md, Reaching management through a tunnel; `services/mgmt_net.py`): a Proxmox connection's `management_proxy` (`socks5://host:port`, no credentials, contract 1.35) is exported as `GRAYSPACE_MGMT_PROXY`, which the worker's SSH (paramiko `sock=`), Prometheus (httpx with socksio), desktops (`websockets.connect(sock=)`) and port checks use, and as `ANSIBLE_SSH_ARGS` (`ansible.cfg`'s `ssh_args` plus a ProxyCommand through OpenBSD netcat, `nc -X 5`, in the image; a test keeps the two in step). For a server that reaches the cluster only over HTTPS: a wstunnel client beside it (the Helm chart's `mgmtTunnel`), its server on management behind the node's nginx. The Proxmox API is reached directly as before
- The Player view (docs/deployments.md, The Player view; `services/player.py`, `routers/player.py`, `terraform/player/`): the draft's `player` section (applications, teams, which core and enclave guests each team sees; a spec's `crucible: true` is a hint to the default team) is applied in its own workspace by the rollout's `player` stage (last; first when removed), with a refresh: provider cmu-sei/crucible 2.7 manages a view's teams and applications as a whole (inline mode) and matches them by position in name order, so the module sorts them (2.5.0 panicked reading a view, and logged in to Keycloak on every API call, which locked out the service account); destroys skip the refresh. Desktop hosts (image feature `desktop`) get a Player VM `url` of GraySpace's own desktop page, `<public address>/d/<deployment>/desktop/<hostname>` (`player.desktop_url`, the control plane's `settings.public_address` passed to workers as `GRAYSPACE_PUBLIC_ADDRESS`), opened in a new tab (not embeddable), instead of Proxmox's console; the page (`pages/desktop/DesktopPage.tsx`, `RequireAuth sso`) goes straight to Keycloak when signed out and asks `GET /api/v1/deployments/{id}/desktops/{hostname}`. A member of a Player team that sees a desktop opens it without being the deployment's member (contract 1.36, `control/desktop_access.py`, `proxy.through_player`): a Keycloak account whose subject Player's `GET /users/{sub}/views/{view}/teams` puts on one of the teams in `player.json`'s `desktops` (answers cached a minute); only that websocket, audited. The core Terraform module's old view (`modules/crucible`) is migrated away by `player.migrate_legacy`; `destroy_args` checks the state for Crucible resources. A core or instance destroy job's first attempt is always `-refresh=false` (a refresh waits up to the guest agent's 15m `agent.timeout` on any VM without an IP); later attempts refresh unless Crucible is in the state
- Sign-in and access (docs/deployments.md, Sign-in and Access): every request through the control plane needs a session (`POST /api/v1/auth/login`, local accounts in `<deployments root>/users.json`, `control/users.py`, `auth.py`, `accounts.py`), a Keycloak access token for the `grayspace` audience when `GRAYSPACE_OIDC_AUTHORITY` is set, or the service token `GRAYSPACE_API_TOKEN` (acts as an admin). Keycloak (docs/deployments.md, Keycloak; `control/oidc.py`, `/api/v1/auth/oidc/*`, the UI's `/signin/sso`): the server runs the code flow with PKCE and ends in an ordinary `gss_` session handed to the page by a one-time code in the URL fragment; bearer JWTs are checked in `auth.resolve` (signing keys and checked tokens cached); accounts are `source` `oidc`, made by `users.upsert_oidc`, their role mapped from Keycloak's at every use (`GRAYSPACE_OIDC_ROLE_MAP`); tests in `tests/test_control_oidc.py` with a fake Keycloak (`httpx.MockTransport`). Roles admin, builder, user; each deployment has an owner and members with build or use access, and others get 404. The proxy classes every worker route as read, operate, build or delete (`control/access.py` `WORKER_ROUTES`; a test fails if a new route isn't listed) and calls the worker with the service token and `X-Grayspace-User`. `GRAYSPACE_BOOTSTRAP_ADMIN` makes the first admin (one-time password in the log); `task user:create NAME= ROLE=`; the audit log is `<deployments root>/audit.jsonl` (`GET /api/v1/audit`)
- Management isolation (docs/deployments.md, Management isolation; `terraform/mgmt_firewall.tf`, `terraform/modules/mgmt-firewall/`, `terraform/slice/mgmt_firewall.tf`, `services/mgmt_firewall.py`): a Proxmox connection's `management_firewall` (`off`, `audit`, `enforce`; `enforce` for a new connection since contract 1.29, which then needs `management_sources`; older connections without it are off; `TF_VAR_mgmt_firewall`, with `TF_VAR_mgmt_sources` and `TF_VAR_mgmt_allow`) puts the Proxmox firewall on every guest's management NIC (`firewall = true` on that NIC only; unset when off), so users of the simulation can't reach management. The core owns the deployment's cluster IP sets and security groups (`<env>-mgmt`, `-exp`, `-prom`, `-dsk`, `-egress`; group names have at most 18 characters) and outputs `mgmt_firewall`, which enclave jobs read from the core state; a core deploy re-applies live instances when it changes (`stages.sync_mgmt_firewall`). Enforce writes each guest's reported management address into `ipfilter-net<N>` (without it, the IP filter drops a DHCP guest's own traffic). `management_allow` (the proxy, the resolver) and direct 80/443 are in the egress group, all off: jobs that run Ansible open it for the run (`egress_window`), and `task configure` through `scripts/mgmt_egress.py run --`, so outside a job guests reach nothing on management (an enforce run showed a trainee with root browsing through an always-open proxy). Under enforce the IP filter follows DHCP leases (`mgmt_firewall.refresh_ipfilters`, every minute and before each Ansible run), preflight errors while the datacenter firewall is off, and a connection's Test checks it and the firewall permissions. Non-admins see and use only connections at enforce (`platform.restricted`, `isolated`; not in simulation), and a `ghosts-client` host's GHOSTS API gets a rule only when the connection's `ghosts_api` lists it (`GRAYSPACE_GHOSTS_API`; finding `GHOSTS_API_NOT_ALLOWED`). The datacenter firewall is an admin's step: turning it on sets bridge netfilter on every node, and turning it off doesn't reset it

**Ansible** (`ansible/`):

- `main.yml` - Main playbook with plays for routers, core services and prometheus
- `versions.yml` - release binaries (exporters, step-ca): `main.yml`'s first play downloads each once on the controller into `ansible/.cache/downloads/`, and the plays copy them to the hosts. The router and CA plays run with `strategy: free`; packages already present are not reinstalled (no package index download)
- `templates/frr.conf.j2` - FRR routing configuration (BGP, OSPF)
- `templates/dnsmasq.conf.j2` - DNS/DHCP for customer networks
- `templates/prometheus.yml.j2` - Prometheus scrape config for all routers
- `templates/ca-web-ui.py.j2` - each CA's web app, Flask and the standard library only (docs/services.md, Accounts on a CA's Web UI): its own self-registered accounts (SQLite, scrypt, a signed cookie; everything under `/etc/step-ca/web-ui/`), whose users issue, see and revoke only their own certificates; HTTPS on 8443 with a certificate the CA issues to itself and replaces in place (step-ca has 443), port 80 redirecting except for the host itself. GraySpace is its admin (`services/ca_service.py`): the token in `admin.token` is read on the CA inside the SSH command (`curl http://localhost`), it lists every certificate with its `owner`, and what it issues is `grayspace`'s (enclaves noted `enclave <id>`). Revoke is step-ca's (a revocation token; no CRL or OCSP, so it only stops renewal). `tests/test_ca_web_ui.py` renders it and drives it with Flask's test client (skipped without Flask)
- Inventory files auto-generated by Terraform in `ansible/inventory/`

## Common Commands

All common operations are managed via [Taskfile](https://taskfile.dev/). Run `task --list` to see available tasks.

### Taskfile Tasks

```bash
task env              # Interactive setup of .environment from template (first run only)
task parse            # Generate terraform.tfvars.json from the topology CSVs
task parse SCOPE=tier1 # Generate tfvars for Tier1 ISPs only (default: full)
task init             # Initialize Terraform providers (auto-skips if unchanged)
task plan             # Plan Terraform changes
task apply            # Apply Terraform (auto-retries up to 5 times until converged)
task apply MAX_RETRIES=3 # Override retry count
task apply APPLY_PARALLELISM=5 PLAN_PARALLELISM=20 # Override Terraform's -parallelism (defaults: the environment file's, else 10 and 30)
task configure        # Run Ansible to configure all containers
task deploy           # Apply + configure in sequence
task lint             # Lint Ansible playbooks
task destroy          # Destroy all Terraform resources (prompts for confirmation; refused while slice instances live). Skips the refresh; REFRESH=true if something deleted outside Terraform fails
task user:create NAME=<name> ROLE=admin|builder|user  # A local account for the web UI; prints its one-time password
task backend:venv     # Create grayspace-web/backend/.venv (Python 3.10-3.13) for slice tasks and backend tests
task slice:validate SLICE=examples/slices/<name>.yaml [BASE=grayspace/2026.11]  # Findings against the deployed (or a shipped) core
task slice:plan SLICE=...    # Allocation preview + terraform plan in a scratch workspace
task slice:up SLICE=...      # Create an instance (or resume a failed one); PREFIX= for a second copy
task slice:down SLICE=...    # Destroy it
task slice:status SLICE=...  # State and manifest
task demo             # Narrated slices demo; its live act stages instances in task dev's simulated stack (-- --auto, --offline, --clean)
task tunnel           # Start sshuttle tunnel to Proxmox network
task tunnel:stop      # Stop sshuttle tunnel
```

Parallelism: applies and destroys run at `-parallelism=10` (each create takes the cluster's storage lock, and too many at once time out with `got lock request timeout`), plans at 30. A Proxmox connection's `apply_parallelism` / `plan_parallelism` (Admin > Platform) override these for its deployments through `GRAYSPACE_APPLY_PARALLELISM` / `GRAYSPACE_PLAN_PARALLELISM` in their environment files; the server's own defaults are `TERRAFORM_APPLY_PARALLELISM` / `TERRAFORM_PLAN_PARALLELISM` (`config.py`).

Note: `task apply` automatically retries because multiple runs may be needed due to Proxmox SDN dependencies and container startup timing. It is converged when `terraform plan -detailed-exitcode` exits 0; each attempt plans to a file (refreshing the state once) and applies that file (`scripts/converge.sh`, `stages.converge`). `task apply`, `task destroy`, `task configure` and API jobs hold one node lock (`terraform/.grayspace.lock`), and apply/destroy first run the core guard, which refuses changes that would break live slice instances.

The API runs the core's lifecycle too (`grayspace-web/backend/services/base_jobs.py`, `base_preflight.py`): `GET /api/v1/core/preflight`, `POST /api/v1/core/deploy` (parse, guards, apply until converged, configure, refresh, health check), `POST /api/v1/core/configure`, `DELETE /api/v1/core`. Core jobs need only a checkout, the tools and the environment file; slice jobs also need the core's SSH key, checked per request.

### Local development (Aspire)

`aspire/GraySpace.AppHost` runs the web app for development: F5 in VS Code (configs in `.vscode/launch.json`), `task dev`, or `dotnet run --project aspire/GraySpace.AppHost`. No container runtime is needed. See `docs/development.md`.

- **simulated** (default): no Proxmox. The API is the control plane with two simulated deployments, `dev` (the default) and `dev2` (`GraySpace:Deployments`), and the accounts `admin`, `builder` and `user` (password `grayspace-dev`); their workers run with `DEV_SIMULATE_DEPLOYMENT=true` (`services/dev_simulation.py`: every tfvars guest reports as a running container), `aspire/simulator/router_metrics.py` serves frr/node exporter metrics that a local Prometheus scrapes (`POST :9342/links/<r1:r2>/down` to break a link), plus mkdocs. API token `dev-token` (the UI signs in with the accounts instead).
- **deployment** (`--launch-profile deployment`, `task dev MODE=deployment`): the control plane against a real deployment with `.environment`, adopting the checkout as the default deployment.
- The debugger attaches to the control plane; `GRAYSPACE_WORKER_DEBUG=<id>:<port>` runs one worker under debugpy.
- Ports: dashboard 18888, ui 3000, api 8000 (contract Swagger `/api/docs`, every route at `/docs`), prometheus 9090, router-metrics 9342, docs 8001. Generated state in `aspire/.data`; the Prometheus binary in `~/.cache/grayspace-dev`.
- The UI's websockets go to the API directly in development (`REACT_APP_WS_URL` in `grayspace-web/frontend/.env.development`): the CRA dev server keeps `/ws` for hot reload. HTTP `/api` goes through `src/setupProxy.js`.
- `scripts/backend-venv.sh` makes `grayspace-web/backend/.venv` with Python 3.10-3.13 (pydantic 2.9 has no 3.14 build); it is idempotent and reinstalls when requirements change.

### Generate Terraform Variables

Generate `terraform.tfvars.json` from the topology CSVs:

```bash
./scripts/generate_tfvars.py --scope=full    # Deploy entire model (Tier1 + Tier2)
./scripts/generate_tfvars.py --scope=tier1   # Deploy only Tier1 ISPs
./scripts/generate_tfvars.py --scope=full --base=grayspace/2026.11   # A specific shipped core version (the default)
./scripts/generate_tfvars.py --scope=full --csv-dir=/path/to/csvs    # CSVs from any directory
./scripts/generate_tfvars.py --scope=full --output-file=/custom/path/terraform.tfvars.json
```

This outputs router definitions, network links, and service configurations.

**Parser Details**:
- Paths are relative to the GraySpace root (found from the script's location); reads `bases/grayspace/2026.11` and outputs to `terraform/terraform.tfvars.json` by default. `task parse BASE=<name>/<version>` picks another shipped version
- Shipped core versions are read-only directories under `bases/`; change the core by adding a new version directory, not by editing a published one
- Invalid CSVs (unknown references, duplicate IDs, bad values) fail with every problem listed
- Output order is significant: vnet names (`v100`, …) are assigned in link order, so reordering renames vnets and Terraform replaces them. See `tests/golden/README.md`
- Tests: `python -m unittest discover -s tests -t .` (topology, golden tfvars, the core guard, the dynamic inventory, slice Ansible templates, `terraform test` of the slice and images modules with a mocked provider, `packer validate`). The golden test requires byte-identical tfvars at both scopes; regenerate its fixtures only for intentional output changes
- Backend tests: `cd grayspace-web/backend && python -m unittest discover -s tests -t .` with `requirements-dev.txt` on Python 3.13 or earlier (pydantic 2.9 has no 3.14 build)
- The tfvars carry `customer_dhcp_start` (20): dnsmasq leases from there; `.2`-`.19` are static addresses for the core and slices

### Terraform Deployment

```bash
cd terraform
source ../environment          # Load environment variables
terraform init                 # Only needed once or when providers change
terraform apply -parallelism=7 # Deploy infrastructure, repeat until converged
terraform destroy -parallelism=7  # Tear down all resources
```

Note: Multiple `terraform apply` runs may be needed due to Proxmox SDN dependencies and container startup timing.

### Ansible Configuration

```bash
cd ansible
ansible-playbook main.yml  # Configure all routers and services
```

The playbook:

- Installs FRR on Alpine routers and configures BGP/OSPF
- Sets up Prometheus to scrape FRR exporters from all routers
- Writes each router's, DNS server's and CA's login message (The Login Message, below)
- Ends by removing the management default route from simulated hosts (routers and core services), so their traffic goes through the simulated internet. It records each host's management gateway in `/etc/grayspace/mgmt_gateway` first, and the playbook's first play restores the route for the run, so re-runs can still install packages
- Hosts deployed before the gateway was recorded need one run with `-e mgmt_gateway=<gateway>` (the management network's DHCP gateway, e.g. `10.0.0.1`); later runs need nothing extra

### Python Virtual Environment

```bash
source .venv/bin/activate      # Activate existing venv in devcontainer
# OR for manual setup:
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

### Linting

```bash
ansible-lint ansible/main.yml  # Lint Ansible playbooks (available in devcontainer)
```

### Documentation

Build and preview MkDocs documentation:
```bash
mkdocs serve  # Preview documentation locally at http://127.0.0.1:8000
mkdocs build  # Build static HTML documentation to site/
```

## Development Notes

### Environment Variables

Two templates: `container/environment.template` is the GraySpace container's site file (`/config/environment`: the server's settings, the guests' proxy, the image source, the connection seed); `scripts/environment.template` is a checkout's `.environment` (`task env` makes it), for task, Terraform, Ansible and the Aspire AppHost's deployment mode, with the Proxmox, Crucible and deployment settings. Connections come from Admin > Platform or `GRAYSPACE_PLATFORM_SEED` (a YAML/JSON file of the platform POST bodies as lists, `examples/platform-seed.yaml`; `GRAYSPACE_PLATFORM_SEED_SECRETS` their secrets by ID; `control/platform.seed_connections`: each made once by ID, tracked in `platform.json`'s `seeded`, strict models `Seed*` in `control/models.py`, a bad seed stops the start); a site file's Proxmox and Crucible settings still become the `site` connections on the very first start, deprecated:

Critical variables:

- `GRAYSPACE_API_TOKEN` - The server's service token: scripts, task, GHOSTS, and the control plane's calls to workers ("generate" in the checkout template makes one with task env; the server refuses the word itself, `control/main.check_token`)
- `GRAYSPACE_BOOTSTRAP_ADMIN` - The web UI's first admin account, made on first start with a one-time password in the log
- `GRAYSPACE_BASE_PATH` - The path GraySpace is served under on a host it shares (docs/install.md, Serving under a path; `grayspace-web/backend/base_path.py`): the container's nginx strips it (the entrypoint writes `/etc/nginx/grayspace/base-path.conf`: the rewrite, the `/prefix` redirect, the slash redirects nginx would otherwise build from the stripped path, and the `sub_filter` that sets index.html's `<base href>`), so routes stay where they are; the UI's URLs are relative to `<base href>` (package.json `homepage` `.`; `BASE_PATH` in `services/api.ts`, the router's `basename`), and the server adds it to what clients are sent: the OIDC cookies' path, `GRAYSPACE_PUBLIC_URL` when it names only the origin (`settings.public_address`), a deployment's `url`, and both Swagger pages' URLs and spec `servers`. Refused: a path starting with one of the container's root paths (`base_path.RESERVED`), and, with Keycloak sign-in on, a `GRAYSPACE_PUBLIC_URL` whose path isn't the base path (`check_sign_in`; a warning otherwise). Unset: the root, unchanged
- `GRAYSPACE_AUTH_PROVIDERS` - Sign-in sources: `local`, `oidc` (Keycloak); with `oidc`, `GRAYSPACE_OIDC_AUTHORITY` (the realm) and `GRAYSPACE_PUBLIC_URL` (the browser's address for GraySpace); the other `GRAYSPACE_OIDC_*` settings are in `control/settings.py` and docs/deployments.md, Keycloak

- `TF_VAR_proxmox_node` - Proxmox node name
- `TF_VAR_proxmox_host_addr` - Proxmox IP address
- `TF_VAR_router_password` - Password for router root accounts
- `TF_VAR_proxmox_blockstore` - Block storage for disks
- `TF_VAR_proxmox_filestore` - File storage for templates
- `TF_VAR_proxmox_mgmt_bridge` - Management network bridge
- `TF_VAR_proxmox_vm_bridge` - VM network bridge
- `TF_VAR_environment_id` - Unique prefix for this deployment
- `PROXMOX_VE_USERNAME` / `PROXMOX_VE_PASSWORD` or `PROXMOX_VE_API_TOKEN` - Proxmox authentication

Optional proxy variables for environments behind corporate proxies (commented out in the template; `task env` asks):

- `TF_VAR_proxy`, `TF_VAR_no_proxy` - the proxy guests install packages through (`ansible/inventory/proxy.ini`). Unset, the controller's own `http_proxy`/`no_proxy`; set empty, no proxy. A Proxmox connection's `proxy_mode` (`site`, `none`, `custom`; Admin > Platform, contract 1.23) overrides them for its deployments

### The GraySpace Alpine Image

Routers, core DNS and CAs, and slice edges are made from the GraySpace Alpine LXC template (`packer/alpine-lxc/`): Proxmox's Alpine 3.24 template with sshd (key login for root), python3, FRR, iproute2, dnsmasq, BIND, the step-ca dependencies, iptables and both exporters (versions from `ansible/versions.yml`). Guests need no hook script, and the plays skip installs the image already has.

- `task image:build` builds it with Packer and Docker into `packer/alpine-lxc/output/grayspace-alpine-<version>.tar.zst` (and `.sha256`); bump `image_version` for every published build
- Its URL is the `grayspace-alpine` row of `images/images.csv`, read by the core (`terraform/routers.tf`, via `csvdecode`); `TF_VAR_alpine_image_url` overrides it. Slice edges use the core's copy (`render.base_alpine_volume`), not a download of their own. The file is named after the URL's file name, so the same build from another server keeps its volume ID
- `TF_VAR_alpine_image_transfer`: `download` (default) has the node fetch it through the cluster's proxy (`datacenter.cfg` `http_proxy`, which has no exceptions); `upload` fetches it on the machine running Terraform, directly (the provider ignores proxy settings, so it times out behind one), and uploads it over the API. The two name their files differently (`<env>-base-up-…`, `<env>-base-…`), so switching never deletes the file it creates
- The images are assets of a GitHub release of cmu-sei/grayspace (`images-<date>`, e.g. `images-2026.11`): publish each new build there under its new file name (`gh release upload`) and point its `images/images.csv` row at it. `download` needs the cluster's proxy to allow `github.com` and `release-assets.githubusercontent.com` (release downloads redirect there); `upload` works only where the Terraform host reaches GitHub without a proxy
- Guests made before the image keep their template (`ignore_changes`); the old hook-script snippet is left on the node (`removed { destroy = false }`) for slice edges that still name it. `TF_VAR_use_custom_image` and `options.use_custom_image` are gone (the option is accepted and ignored)

### The GraySpace Desktop Image

The desktop users get in enclaves (`packer/desktop-lxc/`, catalog image `grayspace-desktop`, feature `desktop`): Proxmox's Ubuntu 24.04 template with a Fluxbox desktop for the user `user` (passwordless sudo, no password), desktop icons (pcmanfm) and a panel (tint2) for Firefox (Mozilla's deb; the Ubuntu package is a snap), a terminal, a text editor and a file manager, plus the usual admin and network tools. Xvfb, the session, x11vnc (localhost:5900, no password) and websockify (:6080, where `routers/desktop.py` connects over management) are systemd units. websockify requires the host's HTTP Basic credential (`services/slices/desktop.py`: an HMAC of instance and hostname under `<data>/desktop.key`), written by configure (`grayspace-host` `desktop.yml`, with a drop-in for the published image) and sent only by the proxy; the next image build's unit waits for it (`ConditionPathExists`), and the check stage fails if a desktop answers without it. Firefox's policies (`/etc/firefox/policies/policies.json`) turn off DNS over HTTPS (it would bypass the simulated DNS), load the system trust store (the GraySpace CAs) and skip the first-run pages.

- `task image:build:desktop` builds it into `packer/desktop-lxc/output/grayspace-desktop-<version>.tar.zst`; bump `image_version` for every published build and publish it in a GitHub release like the Alpine image
- The images module (`terraform/images/`) uploads GraySpace's own images (`grayspace-*`, `render.uploaded`) when `TF_VAR_alpine_image_transfer` is `upload`, as `<env>-img-up-<name>`, and downloads everything else through the node

### The GraySpace Ubuntu LXC Image

The multi-purpose container for enclave hosts (`packer/ubuntu-lxc/`, catalog image `grayspace-ubuntu-lxc`; it replaced Proxmox's stock `ubuntu-22.04-lxc`): Proxmox's Ubuntu 24.04 template with the packages of the host roles that run in a container (dns, file, mail, web, ghosts-client; not ad-dc, which needs a VM), their services disabled, no unattended-upgrades or apt timers. Proxmox sets the hostname, network, resolver, root's key and new SSH host keys at creation.

- `task image:build:ubuntu-lxc` builds it with Packer and Docker, from the same imported Proxmox template as the desktop (`grayspace/pve-ubuntu:24.04`), into `packer/ubuntu-lxc/output/grayspace-ubuntu-lxc-<version>.tar.zst`; bump `image_version` for every published build and publish it in a GitHub release like the other images
- `tests/test_packer.py` checks that it has the packages of every role whose `image_types` allow `lxc`, as it checks the VM image for `vm`
- The core's Prometheus is made from it too (`terraform/main.tf`, fetched as `routers.tf` fetches the Alpine image, following `TF_VAR_alpine_image_transfer`; `TF_VAR_ubuntu_lxc_image_url` overrides the catalog URL). A Prometheus made before keeps its Proxmox 22.04 template (`ignore_changes`); `terraform apply -replace=proxmox_virtual_environment_container.prometheus` moves it, losing its metrics. Only the deprecated web LXC still downloads 22.04, and only when it exists. `terraform/tests/base_images.tftest.hcl` checks this with mocked providers

### The GraySpace GHOSTS LXC Image

The Ubuntu LXC image with the GHOSTS client built in (`packer/ghosts-lxc/`, catalog image `grayspace-ghosts-lxc`, feature `ghosts-client`), so GHOSTS hosts download nothing at configure and need no `client_url`.

- The client is a release of github.com/cmu-sei/GHOSTS (asset `ghosts-client-universal-linux-x64.zip`, the Universal client the role runs; not the lite one), pinned in `ansible/versions.yml` (`ghosts_client_version`, `ghosts_client_url`, `ghosts_client_sha256`). The template's `ghosts_client_version` and `ghosts_client_sha256` repeat the pin (`tests/test_packer.py` checks), the build verifies the checksum, and `image_version` is `<Ubuntu release>-<GHOSTS release>-<build>` (`24.04-9.9.2-1`): a new GHOSTS release is a new pin, version and build
- `task image:build:ghosts-lxc` runs the Ubuntu LXC image's provisioning (`packer/ubuntu-lxc/scripts/provision.sh`, with `IMAGE_NAME=grayspace-ghosts-lxc`; not a copy) and then `packer/ghosts-lxc/scripts/provision.sh`: the archive unpacked in `/opt/ghosts` (the role's `ghosts_install_dir`, so `publish/linux-x64/Ghosts.Client.Universal` and its `config/`), the role's unit installed and not enabled, and `/etc/grayspace/ghosts-client` (`version=`, `url=`). Nothing of an instance: the shipped `application.json` is untouched and the client never runs, so there is no client ID. The build machine has to reach GitHub
- The role (`ansible/roles/ghosts-client/tasks/linux.yml`) skips its download and unpack when `/etc/grayspace/ghosts-client` is there, whatever `client_url` says (an enclave has one `client_url`, which is then its other hosts': Windows clients, hosts on other images), and fails with a message when a host has neither. It reads the shipped `application.json` as `utf-8-sig`: 9.9.2's starts with a byte order mark
- `client_url` is not `required` in the role's metadata: the plan gives `MISSING_ROLE_VAR` when a host with the role is on an image without the feature and none is set (`plan.IMAGE_PROVIDES`), and the builder's `missingRoleVars` (`RoleVariables.tsx`) has the same rule and names the image that has it built in
- Unpublished until the `images-2027.01` release

### The GraySpace Ubuntu VM Image

The multi-purpose VM for enclave hosts (`packer/ubuntu-vm/`, catalog image `grayspace-ubuntu-vm`), first for the `ad-dc` role (Samba's sysvol needs a VM): Ubuntu's minimal Noble cloud image (250 MB, the standard one is 600) with the QEMU guest agent (the stock image has none, and Terraform waits for it to report addresses), cloud-init limited to Proxmox's drive (NoCloud, ConfigDrive), no unattended-upgrades, apt timers or snapd, and the packages of the host roles (ad-dc with `samba-ad-dc` and `samba-ad-provision`, dns, file, mail, web, ghosts-client) with their services off (`samba-ad-dc` also masked until the role provisions a domain). Each role turns on its own service. systemd-resolved has no stub listener (Samba's DNS needs port 53). Nothing is provisioned at build time: a domain's realm, password and SIDs are per instance.

- `task image:build:ubuntu-vm` runs Packer's QEMU builder in a container (`packer/qemu-builder/`, shared by the VM images' builds), with `/dev/kvm` when the host has it and software emulation otherwise (much slower; the devcontainer has no KVM). Output `packer/ubuntu-vm/output/grayspace-ubuntu-vm-<version>.qcow2` (and `.sha256`), 8G virtual, grown to the instance's disk by cloud-init; bump `image_version` for every published build and publish it in a GitHub release like the other images
- Roles install packages through `grayspace-host`'s `packages.yml` (`gs_packages`), which skips the install when dpkg (or rpm) has them all; roles name Debian packages, and dnf guests get the names in `grayspace-host`'s `vars/main.yml` (`gs_rpm_names`). How management DHCP is kept from adding a default route or resolver depends on the guest's network stack (`gs_net`: networkd, NetworkManager, ifupdown's dhclient, udhcpc; `mgmt_dhcp.yml`), outside the files Proxmox rewrites at every container start; `tests/test_packer.py` fails if a role's package is missing from `scripts/provision.sh`, so add a role's packages to both
- Uploaded like the other `grayspace-*` images (`import` content). It replaced the stock `ubuntu-24.04-vm`: every shipped Linux image in `images/images.csv` is GraySpace's own (other images are a site's local ones). The packages test covers roles whose `image_types` allow `vm`

### The GraySpace Debian Images

The Debian 13 (trixie) pair for enclave hosts, built as the Ubuntu ones are: `packer/debian-lxc/` (catalog image `grayspace-debian-lxc`, from Proxmox's `debian-13-standard` template imported as `grayspace/pve-debian:13`, `task image:build:debian-lxc`) and `packer/debian-vm/` (`grayspace-debian-vm`, from Debian's genericcloud image, `task image:build:debian-vm` in `packer/qemu-builder/`). Same roles' packages and services off, the VM with the QEMU guest agent, samba-ad-dc masked and resolved without its stub listener.

- Proxmox sets up Debian containers with ifupdown2 and dhclient and rewrites `/etc/network/interfaces` at every start; `grayspace-host` keeps management DHCP in check there with dhclient hooks (`mgmt_dhcp.yml`). The VM uses netplan and systemd-networkd, as Ubuntu's
- Debian 13 has Dovecot 2.4: the `mail` role writes `mail_driver`/`mail_path`/`auth_allow_cleartext` for 2.4 and the 2.3 names otherwise
- Unpublished until the `images-2026.12` release; bump `image_version` for every published build

### The GraySpace Rocky Images

Rocky Linux 10 for enclave hosts (`os_family` `rocky`, contract 1.31): `packer/rocky-lxc/` (catalog image `grayspace-rocky-lxc`, from Proxmox's `rockylinux-10-default` template, plus sshd, which the template lacks) and `packer/rocky-vm/` (`grayspace-rocky-vm`, from Rocky's GenericCloud image, SELinux enforcing). The packages of the roles that support Rocky (`dns`, `file`, `mail`, `web`, `ghosts-client`; not `ad-dc`: Rocky's Samba has no DC), services off.

- Rocky 10 needs x86-64-v3 (AVX2): Rocky VMs get `x86-64-v3` (`terraform/slice/main.tf` `vm_cpu_types`, others `x86-64-v2-AES`), and both images are built in a Rocky build VM in `packer/qemu-builder/` with `cpu_model` max under emulation (host with KVM): the container's root filesystem is Proxmox's template provisioned in a chroot there (`scripts/build-rootfs.sh`), not a Docker build, since Rocky's binaries don't run on a build machine without AVX2 (the devcontainer has none). `image:build:qemu` passes `cpu_model` to templates that declare it
- Roles name Debian packages; `grayspace-host`'s `gs_rpm_names` maps them for dnf. Per-family differences live in the roles: BIND's `/etc/named.conf` and `/var/named` (`dns/vars/main.yml`), `smb` for `smbd`, nginx's `conf.d`, no debconf or `/etc/mailname`, the share's `samba_share_t` label under SELinux
- Proxmox sets up a Rocky container (ostype `centos`) with NetworkManager keyfiles it rewrites at every start; `grayspace-host` keeps management DHCP in check with a dispatcher script and `dns=none`
- Unpublished until the `images-2026.12` release; bump `image_version` for every published build

### The GraySpace Kali Desktop Image

An attacker workstation for enclaves (`packer/kali-desktop-lxc/`, catalog image `grayspace-kali-desktop`, feature `desktop`, `os_family` `kali`, contract 1.32): Kali's container image `kalilinux/kali-last-release`, pinned by digest, made bootable as a Proxmox container (systemd-sysv, sshd, ifupdown2 and dhclient; Proxmox maps `kali-rolling` to its Debian setup and rewrites `/etc/network/interfaces` at every start, so `grayspace-host` uses the dhclient hooks), with `kali-linux-headless` without recommends (they add 3 GB of libraries, not tools), Burp Suite and Wireshark, and the GraySpace desktop: the build installs `packer/desktop-lxc/files` from there, rewriting Firefox to Kali's Firefox ESR (its policies also go to `/etc/firefox-esr/policies`), with desktop icons for the tools. Every service the tools enable (PostgreSQL, INetSim, ...) is turned off. Only `ghosts-client` lists `kali`.

- `task image:build:kali-desktop` into `packer/kali-desktop-lxc/output/grayspace-kali-desktop-<version>.tar.zst`; about 7 GB installed, so Docker needs about 15 GB free. A GitHub release asset must be under 2 GiB, which the build checks: it compresses with `zstd --ultra -22` and leaves out documentation (but copyrights), translations (but English) and Python bytecode (dpkg `path-exclude` in `/etc/dpkg/dpkg.cfg.d/90-grayspace`, which also applies to what users install later). `image_version` is `<Kali release>-<build>`: bump it for every published build, and the digest with each Kali release
- Unpublished until the `images-2026.12` release

### The Login Message

A guest's login message is the static `/etc/motd`, and nothing runs or fetches at login: guests have no route to the real internet, and Ubuntu's release check (`91-release-upgrade`) showed "Failed to connect to https://changelogs.ubuntu.com/meta-release-lts" at every login.

- `ansible/roles/grayspace-host/files/motd.sh` is the one script for it. With an image's name and version (every `packer/*/scripts/provision.sh`, from `/tmp/motd.sh`, which each template's file provisioner puts there; in the chroot for Rocky's container) it writes `/etc/grayspace/image` (`name=`, `version=`) and `/etc/motd`; always, it removes the dynamic parts: Ubuntu's `/etc/update-motd.d/*` and `/etc/legal` (with a dpkg `path-exclude` in `/etc/dpkg/dpkg.cfg.d/90-grayspace-motd`, so later packages add none), the release check's and the news' cached messages, `motd-news`, `apt-news`, `esm-cache` and `ua-timer` (masked), Debian's and Kali's `10-uname`, and Kali's `kali-motd` (`/etc/kali-motd/disable-all`). Nothing changes in sshd or PAM: `pam_motd` (sshd without PAM on Alpine) shows `/etc/motd` once
- The VM images' builds run Packer in the QEMU builder container, which sees only what `image:build:qemu` mounts: the template's directory and that script's
- Configure writes `/etc/motd` again with what the guest is, from `roles/grayspace-host/templates/motd.j2`: enclave guests in `grayspace-host`'s `motd.yml` (which runs the script first, so guests made from older images are fixed by a configure; not on Windows), from `slice_deployment`, `slice_enclave` and each host's `image` and `names` in the vars file; core routers, DNS servers and CAs in `main.yml`'s "Write the login message" play, with the deployment's ID from `TF_VAR_environment_id` in the environment (left out when unset)
- Tests: `tests/test_motd.py` (the script against a tree in a temporary directory, and both messages rendered by Ansible), `tests/test_packer.py` `LoginMessage`

### Proxmox Permissions

Only guests made before the GraySpace image ran the hook script, which needed sudo for `pct exec` for non-root Proxmox users (`/etc/sudoers.d/pct-exec-perms`):

```bash
username    ALL=(ALL) NOPASSWD: /usr/sbin/pct exec *
```

GraySpace uploads no snippets (VMs use Proxmox's cloud-init drive, over the API): the file storage needs only `vztmpl`, and the preflight's `ssh` check is a warning (the provider may use SSH to upload VM images with `TF_VAR_alpine_image_transfer=upload`). The backend reaches the Proxmox API on the connection's port (`PROXMOX_API_PORT`, from `PROXMOX_VE_ENDPOINT`).

### Inventory Generation

Terraform generates Ansible inventory files in `ansible/inventory/`:

- `*_inventory.ini` - Generated from Terraform outputs with host IPs and variables
- Inventory groups: `routers`, `ungrouped` (prometheus)

### Router Configuration Variables

Routers receive these Ansible variables (from Terraform):

- `loopback_ip` - BGP router ID
- `isp_name`, `asn` - ISP identification
- `public_block` - IP block for this ISP
- `ospf_areas` - List of OSPF areas the router participates in
- `customer_net` - Customer network CIDR (if any)
- `bgp_neighbors` - List of eBGP peers with ASN and IP
- `ibgp_neighbors` - List of iBGP peers (route reflector clients or RR)

### Guest Logins

There is no default password: guests' accounts take the deployment's router password (the Core step's Router password, `router_password` in the API, else the site's `TF_VAR_router_password`; unset fails the `router_password` readiness check), and the core's SSH key.

- Core routers and services, enclave containers and edges: `root`
- Enclave Linux VMs: `grayspace` (passwordless sudo), made by Proxmox's cloud-init drive (`terraform/slice/main.tf`); cloud-init gives root the same key with a forced command that says to log in as `grayspace` and exits 142 after 10 seconds. Windows VMs: `Administrator`. `render.login_user()` names the account; Ansible and the check stage use it, and the web console (`services/console_service.py`) on hosts without a login user
- A login user (docs/slices.md, Login users; contract 1.41): a spec's host may name one more account, `login: {user, password?, ssh_keys?, sudo?}`, for the host's users, on Linux hosts (Windows and OCI: `UNSUPPORTED_FEATURE`). Configure makes it (`grayspace-host`'s `login.yml`, from `prepare.yml`): without `password` it takes the router password, which `login.yml` reads from the job's environment (`TF_VAR_router_password`; in no file written for Ansible) and sets with `chpasswd` over stdin under `no_log`; an explicit password is in the spec in clear, so stored specs are 0600 (`store.put_slice`), as the Ansible vars file is. It accepts the core's key (read from beside the inventory's key) and the spec's `ssh_keys`; sudo only with `sudo: true`, without a password (`/etc/sudoers.d/90-grayspace-login`). `render.console_user()` (the login user, else what the console used before) is who the web console opens as and who the check stage logs in as; `HostAllocation.login` carries the name. `render.login_user()` and Ansible's access never change. On a desktop host (image feature `desktop`) the session is the login user's: `desktop.yml` writes a `User=` drop-in (`60-grayspace-login.conf`) for the image's four units (xvfb, fluxbox, x11vnc, websockify; a test fails if the image gains a unit that isn't listed), stops them, removes the old display's socket and starts them; the account's home gets the desktop's files from the image's `/etc/skel`, and the check stage looks for Xvfb and fluxbox running as it. No image change

### Packer Automation

The `packer/` directory contains automation to build a Proxmox virtual appliance for hosting the GraySpace model. This creates a standalone VM with all dependencies pre-configured.

**Prerequisites**:
- Packer installed (available in devcontainer)
- vCenter/vSphere access configured in `packer/variables.pkrvars.hcl`

**Build Commands**:
```bash
cd packer
packer validate -var-file=variables.pkrvars.hcl .  # Validate configuration
packer build -var-file=variables.pkrvars.hcl .     # Build appliance (45-90 minutes)
```

**Output**: OVA file at `packer/output_ovf/gray-pve-appliance.ova`

**Appliance Deployment** (being reworked, deferred: it is to run the GraySpace container; appliance mode, which installed the web app on the Proxmox host, is gone, and `packer/environment.appliance` still sets its old variable):
- Resource requirements: 4+ CPU cores, 16GB+ RAM, 600GB storage
- Assign network interfaces during import (management and VM networks)
- Until then: use it as a Proxmox host and run GraySpace from a container

### Claude Code / AWS Bedrock

The devcontainer includes Claude Code configured for AWS Bedrock. To use:

1. Copy `.devcontainer/.aws/credentials.example` to `.devcontainer/.aws/credentials`
2. Add your AWS access key and secret key for Bedrock
3. Rebuild the devcontainer
4. Run `claude` in the terminal

## Important Files

**Source Files** (version controlled):
- `CLAUDE.md` (this file) - Instructions for Claude Code
- `README.md` - User-facing documentation
- `Taskfile.yml` - Task runner for all common operations
- `scripts/environment.template` - Template for environment variables
- `scripts/setup-env.sh` - Interactive environment setup script
- `scripts/generate_tfvars.py` - Generates Terraform variables from a core version's CSVs
- `bases/` - Shipped core versions (topology CSVs), one directory per version
- `container/` - GraySpace as one container (Terrain API, UI, Terraform, Ansible, task) for a Docker host that can reach Proxmox; `docker compose -f container/compose.yaml up -d --build`, then `docker compose ... exec -w /data/deployments/<id>/work grayspace task <cmd>` in a deployment's tree, or `-w /opt/grayspace` for the server's own tasks (`user:*`); the image's WORKDIR is `/data` (docs/install.md). The only home of the web UI: the core's `grayspace-web` LXC and the appliance's web app on the Proxmox host (`grayspace_appliance_mode`, the "Deploy GraySpace Web Application" play) were removed, since neither ran the control plane to sign in through. `grayspace-web` stays a reserved hostname. `.github/workflows/main.yml` publishes it to Docker Hub as `cmusei/grayspace` through Crucible's shared docker-build workflow (`main` on pushes, the version on `v<major>.<minor>.<patch>` releases; a non-semver `v*` tag publishes nothing and `images-*` releases don't run it); its startup test runs with `GRAYSPACE_ALLOW_UNCONFIGURED=1`, which lets the entrypoint start without `/config/environment`, with its state in a throwaway `/tmp` directory instead of `/data`, and checks `/health`, which nginx forwards to the control plane's `/health/live` (status only; the control plane's own `/health` lists deployments and stays internal). `container/compose.demo.yaml` runs the image in simulated mode for demos (no Proxmox): GraySpace with `container/demo.environment` as its site file (`GRAYSPACE_SIMULATE`, one deployment `dev`, since only the first bootstrap deployment writes the simulator's stopped-routers file; seeded users with password `grayspace-dev`, of which only admin sees `dev` until added as members), port 8081 on 127.0.0.1, no `build:` so a local build can't stand in for `cmusei/grayspace:main`, the router-metrics simulator from the same image and Prometheus (`container/demo-prometheus.yml`), sharing the simulator's stopped-routers file; it needs `aspire/simulator/` and `tests/golden/tfvars-full.json` in the image
- `docs/deployments.md` - several deployments on one server: addressing, the registry, layout, locks, adoption
- `docs/api.md` - the contract rendered in the docs site (`mkdocs-swagger-ui-tag`; `docs/openapi` is a symlink to `openapi/`). A running GraySpace serves Swagger for the contract at `/api/docs`, without a token: the control plane serves it from the committed contract (`control/main.py`, `api_docs_page.py`; what it forwards needs a session a browser opening the page doesn't send), as a worker does (`routers/api_docs.py`): Try it out sends only GETs unless `GRAYSPACE_API_DOCS_WRITES=true`; the container ships Swagger UI (`SWAGGER_UI_PATH`)
- `openapi/grayspace-v1.json` - Terrain API contract for Scenario Builder and GHOSTS (1.6: a deployment's routes under `servers` `/deployments/{deployment}`, `/api/v1/deployments` at the root; 1.8: presets in the draft; 1.9: platform connections, `placement`; 1.10: the draft's Player view; 1.11: a Proxmox connection's `apply_parallelism` and `plan_parallelism`; 1.12: `options.use_custom_image` deprecated and ignored; 1.13: no `grafana` guest; 1.14: the Player view's `url`; 1.15: the Player view's `assign` rules; 1.16: `GET /api/v1/base/preview`, a Crucible connection's `player_url`; 1.17: a draft's `grafana` guest is dropped without a warning; 1.18: no core clients; 1.19: no enclave presets; 1.20: validating a spec as a draft's instance; 1.21: a role's `image_types`; 1.22: a rollout resumes only for the draft it deployed, `resumable_rollout`; 1.23: a Proxmox connection's `proxy_mode`, `proxy` and `no_proxy`; 1.24: a site's domain controller is its hosts' resolver; 1.25: no GHOSTS VM, `options.deploy_ghosts` deprecated; 1.26: the base is the core, `/api/v1/core` and `core` fields, with the `base` names as deprecated aliases; 1.27: the core actions `interface.down` and `interface.up`; 1.28: a Proxmox connection's `management_firewall`, `management_sources` and `management_allow`; 1.29: `enforce` by default for a new connection; 1.30: signing in at Keycloak, `/api/v1/auth/oidc`; 1.31: the `rocky` os family, Rocky VMs on x86-64-v3; 1.32: the `kali` os family, the Kali desktop; 1.33: an image's `os_version`; 1.34: build access sets a deployment's `router_password`, the preflight's `router_password` check, a deployment's `core.status` `unreachable` when its backend didn't answer, a preflight check's `detail`, `ssh` a warning; 1.35: a Proxmox connection's `management_proxy`; 1.36: desktops open in GraySpace from Player, for a Player team's members too; 1.37: an enclave needs a site, `NO_SITE`; 1.38: a core deploy that fails after making guests leaves the core deployed, a rollout doesn't resume after a destroy; 1.39: capabilities list only the ISPs and locations with a customer network; 1.40: a deployment's `summary.active_job` is the job as started, a rollout and not its stage's job; 1.41: each CA's web app has accounts, over HTTPS on port 8443; a CA certificate's `owner`; 1.42: `GET /api/v1/jobs/{id}/progress`, a job's guests as a tree with their states; 1.43: a manifest site's `edge_host`, a validation's `preview`, the map layer's `slug` on enclave features; 1.44: a deployment's `auto_retry` and `auto_retry_attempts`, a job's `retry_number`, `retry_limit` and `not_before`; 1.45: a host's own `role_vars`, a role variable's `per_host`; 1.46: a host's `login` user; 1.47: the enclave library, `/api/v1/library/enclaves`; a stored enclave's `library`; validating with `core_only`; 1.48: an admin changes a deployment's `owner`, removes one by force (`?force=true`, by its Terraform state files) and force-cancels a job, and `GET /api/v1/nodes` has the lock's holder (`lock`); a deployment's `summary.usage`, each deployment's `usage` on a node and the file store's capacity), generated by `grayspace-web/backend/contract.py` with `grayspace-enclave-v1.json` (enclave spec schema; `grayspace-slice-v1.json` is the same under its deprecated name; slices were renamed enclaves in contract 1.5, and `/api/v1/slices` is a deprecated alias of `/api/v1/enclaves`) and `grayspace-events-v1.json` (events schema); a test fails if any is stale
- `tests/golden/slices/` - each example slice rendered for Terraform and Ansible; regenerate with `GOLDEN_REGENERATE=1 python -m unittest tests.test_slice_render` (in grayspace-web/backend) only for intentional changes
- `scripts/topology.py` - Loads and validates the topology CSVs
- `tests/` - Golden tfvars test and loader tests
- `requirements.txt` - Python dependencies
- `docs/graph_model.md` - Topology CSV schema documentation

**Generated Files** (git-ignored, recreated on each deployment):
- `terraform/terraform.tfvars.json` - Generated by generate_tfvars.py
- `ansible/inventory/*_inventory.ini` - Generated by Terraform outputs
- `.ssh/terraform_key` and `.ssh/terraform_key.pub` - SSH keypair generated by Terraform
- `site/` - MkDocs static documentation output
- `terraform/grayspace-data/` - slices, instances (with their allocations), jobs and logs, local images
- `terraform/slice/instances/*.tfvars.json`, `terraform/slice/terraform.tfstate.d/`, `terraform/images/` state, `ansible/slice-inventory/` - per-instance Terraform and Ansible inputs and state
- `deployments/` - the control plane's deployments (records, environment files, work trees with their own state)
