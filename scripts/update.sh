#!/bin/bash
# Make sure to run: chmod +x scripts/update.sh
#
# System update. Two modes:
#
#   update.sh --mode commit               newest commit of the branch, frontend built
#                                         on the board (testing; needs RAM for vite)
#   update.sh --mode release [--tag vX]   a GitHub release (latest if no --tag): code
#                                         checked out at the tag, the frontend CI built
#                                         for that tag downloaded — no npm on the board
#                                         (1 GB boards like the CB1)
#   update.sh --mode dist --dist <tarball>
#                                         the same with a CI build's linuxcnc-ui-dist.tar.gz
#                                         (any branch — see scripts/install_artifact.sh)
#
# Launched detached by the system service (POST /api/v1/system/update);
# can also be run by hand. Every step is recorded through
# scripts/update_status.py so the UI's update screen can follow it and
# only finishes on the final "done" (or shows "failed" with the log).

# Exit immediately if a command exits with a non-zero status
set -e

# Never update as root: git/pip/npm would create root-owned files that
# the normal-user update (the system service's own) could not overwrite
# afterwards. Re-run as the invoking user instead.
if [ "$EUID" -eq 0 ]; then
    if [ -n "$SUDO_USER" ] && [ "$SUDO_USER" != "root" ]; then
        exec sudo -u "$SUDO_USER" -H bash "$0" "$@"
    fi
    echo "Error: do not run as root; run as the user that owns the project." >&2
    exit 1
fi

MODE="commit"
TAG=""
DIST=""
while [ $# -gt 0 ]; do
    case "$1" in
        --mode) MODE="$2"; shift 2 ;;
        --tag)  TAG="$2"; shift 2 ;;
        --dist) DIST="$(realpath "$2")"; shift 2 ;;
        *) echo "Error: unknown argument '$1' (usage: update.sh [--mode commit|release|dist] [--tag vX.Y.Z] [--dist <tarball>])" >&2; exit 2 ;;
    esac
done
if [ "$MODE" != "commit" ] && [ "$MODE" != "release" ] && [ "$MODE" != "dist" ]; then
    echo "Error: --mode must be 'commit', 'release' or 'dist', got '$MODE'" >&2
    exit 2
fi
if [ "$MODE" = "dist" ] && [ ! -f "$DIST" ]; then
    echo "Error: --mode dist needs --dist <linuxcnc-ui-dist.tar.gz>" >&2
    exit 2
fi
# The status API knows commit | release; a CI build is a prebuilt UI too.
if [ "$MODE" = "dist" ]; then
    export UPDATE_MODE="release"
else
    export UPDATE_MODE="$MODE"
fi

echo "Starting $MODE update process... ($(date -Is))"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR" || exit 1

STATUS_SCRIPT="$PROJECT_DIR/scripts/update_status.py"
# Branch to return to when a commit update follows a release update
# (a release checks out a tag, which leaves no branch to pull).
BRANCH_FILE="$PROJECT_DIR/backend/data/update_branch"
PHASE="starting"
FAIL_MESSAGE=""
DONE=0
WORK_DIR=""

status() {
    # status <state> <phase> [message] — never let a status write abort the update
    python3 "$STATUS_SCRIPT" "$@" || echo "Warning: could not write update status" >&2
}

phase() {
    PHASE="$1"
    echo "--- $1 ---"
    status running "$1"
}

# The operator's edits in machine_config/m_codes survive the update.
. "$PROJECT_DIR/scripts/keep_m_code_edits.sh"

on_exit() {
    local code=$?
    restore_m_code_edits
    [ -n "$WORK_DIR" ] && rm -rf "$WORK_DIR"
    if [ "$DONE" -ne 1 ]; then
        echo "Update FAILED during '$PHASE' (exit code $code)" >&2
        status failed "$PHASE" "${FAIL_MESSAGE:-Update failed during '$PHASE' (exit code $code)}"
    fi
}
trap on_exit EXIT

phase "checks"

# Safety Check 1: Ensure we are inside a valid git repository
if [ ! -d ".git" ]; then
    echo "Error: Not a valid git repository. Run this script from the project root." >&2
    exit 1
fi

# Safety Check 2: Check if LinuxCNC is currently running to prevent updating active system files
if pgrep -x "linuxcnc" > /dev/null || pgrep -x "emc" > /dev/null; then
    echo "Error: LinuxCNC is currently running. Please stop LinuxCNC before running the update." >&2
    exit 1
fi

