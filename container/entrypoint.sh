#!/bin/bash
# Start GraySpace in its container: nginx and the control plane, which runs one backend per deployment
# (docs/deployments.md). Deployments are made through the API, each in /data/deployments/<id>/ with its
# own work tree, which the control plane refreshes from the image's code; everything the copy excludes
# (state, keys, generated files, the backend's own files) stays on the volume.
#
# /data/work is only for an earlier installation whose control plane adopted it as its default
# deployment: while a deployment's record still points at it, it is refreshed here as before, and one
# with live Terraform state but no deployments at all is still adopted, as the earlier image would have. A
# new installation starts with no deployment at all.
set -euo pipefail

SRC=/opt/grayspace
DATA=/data
ENV_FILE=/config/environment

# PID 1 ignores signals it doesn't trap: a stop that comes while the container is still starting
# ends it here (once the services run, stop() below takes over). Bash runs a trap only between
# commands, so a long step runs in the background with a wait the trap interrupts
trap 'echo "grayspace: stopped while starting" >&2; exit 143' TERM INT

if [ ! -f "$ENV_FILE" ]; then
    if [ "${GRAYSPACE_ALLOW_UNCONFIGURED:-}" = "1" ]; then
        # For the image's startup test (CI): nginx and the control plane with no site settings. Its
        # state goes to a throwaway directory, never the volume: the first start writes platform.json,
        # after which the site file's connections would never be imported (control/platform.py).
        echo "grayspace: no $ENV_FILE; starting unconfigured, with nothing kept (GRAYSPACE_ALLOW_UNCONFIGURED=1)" >&2
        DATA=$(mktemp -d /tmp/grayspace-unconfigured.XXXXXX)
        ENV_FILE="$DATA/empty-environment"
        : > "$ENV_FILE"
    else
        echo "grayspace: mount the site's environment file at $ENV_FILE (see scripts/environment.template)" >&2
        exit 1
    fi
fi

WORK="$DATA/work"
mkdir -p "$DATA/root-ssh" "$DATA/terraform-plugins" "$DATA/deployments"

# Whether /data/work is an earlier installation's deployment: 0 when a record (control/registry.py)
# points at it, 2 when there are no records at all but its Terraform state has resources (to adopt;
# not a destroyed one an admin removed), else 1
legacy_work() {
    /opt/venv-web/bin/python - "$DATA/deployments" "$WORK" <<'PY'
import json, sys
from pathlib import Path
root, work = Path(sys.argv[1]), sys.argv[2]
records = list(root.glob("*/deployment.json"))
for record in records:
    try:
        if json.loads(record.read_text()).get("work_dir") == work:
            sys.exit(0)
    except (OSError, ValueError):
        pass
state = Path(work, "terraform", "terraform.tfstate")
try:
    live = bool(json.loads(state.read_text()).get("resources")) if state.is_file() else False
except (OSError, ValueError):
    live = True  # unreadable: keep it rather than lose it
# A tree removed through the API had nothing deployed, so it isn't adopted again until it has
# (control/registry.still_forgotten, which then drops it from forgotten-trees.json)
sys.exit(2 if not records and live else 1)
PY
}
LEGACY_WORK=
ADOPT=
legacy_work && found=0 || found=$?
if [ "$found" -ne 1 ]; then
    LEGACY_WORK=1
    if [ "$found" -eq 2 ]; then
        ADOPT=1
        echo "grayspace: $WORK has Terraform state and there are no deployments; adopting it as the default deployment" >&2
    fi
    # In the background, so that a stop during a long sync isn't held until it finishes (bash runs
    # a trap only between commands, and wait is one it can interrupt)
    "$SRC/scripts/sync-worktree.sh" "$SRC" "$WORK" &
    wait $!
    # task runs .venv/bin/python and sources .environment, both from the tree's root.
    ln -sfn /opt/venv-ops "$WORK/.venv"
fi
# Terraform wrote the adopted deployment's key to /root/.ssh too; keep it on the volume with the rest.
# Relinked on every start: a restarted container's link may point at an earlier start's $DATA.
if [ ! -L /root/.ssh ]; then rm -rf /root/.ssh; fi
ln -sfn "$DATA/root-ssh" /root/.ssh
# For a command (below) as well as the control plane, e.g. task user:create's accounts
export TF_PLUGIN_CACHE_DIR="$DATA/terraform-plugins" GRAYSPACE_DEPLOYMENTS_PATH="$DATA/deployments"

# The environment file is shell (export X=...), as task uses it.
set -a +u
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a -u

if [ -n "${TF_VAR_proxy:-}" ]; then
    export http_proxy="$TF_VAR_proxy" https_proxy="$TF_VAR_proxy" no_proxy="${TF_VAR_no_proxy:-}"
