# GraySpace Installation

If you are installing GraySpace on your own Proxmox VE node/cluster, or if you are interested in contributing to the project, follow the documentation on this page.

## Development Container

This repo includes code to set up a development environment with a [Development Container](https://containers.dev/). This is the quickest way to get started. See the [Manual Installation](#manual-installation) section if you are not using the devcontainer.

To use this development environment, you'll need to run Docker on your machine or connect to a remote Docker host. [Docker Desktop](https://www.docker.com/) is a great way to get started if you're not confident administering Docker from the command line.

The devcontainer installs required packages and initializes Terraform.

Minimum requirements on local machine for the devcontainer:

- Docker
- Docker Compose version 2.24.0

Many tools and services [support the devcontainer specification](https://containers.dev/supporting). Our suggestion is to use Visual Studio Code. When opening this repo in VSCode, you will see an option to "Reopen in container". Clicking this will build the containers and run the initial configuration. Please wait until the container is finished building before using it. The last step you will see is the initialization of Terraform.

Once the dev container finishes its setup, move to the [Environment Setup](#environment-setup) section.

### Optional configuration

#### Proxy

If your docker host is behind a proxy, copy `.devcontainer/proxy_template.env` to `.devcontainer/proxy.env` and fill in the relevant values. Empty values will be ignored.

#### Claude Code

The development container integrates Claude Code via AWS Bedrock to support development. Expand this section to learn how to set up Claude Code to work with this project.

<details><summary>Claude Code</summary>
1. <strong>Generate AWS Long-Term Access Key</strong><br><br>

Access to Amazon Bedrock is required for Claude Code to work inside the dev container, and models are available for either commercial or CUI workloads (through AWS GovCloud).<br><br>

<a href="https://docs.aws.amazon.com/sdkref/latest/guide/access-iam-users.html">Generating an AWS Access Key</a><br><br>

2. <strong>Setup Dev Container with AWS Credentials</strong><br><br>

Run the script <code>scripts/setup_claude.sh</code> from the root of the repo.<br><br>

The script will prompt you to:<br>

- Select your AWS region (Commercial or GovCloud)<br>
- Enter your AWS Access Key ID<br>
- Enter your AWS Secret Access Key<br><br>

3. <strong>Build and Open the Dev Container</strong><br><br>

In VS Code:<br>

- Open the command palette (F1 or Cmd/Ctrl+Shift+P)<br>
- Select: Dev Containers: Reopen in Container(or Rebuild Container if you've already created it)<br>
- Wait for the container to build and start (this may take a few minutes on first run)<br><br>

4. <strong>Start Using Claude Code</strong><br><br>

Once the container is running, start Claude Code from the terminal:<br><br>
<code>claude</code>

</details>

## Manual installation

If proceeding without the devcontainer, you will need to install and configure several prerequisites.

### Prerequisites

- Install required tools:
    - Python: <https://www.python.org/downloads/>
    - Terraform: <https://developer.hashicorp.com/terraform/install>
    - Ansible: <https://docs.ansible.com/ansible/latest/installation_guide/intro_installation.html>
    - sshpass: <https://linux.die.net/man/1/sshpass>

- Copy environment template:

    ```bash
    cp scripts/environment.template environment
    ```

- Fill in values in `environment` select either PROXMOX_VE_USERNAME and PROXMOX_VE_PASSWORD or PROXMOX_VE_API_TOKEN, then load them:

    ```bash
    source environment
    ```

- Create and activate a Python virtual environment, then install dependencies:
    ```bash
    python3 -m venv .env && source .env/bin/activate && pip install -r requirements.txt
    ```
    Only needs to be run once or whenever `requirements.txt` changes.

## Quickstart with Taskfile

GraySpace uses [Taskfile](https://taskfile.dev/) to wrap the common operations (parsing the graph, running Terraform, and configuring with Ansible) into a handful of commands. Taskfile is preinstalled in the devcontainer. This is the recommended way to deploy — the individual sections below explain what each task does under the hood.

Run `task --list` to see all available tasks. A typical first deployment is:

```bash
task env      # Interactively create .environment from the template (first run only)
task parse    # Generate terraform.tfvars.json from the topology CSVs
task plan     # Preview the infrastructure changes Terraform will make
task deploy   # Apply the infrastructure, then configure it with Ansible
```

Useful options and follow-up tasks:

```bash
task parse SCOPE=tier1   # Parse only Tier 1 ISPs (default is full)
task apply               # Apply Terraform only (auto-retries until converged)
task configure           # Re-run Ansible configuration only
task destroy             # Tear down all Terraform-managed resources
task tunnel              # Start an sshuttle tunnel to the Proxmox network
task lint                # Lint Ansible, Python, Terraform, YAML, and shell scripts
```

!!! note
    `task apply` automatically retries (up to `MAX_RETRIES`, default 6) because multiple Terraform runs may be needed due to Proxmox SDN dependencies and container startup timing. Override with `task apply MAX_RETRIES=3`.

The tasks source your `.environment` file automatically, so you do not need to `source` it manually when using Taskfile.

## Environment setup

You will need to do several things depending on your infrastructure and which parts of the model you want to deploy.

### Prepare Proxmox

- Routers, core services and slice edges are made from the GraySpace Alpine image (`packer/alpine-lxc/`), which has everything Ansible needs, and Prometheus from the GraySpace Ubuntu LXC image (`packer/ubuntu-lxc/`; `TF_VAR_ubuntu_lxc_image_url` overrides its URL), fetched the same way. The node downloads it from the `grayspace-alpine` URL in `images/images.csv`, a GitHub release, through the cluster's proxy (`TF_VAR_alpine_image_transfer=download`, the default), so that proxy (`datacenter.cfg` `http_proxy`) must allow `github.com` and `release-assets.githubusercontent.com`, where release downloads redirect. With `upload`, Terraform fetches it on its own machine, directly (the Proxmox provider ignores proxy settings), and uploads it to the node over the API: for a server only that machine reaches. Switching modes fetches each image once more and replaces no guest. To serve it from elsewhere, publish a build (`task image:build`) and set `TF_VAR_alpine_image_url`.
- Enclaves' desktops are made from the GraySpace desktop image (`packer/desktop-lxc/`, `task image:build:desktop`), the `grayspace-desktop` row of `images/images.csv`, their Ubuntu container hosts from the GraySpace Ubuntu LXC image (`packer/ubuntu-lxc/`, `task image:build:ubuntu-lxc`), the `grayspace-ubuntu-lxc` row (or, with the GHOSTS client built in, from `packer/ghosts-lxc/`, `task image:build:ghosts-lxc`, the `grayspace-ghosts-lxc` row), and their VM hosts (the `ad-dc` role's) from the GraySpace Ubuntu VM image (`packer/ubuntu-vm/`, `task image:build:ubuntu-vm`), the `grayspace-ubuntu-vm` row. Debian 13 hosts come from the GraySpace Debian LXC and VM images (`packer/debian-lxc/`, `packer/debian-vm/`, `task image:build:debian-lxc` and `image:build:debian-vm`), the `grayspace-debian-lxc` and `grayspace-debian-vm` rows. Rocky Linux 10 hosts come from `packer/rocky-lxc/` and `packer/rocky-vm/` (`task image:build:rocky-lxc` and `image:build:rocky-vm`, both in a Rocky build VM), the `grayspace-rocky-lxc` and `grayspace-rocky-vm` rows; Rocky VMs get an x86-64-v3 CPU, so the Proxmox nodes need AVX2. The Kali desktop comes from `packer/kali-desktop-lxc/` (`task image:build:kali-desktop`, about 15 GB free for Docker), the `grayspace-kali-desktop` row. GraySpace's own images follow `TF_VAR_alpine_image_transfer` too: with `upload`, Terraform fetches them and uploads them to the node; other images are always downloaded by the node.
- Turn on the datacenter firewall (Datacenter > Firewall > Options, or `pvesh set /cluster/firewall/options --enable 1`). Management isolation (docs/deployments.md), which keeps users of the simulation off the management network, is the default for a new Proxmox connection, and its rules apply only while the datacenter firewall is on: preflight refuses to deploy under enforce without it. GraySpace never turns it on itself. When adding the connection in Admin > Platform, have ready the address GraySpace reaches the guests from as they see it (a NAT's when there is one), the proxy's address and port, and the management network's DHCP resolver. It is cluster-wide and also turns on each host's own firewall, which accepts the Proxmox ports only from the cluster's network by default: first add the networks admins and GraySpace reach the hosts from to the `management` IP set, or set the datacenter's input policy to `ACCEPT` to leave the hosts as they are. Turning it on also sets `net.bridge.bridge-nf-call-iptables` and `-ip6tables` to 1 on every node, so every bridged packet on the cluster, the simulations' included, goes through the hosts' connection tracking: size `net.netfilter.nf_conntrack_max` for the simulations' traffic. Turning the firewall off again doesn't reset those sysctls; set them back to 0 by hand.
- GraySpace uploads no snippets: enclave VMs are set up through Proxmox's own cloud-init drive, over the API, so the file storage needn't allow `snippets` and the provider needs no SSH to the node by default. The readiness checks warn when SSH is closed, since the provider may use it to upload VM images with `TF_VAR_alpine_image_transfer=upload`.

### Define deployment scope

Terraform and Ansible depend on variables generated from a core version's topology CSVs under `bases/` (see the [graph data model](graph_model.md)). This allows for multiple deployment scopes, depending on which part of the topology is included.

Supported scopes:

- `full` — Deploys the entire internet model (Tier1 + Tier2 ISPs)
- `tier1` — Deploys only Tier1 ISP routers and links between Tier1 ISPs

Generate `terraform.tfvars.json`:

```bash
./scripts/generate_tfvars.py --scope=[scope]
```

### Define environment variables

Make a copy of the environment template, for running `task` from this checkout (the container has its own, `container/environment.template`: see [Run GraySpace in a container](#run-grayspace-in-a-container))

`cp scripts/environment.template .environment`

Edit the file and fill in the values for your environment. Then run:

`source .environment`

Two settings concern the web application and GHOSTS:

- `GRAYSPACE_API_TOKEN`: the bearer token of the Terrain API and the web application's changes.
  `task env` turns the value `generate` into a random token. Give it to GraySpace's clients:
  GHOSTS takes it as `TerrainProvider__Token` (`TERRAIN_TOKEN` under Docker Compose), next to
  the deployment's address in `TerrainProvider__BaseUrl` (`TERRAIN_BASE_URL`): GraySpace's address
  and `/deployments/<id>`, without `/api/v1` (see [Deployments](deployments.md) and GHOSTS's
  `docs/core/api/terrain.md`). People don't need it: they sign in to the web application with their own accounts.
- `GRAYSPACE_BOOTSTRAP_ADMIN`: the first account of the web application (an admin), made on first
  start. Its one-time password is in the server's log (`docker compose logs grayspace` in the
  container); change it at first sign-in. People sign in with their own accounts, which an admin
  creates (see [Deployments](deployments.md#sign-in)).

The core has no GHOSTS VM: GHOSTS runs outside the simulated internet, and enclave hosts run its
clients (the `ghosts-client` role), which report to it over the management network.

`TF_VAR_environment_id` must be at most 4 characters: slice vnet IDs append 4 to it, and Proxmox
allows 8.

### Deploy resources

Create LXCs with Terraform:

`cd terraform`

`terraform init` (if you're using the devcontainer, skip this as it is done automatically)

`terraform apply -parallelism 7` until `terraform plan -detailed-exitcode` exits 0 (no changes). `task apply` does this for you, holding the node lock, and refuses changes that would break live [slice](slices.md) instances.

### Configure resources

Run Ansible to configure routers and services:

```bash
cd ../ansible
ansible-playbook main.yml
```

## Run GraySpace in a container

GraySpace's API, web UI and the tools it runs (Terraform, Ansible, `task`) run as one container on a Docker host. This is the way to run the web UI: it signs in through the control plane ([Deployments](deployments.md#sign-in)), which runs here. Slice jobs run where the API runs, so this is also the layout in which GHOSTS can create instances through the API.

### Docker host requirements

Choosing the Docker host is up to you, and it has to be able to reach:

- the Proxmox API of every node it deploys to, on the connection's port (8006 by default; 443, say, behind a reverse proxy);
- the Proxmox host over SSH, only with `TF_VAR_alpine_image_transfer=upload` (the provider may upload VM images that way);
- the management network (`TF_VAR_proxmox_mgmt_bridge`), for Ansible, consoles, Prometheus and desktops. Where only HTTPS gets through to the cluster, reach it through a tunnel instead: a Proxmox connection's `management_proxy` ([Deployments](deployments.md#reaching-management-through-a-tunnel)).

### Start it

From a checkout of this repository on the Docker host, copy `container/environment.template` to `.environment` in the checkout (or anywhere, named by `GRAYSPACE_ENV_FILE`) and fill it in. It holds the server's settings: at least `GRAYSPACE_API_TOKEN`, a random token of your own (`openssl rand -hex 32`). The checkout's `scripts/environment.template` is for running `task` from a checkout instead. If this checkout also runs `task` or the Aspire AppHost, keep the two apart: name the container's `.environment.container`, for example, and start with `GRAYSPACE_ENV_FILE=../.environment.container` (relative to `container/`).

An earlier installation whose container adopted `/data/work` as its deployment keeps the environment file it was deployed with: that deployment takes its ID (`TF_VAR_environment_id`), Proxmox settings and router password from it. A file made from `container/environment.template` alone leaves it without them, and the container warns. Keep the old file, or copy those lines into the new one.

```bash
docker compose -f container/compose.yaml up -d --build
```

The UI is on port 8080 (`GRAYSPACE_PORT` changes it), with the API under `/api/v1`. Sign in as `GRAYSPACE_BOOTSTRAP_ADMIN`, with the one-time password in the log (`docker compose -f container/compose.yaml logs grayspace`). A new installation has no deployments: admins define the Proxmox clusters and Crucible instances in Admin > Platform ([Platform connections](deployments.md#platform-connections)), and builders make deployments on them, each with its API under `/deployments/<id>/api/v1`; the first is the default, which un-prefixed `/api/v1` reaches. To skip making the connections by hand, mount a seed of them and name it in the environment file ([Seeding connections](deployments.md#seeding-connections)), with the lines `container/compose.yaml` has for it. If the GHOSTS frontend calls the API from a browser, set `GRAYSPACE_CORS_ORIGINS`.

Prebuilt images are on Docker Hub as `cmusei/grayspace` (amd64 and arm64), built by `.github/workflows/main.yml`: `main` follows the main branch, and each release tagged with a semantic version (`v1.2.3`) publishes `1.2.3`, `1.2` and `1` (a tag that isn't `v<major>.<minor>.<patch>`, such as `v2026.12`, publishes nothing). There is no `latest` tag. They run the same way, with the environment file mounted at `/config/environment` and a volume at `/data`, port 80 inside the container. Without that file the container stops with an error; `GRAYSPACE_ALLOW_UNCONFIGURED=1` starts it with no site settings and its state in a throwaway directory instead of `/data`; that is only for the image's startup test (`docker exec` into such a container still sees `/data`).

Everything that has to survive an upgrade lives on the `grayspace-data` volume, mounted at `/data`: the accounts and audit log, the core presets (`/data/deployments/presets`), the platform's connections (`/data/deployments/platform.json`), and each deployment's tree in `/data/deployments/<id>/work`, with its Terraform state, the SSH keys Terraform generates, the generated tfvars and inventory, the slice and image Terraform state and inputs (`terraform/slice/`, `terraform/images/`, `ansible/slice-inventory/`), and the API's slices, instances and jobs (`terraform/grayspace-data/`). The image's code is copied over each deployment's tree when its backend starts, leaving those alone, so upgrading is `git pull` and the same `up -d --build`. Terraform state includes the router password and the SSH keys, so back the volume up and restrict who can read it.

### Serving under a path

GraySpace is served at the root of its host unless `GRAYSPACE_BASE_PATH` says otherwise: with `/grayspace`, it is at `https://crucible.example/grayspace/`, beside other apps on the same host, as Crucible's are. Set it in the environment file, with `GRAYSPACE_PUBLIC_URL` (`https://crucible.example/grayspace`, or only the origin, to which the base path is added), and send the path's requests to the container unchanged: the container's nginx strips the prefix, redirects `/grayspace` to `/grayspace/` and gives the UI its base path. The UI, the API (`/grayspace/api/v1`, `/grayspace/deployments/<id>/api/v1`), the websockets and both Swagger pages (`/grayspace/api/docs`, `/grayspace/control/docs`) are then under it; `/health` stays at the root for container probes. Keycloak's redirect URIs are under it too ([Keycloak](deployments.md#keycloak-oidc)). Changing it takes a restart, and nothing else: the image is the same at the root and under a path.

A path is letters, digits, `.`, `_`, `~` and `-` between slashes, e.g. `/grayspace` or `/apps/grayspace`, and doesn't start with one of the paths the container serves at its root (`/api`, `/deployments`, `/ws`, `/control`, `/static`, `/health`, or one of the UI's root files: `index.html`, `favicon.svg`, `novnc.js`, `asset-manifest.json`); the container stops with an error on anything else. With Keycloak sign-in on, the server also refuses a `GRAYSPACE_PUBLIC_URL` whose path isn't the base path. A deployment's `url` (`GET /api/v1/deployments`), the address clients such as GHOSTS take, is under it too. On Kubernetes with ingress-nginx, the Ingress's path is the prefix with no rewrite (`/grayspace`, `pathType: Prefix`). Apps on one host share an origin, so each can read the others' browser storage, the GraySpace session included; a host of its own keeps it apart.

### Operate it

Everything can go through the API, documented at `/api/docs` on the container's port (Swagger; Authorize with `GRAYSPACE_API_TOKEN`) and in [Terrain API](api.md), from nothing deployed to a core and slices: `GET /api/v1/core/preflight` says whether the site is ready, `POST /api/v1/core/deploy {"version": "grayspace/2026.11", "scope": "tier1"}` deploys it as a job, and `DELETE /api/v1/core` tears it down. Or run the usual tasks inside the container, in a deployment's tree (here `abd`), and the server's own from the image's:

```bash
c="docker compose -f container/compose.yaml"
$c exec -w /data/deployments/abd/work grayspace task plan
$c exec -w /data/deployments/abd/work grayspace task configure
$c exec -w /data/deployments/abd/work grayspace task slice:up SLICE=examples/slices/information-environment.yaml
$c exec -w /opt/grayspace grayspace task user:create NAME=alice ROLE=builder
```

An earlier installation whose container adopted `/data/work` keeps that deployment there, and its tasks run in `/data/work` as before.

Stopping the container (`docker compose stop`, a restart, an upgrade) stops each deployment's worker, which interrupts a running job: Terraform saves its state and releases its lock, and the job is marked failed, to retry with `POST /api/v1/jobs/{id}/retry`. Requests still open, such as a streamed job log, get 10 seconds first, and each worker gets 45 to stop, of which an interrupted job has 25 before it's killed. `compose.yaml` allows 60 seconds in all (`stop_grace_period`) before Docker kills what remains; on Kubernetes, give the pod a `terminationGracePeriodSeconds` of 60 or more (the default is 30). Stop the container while no jobs run where you can.

### Logs and health

The container's log (`docker compose -f container/compose.yaml logs grayspace`, `kubectl logs`) has the control plane's lines and each deployment's backend's, prefixed with its ID (`[abd] ...`); each backend's are also in `/data/deployments/<id>/run/worker.log`, which the UI shows. `GRAYSPACE_WORKER_LOG_STDOUT=false` keeps them to the file. A backend logs at start where it reaches Proxmox (URL, node, the API token's ID or the user, never the secret), its data paths, and whether Proxmox answered. The control plane logs when a deployment's backend stops answering, and again when it answers.

The control plane checks every minute that it can write its data volume (`/data/deployments`), and logs when that starts failing and when it recovers. While it can't, requests that need the volume get 503 with a message saying so, rather than an empty answer (which would sign everyone out). Two unauthenticated endpoints are for probes:

- `/health`: 200 while the server runs, with `"storage": "ok"` or `"failing"`. For a liveness probe: a restart doesn't fix a volume.
- `/health/ready`: 503 while the volume can't be written. For a readiness probe, so the pod leaves its Service, and Kubernetes records the failed probe, until the volume works again.

On Kubernetes, for example:

```yaml
livenessProbe:
  httpGet: { path: /health, port: 80 }
  timeoutSeconds: 5
  failureThreshold: 6
readinessProbe:
  httpGet: { path: /health/ready, port: 80 }
  timeoutSeconds: 5
```

### Run a demo

`container/compose.demo.yaml` runs GraySpace in simulated mode, for demos and screen recordings, on any Docker host: no Proxmox and no environment file of your own. Every router of a sample topology reports as running, and a router-metrics simulator feeds Prometheus, so the map's links, BGP sessions and the core's health behave as on a deployed core. Stopping a router in the web UI takes its links down, and starting it brings them back. Nothing is reachable over SSH, and jobs that need Proxmox are simulated.

```bash
docker compose -f container/compose.demo.yaml pull     # the published image, cmusei/grayspace:main
docker compose -f container/compose.demo.yaml up -d
```

Open `http://localhost:8081` (`GRAYSPACE_PORT` changes it) and sign in as `admin`, password `grayspace-dev`. The demo has one deployment, `dev`. The `builder` and `user` accounts (same password) see it once admin adds them under the deployment's Settings > Members. `GRAYSPACE_IMAGE` picks another image: a release (`cmusei/grayspace:1.2.3`), or `grayspace:local`, which `docker compose -f container/compose.yaml build` builds from this checkout (skip `pull` for it: it isn't on Docker Hub). The demo keeps its state across restarts; `docker compose -f container/compose.demo.yaml down -v` resets it for the next one.

Its settings are in `container/demo.environment`, mounted as the site environment file. The token and passwords there are public, so the demo listens on `127.0.0.1` only. `GRAYSPACE_BIND=0.0.0.0` opens it to the network, for example to record from another machine; anyone who can reach it can then sign in as admin.

### Test the image in the devcontainer

The devcontainer has Docker-in-Docker. Nested containers there can't reach a DNS server on their own network, so add the test-only override, which builds and runs on the devcontainer's network (the UI is then on port 80 of the devcontainer):

```bash
COMPOSE_BAKE=false docker compose -f container/compose.yaml -f container/compose.dind.yaml up -d --build
```

`COMPOSE_BAKE=false` uses Compose's classic builder, which doesn't need BuildKit's `network.host` grant.

### Move an existing deployment into the container

If the deployment was created from a checkout, copy its state into the container once, so the container manages that deployment instead of creating a new one. First make a deployment in the container with the checkout's `TF_VAR_environment_id` as its ID and its router password, on the connection of its cluster (Admin > Platform, or the seed), for example through the API:

```bash
curl -X POST http://localhost:8080/api/v1/deployments -H "Authorization: Bearer $GRAYSPACE_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"id": "abc", "placement": {"connection": "lab", "node": "pve1"}, "router_password": "<TF_VAR_router_password>"}'
```

Then, from the old checkout's root, copy its state into that deployment's tree and restart the container, so its backend reads the state:

```bash
c="docker compose -f container/compose.yaml"
w=/data/deployments/abc/work
$c exec grayspace mkdir -p $w/.ssh $w/terraform/scenarios $w/ansible/inventory
$c cp terraform/terraform.tfstate grayspace:$w/terraform/
$c cp terraform/terraform.tfvars.json grayspace:$w/terraform/
$c cp .ssh/terraform_key grayspace:$w/.ssh/
$c cp .ssh/terraform_key.pub grayspace:$w/.ssh/
for f in ansible/inventory/*_inventory.ini; do $c cp "$f" grayspace:$w/ansible/inventory/; done
# Runtime changes tracked before presets; the backend moves them into terraform/grayspace-data/
[ -d terraform/scenarios ] && $c cp terraform/scenarios/. grayspace:$w/terraform/scenarios/
# Slice instances, if any: their state, inputs and records
for d in terraform/grayspace-data terraform/slice/terraform.tfstate.d terraform/slice/instances ansible/slice-inventory; do
  [ -d "$d" ] && $c exec grayspace mkdir -p "$w/$d" && $c cp "$d/." "grayspace:$w/$d/"
done
[ -f terraform/images/terraform.tfstate ] && $c cp terraform/images/terraform.tfstate grayspace:$w/terraform/images/
$c restart grayspace
$c exec -w $w grayspace task init
$c exec -w $w grayspace task plan
```

The plan should show no changes to routers, links or services. It removes the key's copies in `~/.ssh` (`local_file.private_key_app` and `public_key_app`), which deployments in the container don't write, and a deployment from before still has the `grayspace-web` LXC, which it removes too; nothing else. After the move, run Terraform only from the container: two copies of the state applied from two places will diverge.

## Accessing the model

After the Ansible playbook successfully finishes, all resources will be available and configured on the Proxmox node you set in your environment file. Log into PVE and switch to Tag view. You will see the tag you defined in your environment with all LXC and VM resources underneath it. To confirm the configuration worked, connect to a router console and log in. Run the command `vtysh` and then `sh ip bgp sum` to confirm that the router's BGP neighbors are active.

## Remove Environment

Destroy terraform-managed resources:

```bash
cd terraform
terraform destroy -parallelism=7
```