# Safety Check 3: root-owned files in the tree (left by an older install
# or a hand-run sudo) cannot be overwritten without root. Fail early with
# the one-line fix instead of half-way through the pull/build.
ROOT_OWNED="$(find "$PROJECT_DIR" -xdev -user root -not -path "$PROJECT_DIR/.git/*" 2>/dev/null | head -n 5)"
if [ -n "$ROOT_OWNED" ]; then
    echo "Error: root-owned files in the project tree block the update, e.g.:" >&2
    echo "$ROOT_OWNED" >&2
    echo "Fix once with: sudo chown -R $(id -un):$(id -gn) $PROJECT_DIR" >&2
    exit 1
fi

phase "pull"
if [ "$MODE" != "commit" ]; then
    # Download first: a missing release / asset / network must fail
    # before the code changes, never leave new code with an old UI.
    WORK_DIR="$(mktemp -d)"
    mkdir "$WORK_DIR/dist"
    if [ "$MODE" = "release" ]; then
        TAG="$(python3 scripts/fetch_release.py tag $TAG)"
        echo "Release: $TAG"
        TARBALL="$(python3 scripts/fetch_release.py download "$TAG" "$WORK_DIR")"
        tar -xzf "$TARBALL" -C "$WORK_DIR/dist"
        REF="refs/tags/$TAG"
    else
        tar -xzf "$DIST" -C "$WORK_DIR/dist"
    fi
    DIST_COMMIT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$WORK_DIR/dist/release.json")"
    if [ "$MODE" = "dist" ]; then
        TAG="CI build $DIST_COMMIT"
        REF="$DIST_COMMIT"
    fi

    CURRENT_BRANCH="$(git symbolic-ref --short -q HEAD || true)"
    if [ -n "$CURRENT_BRANCH" ]; then
        mkdir -p "$(dirname "$BRANCH_FILE")"
        echo "$CURRENT_BRANCH" > "$BRANCH_FILE"
    fi
    git fetch --force --tags origin
    # A pull-request build is a merge commit no branch contains.
    if ! git cat-file -e "$REF^{commit}" 2>/dev/null; then
        git fetch origin "$REF"
    fi
    set_aside_m_code_edits "$REF" "$WORK_DIR"
    git checkout --detach "$REF"
    apply_m_code_edits

    # The dist must belong to exactly this code: the typed API client
    # inside it was generated from this tag's backend.
    TAG_COMMIT="$(git rev-parse HEAD)"
    if [ "$DIST_COMMIT" != "$TAG_COMMIT" ]; then
        echo "Error: release dist was built from $DIST_COMMIT, but $TAG is $TAG_COMMIT" >&2
        exit 1
    fi
else
    # A previous release update left a detached tag checkout — go back
    # to the branch it came from before pulling.
    WORK_DIR="$(mktemp -d)"
    if ! git symbolic-ref -q HEAD > /dev/null; then
        BRANCH="$(cat "$BRANCH_FILE" 2>/dev/null || echo main)"
        echo "Detached HEAD (release install) — switching back to branch $BRANCH"
        set_aside_m_code_edits "$BRANCH" "$WORK_DIR"
        git checkout "$BRANCH"
        apply_m_code_edits
    fi
    git fetch
    # (with commits of one's own there is more to merge: left to git)
    if git merge-base --is-ancestor HEAD "@{upstream}"; then
        set_aside_m_code_edits "@{upstream}" "$WORK_DIR"
    fi
    # Just 'git pull' so it updates whichever branch is currently checked out (e.g., dev or main)
    git pull
    apply_m_code_edits
fi

phase "dependencies"
# One venv shared by both services (backend/machine + backend/system)
# — each service's own requirements file is installed into it. Falls
# back to the combined requirements.txt on an older checkout that
# predates the machine/system split.
if [ -f "backend/requirements-machine.txt" ] && [ -f "backend/requirements-system.txt" ]; then
    REQ_ARGS="-r backend/requirements-machine.txt -r backend/requirements-system.txt"
else
    REQ_ARGS="-r backend/requirements.txt"
fi

if [ -f "backend/venv/bin/pip" ]; then
    backend/venv/bin/pip install $REQ_ARGS
elif [ -f "backend/venv/Scripts/pip" ]; then
    backend/venv/Scripts/pip install $REQ_ARGS
else
    pip install $REQ_ARGS
fi

phase "stopping services"
# Only the system service (:8001) is a systemd unit — the machine
# backend (:8000) is spawned by the system service like a program,
# so there is no linuxcnc-ui-machine unit to stop here.
sudo /bin/systemctl stop linuxcnc-ui-system

# Older installs created a fixed ustreamer.service (/dev/video0, port
# 8081) that fights the UI's own camera handling. Remove it if sudo
# allows it without a password; otherwise say how.
if [ -f /etc/systemd/system/ustreamer.service ]; then
    if sudo -n /bin/systemctl disable --now ustreamer.service 2>/dev/null; then
        echo "Disabled the old ustreamer.service (the UI manages cameras itself)."
    else
        echo "NOTE: the old ustreamer.service blocks the camera. Run once: sudo systemctl disable --now ustreamer.service"
    fi
fi

echo "Cleaning up orphaned backend processes..."
pkill -f "uvicorn" || true
pkill -f "python.*backend" || true

if [ "$MODE" != "commit" ]; then
    phase "installing UI"
    # Swap in the downloaded dist — no npm / vite on the board.
    rm -rf frontend/dist.old
    [ -d frontend/dist ] && mv frontend/dist frontend/dist.old
    mv "$WORK_DIR/dist" frontend/dist
    rm -rf frontend/dist.old
    bash "$PROJECT_DIR/scripts/activate_ui.sh"
else
    phase "rebuilding UI"
    # API client from the apps' schemas (no ports opened), frontend build,
    # system service restart, nginx reload.
    bash "$PROJECT_DIR/rebuild_ui.sh"
fi

phase "waiting for services"
# "done" only once the restarted system service really answers — it is
# also the service that serves this status to the UI.
if ! timeout 120 bash -c 'until curl -sf http://127.0.0.1:8001/api/v1/system/version > /dev/null; do sleep 2; done'; then
    echo "Error: the system service did not come back within 120 s" >&2
    exit 1
fi

# Routes come from the tracked deploy/nginx/linuxcnc-ui-routes.conf,
# applied by the nginx reload above — but only once the installed site
# includes that file. An installation from before the include still has
# its own inline copy (and misses every route added since); rewriting
# it needs root once, so say so instead of silently serving 404s.
DONE_MESSAGE="Update complete"
NGINX_SITE="/etc/nginx/sites-available/linuxcnc-ui"
if [ -f "$NGINX_SITE" ] && ! grep -q "linuxcnc-ui-routes.conf" "$NGINX_SITE"; then
    NGINX_FIX="sudo bash $PROJECT_DIR/scripts/configure_nginx.sh"
    echo "WARNING: $NGINX_SITE does not include deploy/nginx/linuxcnc-ui-routes.conf." >&2
    echo "WARNING: new API routes will 404 until you run once: $NGINX_FIX" >&2
    DONE_MESSAGE="$DONE_MESSAGE — but the nginx routing is outdated (new API routes return 404). Run once on the machine: $NGINX_FIX"
fi

# HAL components (Remora drivers etc.) come from the Remora-m8p fork's
# main branch. If it has commits newer than the installed build — or
# none was ever recorded — they are rebuilt through the root-owned copy
# of install_hal_components.sh that install.sh's sudoers rule allows
# without a password. A machine installed before that rule (or a failed
# build) gets the "run once" note instead. A failed lookup (offline) is
# silent, and a failed build never fails the update. New components load
# at the next LinuxCNC start.
HAL_STATE="/var/lib/linuxcnc-ui/hal-components.commit"
HAL_SUDO="/usr/local/sbin/linuxcnc-ui-hal-components"
HAL_FIX="sudo bash $PROJECT_DIR/scripts/install_hal_components.sh"
HAL_REMOTE="$(timeout 15 git ls-remote "${REMORA_REPO:-https://github.com/q4yz/Remora-m8p.git}" "refs/heads/${REMORA_REF:-main}" 2>/dev/null | cut -f1 || true)"
if [ -n "$HAL_REMOTE" ] && [ "$HAL_REMOTE" != "$(cat "$HAL_STATE" 2>/dev/null)" ]; then
    if [ -x "$HAL_SUDO" ] && sudo -n -l "$HAL_SUDO" >/dev/null 2>&1; then
        phase "updating HAL components"
        if sudo -n "$HAL_SUDO"; then
            echo "HAL components rebuilt (Remora-m8p ${HAL_REMOTE:0:12}); they load at the next LinuxCNC start."
            DONE_MESSAGE="$DONE_MESSAGE — HAL components rebuilt (Remora-m8p ${HAL_REMOTE:0:12}), restart LinuxCNC to load them"
        else
            echo "WARNING: rebuilding the HAL components failed (see above). Run once: $HAL_FIX" >&2
            DONE_MESSAGE="$DONE_MESSAGE — note: rebuilding the HAL components failed, run once on the machine: $HAL_FIX"
        fi
    else
        # Installed before the sudoers rule: one manual run, then
        # `sudo ./install.sh` once more adds the rule for later updates.
        echo "NOTE: newer HAL components (Remora-m8p ${HAL_REMOTE:0:12}) are available. Run once: $HAL_FIX" >&2
        DONE_MESSAGE="$DONE_MESSAGE — note: newer HAL components available, run once on the machine: $HAL_FIX (re-run sudo ./install.sh once so later updates rebuild them by themselves)"
    fi
fi
# The passwordless copy is the script as of its last root run; a newer
# one in the repo (e.g. a new component) needs that run once by hand.
if [ -x "$HAL_SUDO" ] && ! cmp -s "$HAL_SUDO" "$PROJECT_DIR/scripts/install_hal_components.sh"; then
    echo "NOTE: install_hal_components.sh changed. Run once: $HAL_FIX" >&2
    DONE_MESSAGE="$DONE_MESSAGE — note: the HAL component script changed, run once on the machine: $HAL_FIX"
fi

# Packages install.sh added since this machine was installed need root
# once (an update has no passwordless apt) — say so instead of failing.
if command -v dpkg >/dev/null 2>&1 && ! dpkg -s fonts-noto-color-emoji >/dev/null 2>&1; then
    FONT_FIX="sudo apt-get install -y fonts-noto-color-emoji"
    echo "NOTE: emoji font missing — emojis show as boxes on this screen. Run once: $FONT_FIX" >&2
    DONE_MESSAGE="$DONE_MESSAGE — note: emoji font missing, run once on the machine: $FONT_FIX"
fi

DONE=1
status done "finished" "$DONE_MESSAGE"
echo "Update Complete! ($(date -Is))"