fi
mkdir -p "$DATA/deployments/locks"
if [ -n "$LEGACY_WORK" ]; then
    # The adopted tree's environment file is the site's, plus the Proxmox cluster's lock, which every
    # deployment's jobs on the cluster take (control/registry.lock_file), task in this tree included.
    host="${TF_VAR_proxmox_host_addr:-proxmox}"
    lock="${GRAYSPACE_LOCK_FILE:-$DATA/deployments/locks/${host//[^A-Za-z0-9._-]/_}.lock}"
    rm -f "$WORK/.environment"
    (umask 077 && printf '# Written by the container entrypoint on every start (docs/deployments.md)\nsource %q\nexport GRAYSPACE_LOCK_FILE=%q\n' \
        "$ENV_FILE" "$lock" > "$WORK/.environment")
    export GRAYSPACE_LOCK_FILE="$lock"
    # The adopted tree's deployment settings are the site file's (its .environment only sources it)
    if [ -z "${TF_VAR_environment_id:-}" ]; then
        echo "grayspace: $WORK is an adopted deployment, but $ENV_FILE doesn't set TF_VAR_environment_id: its jobs and" \
             "task there have no deployment settings. Keep the site file it was deployed with (docs/install.md)" >&2
    fi
fi

# A command runs instead of the services: in the adopted tree if there is one, else in /data. A
# deployment's task runs in its tree: docker compose exec -w /data/deployments/<id>/work grayspace task plan
if [ "$#" -gt 0 ]; then
    if [ -n "$LEGACY_WORK" ]; then cd "$WORK"; else cd "$DATA"; fi
    exec "$@"
fi

# The token and allowed browser origins come from the environment file too (GRAYSPACE_API_TOKEN,
# GRAYSPACE_CORS_ORIGINS). Without a token the API refuses every protected route.
if [ -z "${GRAYSPACE_API_TOKEN:-}" ]; then
    echo "grayspace: GRAYSPACE_API_TOKEN is not set in $ENV_FILE; the API will refuse protected routes (503)" >&2
fi
# The control plane derives each deployment's backend settings from its environment file
# (control/worker_env.py); the site's file is the one every deployment's sources.
export GRAYSPACE_SOURCE_PATH="$SRC" GRAYSPACE_DEPLOYMENTS_PATH="$DATA/deployments" GRAYSPACE_SITE_ENVIRONMENT="$ENV_FILE" \
    GRAYSPACE_OPS_VENV=/opt/venv-ops
if [ -n "$ADOPT" ]; then
    export GRAYSPACE_ADOPT_PATH="$WORK"
fi

# GRAYSPACE_BASE_PATH (docs/install.md, Serving under a path): nginx strips it from requests, so the
# routes stay where they are, and gives the UI its <base href>. Checked as the server checks it
# (base_path.py), since it goes into nginx's configuration; empty at the root of the host
BASE_PATH=$(cd "$SRC/grayspace-web/backend" \
    && /opt/venv-web/bin/python -c 'import os, base_path; print(base_path.normalize(os.environ.get("GRAYSPACE_BASE_PATH", "")))') \
    || { echo "grayspace: GRAYSPACE_BASE_PATH in $ENV_FILE is not a path such as /grayspace" >&2; exit 1; }
export GRAYSPACE_BASE_PATH="$BASE_PATH"
if [ -n "$BASE_PATH" ]; then
    pattern=${BASE_PATH//./\\.}
    cat > /etc/nginx/grayspace/base-path.conf <<EOF
# Written by the container entrypoint from GRAYSPACE_BASE_PATH on every start
location = $BASE_PATH { return 301 $BASE_PATH/\$is_args\$args; }
# The slash redirects nginx makes itself for these would be built from the stripped path: make them here
rewrite ^$pattern/(api|deployments|static|ws/console|ws/desktop)\$ $BASE_PATH/\$1/ permanent;
rewrite ^$pattern(/.*)\$ \$1 last;
sub_filter '<base href="/">' '<base href="$BASE_PATH/">';
EOF
    echo "grayspace: serving under $BASE_PATH/" >&2
else
    : > /etc/nginx/grayspace/base-path.conf
fi

nginx -g 'daemon off;' &
NGINX=$!
# The image's code; each deployment's worker gets its work tree's paths (control/worker_env.py)
cd "$SRC/grayspace-web/backend"
# Open requests (a streamed job log) hold up a graceful shutdown, and with it the workers' stop:
# give them 10 seconds
/opt/venv-web/bin/python -m uvicorn control.main:app --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 10 &
CONTROL=$!

# docker stop and Kubernetes send SIGTERM, which PID 1 ignores unless it traps it. Stop the control
# plane first: it stops each deployment's worker, which interrupts a running Terraform or Ansible
# job (services/slices/runner.py). Then nginx, at once: with the control plane gone it has nothing
# to finish, and a graceful quit would wait for a request that is still arriving.
stop() {
    trap '' TERM INT
    echo "grayspace: stopping" >&2
    local status=0
    kill -TERM "$CONTROL" 2>/dev/null || true
    wait "$CONTROL" 2>/dev/null || status=$?
    kill -TERM "$NGINX" 2>/dev/null || true
    wait "$NGINX" 2>/dev/null || true
    # The control plane's status: 0 when it stopped cleanly
    if [ "$status" -ne 0 ]; then
        echo "grayspace: the control plane exited with status $status while stopping" >&2
    fi
    exit "$status"
}
trap stop TERM INT

# Whichever stops first stops the container, so the restart policy brings both back.
wait -n
exit 1
