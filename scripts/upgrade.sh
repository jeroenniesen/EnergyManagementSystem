#!/usr/bin/env bash
#
# Upgrade a RUNNING install to the latest version — preserving operator configuration.
#
#   curl -fsSL https://raw.githubusercontent.com/jeroenniesen/EnergyManagementSystem/main/scripts/upgrade.sh | bash
#   # or from a checkout:
#   ./scripts/upgrade.sh
#   make upgrade
#
# What it preserves
#   • config.yaml  — including live arming (dev.mode / control.dry_run). Never left on the
#     tracked mock/dry_run:true starter after a pull/tarball extract.
#   • ems/data/    — SQLite history + Settings overlay (gitignored; never in the tarball).
#   • *.local.yaml / secrets.yaml / .env when present
#
# What it does
#   1. Back up config (+ local secrets) under ems/data/upgrade-backups/<timestamp>/
#   2. Update code (git pull --ff-only, or tarball) without clobbering that config
#   3. Restore operator config.yaml; verify arming keys did not drift to mock
#   4. Rebuild dashboard + sync Python env + restart LaunchAgent / systemd --user
#
# Flags
#   --dry-run       Show the plan (backup path, pull/tar, restore, restart); change nothing
#   --no-restart    Update + rebuild but skip service reload (passes --no-start to install.sh)
#   --merge-keys    After restore, fill *missing* yaml keys from the new upstream starter
#                   (operator values always win; rewrites yaml and drops comments)
#   --branch NAME   Git/tarball branch (default: main)
#   --foreground    Passed through to install.sh
#   --no-start      Alias of --no-restart (install.sh compatible)
#
# Env: EMS_DIR=/path/to/checkout  (default: this repo when run from a clone, else
# ~/EnergyManagementSystem). Idempotent: re-running with nothing new to pull is a rebuild.
#
# Smoke:  ./scripts/upgrade.sh --dry-run
# Tests:  uv run pytest ems/tests/test_upgrade_preserve.py
set -euo pipefail

REPO_URL="https://github.com/jeroenniesen/EnergyManagementSystem"
BRANCH="main"
DRY_RUN=0
NO_RESTART=0
MERGE_KEYS=0
INSTALL_ARGS=()

say()  { printf '\033[1;36m▸ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,38p' "$0" | sed 's/^# \?//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage ;;
    --dry-run) DRY_RUN=1 ;;
    --no-restart|--no-start) NO_RESTART=1 ;;
    --merge-keys) MERGE_KEYS=1 ;;
    --foreground) INSTALL_ARGS+=(--foreground) ;;
    --branch)
      [ $# -ge 2 ] || die "--branch requires a value"
      BRANCH="$2"
      shift
      ;;
    --branch=*) BRANCH="${1#--branch=}" ;;
    *) die "Unknown flag: $1 (try --help)" ;;
  esac
  shift
done
[ "$NO_RESTART" = 1 ] && INSTALL_ARGS+=(--no-start)

# Resolve install root: EMS_DIR, else this script's repo (when not curl|bash), else ~/…
SCRIPT_PATH="${BASH_SOURCE[0]:-}"
SCRIPT_REPO=""
if [ -n "$SCRIPT_PATH" ] && [ -f "$SCRIPT_PATH" ]; then
  SCRIPT_REPO="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
fi
if [ -n "${EMS_DIR:-}" ]; then
  TARGET="$EMS_DIR"
elif [ -n "$SCRIPT_REPO" ] && [ -f "$SCRIPT_REPO/scripts/install.sh" ]; then
  TARGET="$SCRIPT_REPO"
else
  TARGET="$HOME/EnergyManagementSystem"
fi

PRESERVE_PY=""
resolve_preserve_py() {
  if [ -f "$TARGET/scripts/upgrade_preserve.py" ]; then
    PRESERVE_PY="$TARGET/scripts/upgrade_preserve.py"
  elif [ -n "$SCRIPT_REPO" ] && [ -f "$SCRIPT_REPO/scripts/upgrade_preserve.py" ]; then
    PRESERVE_PY="$SCRIPT_REPO/scripts/upgrade_preserve.py"
  else
    PRESERVE_PY=""
  fi
}

run_preserve() {
  resolve_preserve_py
  if [ -z "$PRESERVE_PY" ]; then
    warn "upgrade_preserve.py not found — arming verify skipped"
    return 0
  fi
  # Prefer the install venv (PyYAML already synced); fall back to uv / system python3.
  if [ -x "$TARGET/.venv/bin/python" ]; then
    "$TARGET/.venv/bin/python" "$PRESERVE_PY" "$@"
  elif command -v uv >/dev/null 2>&1 && [ -f "$TARGET/pyproject.toml" ]; then
    ( cd "$TARGET" && uv run python "$PRESERVE_PY" "$@" )
  else
    python3 "$PRESERVE_PY" "$@"
  fi
}

[ -d "$TARGET" ] || die "No install found at $TARGET.
  Install first:  curl -fsSL $REPO_URL/raw/$BRANCH/scripts/bootstrap.sh | bash
  Or point at it: EMS_DIR=/path/to/EnergyManagementSystem $0"

cd "$TARGET"
CONFIG="$TARGET/config.yaml"
DATA_DIR="$TARGET/ems/data"
BACKUP_ROOT="$DATA_DIR/upgrade-backups"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BACKUP_ROOT/$TS"

say "Upgrade target: $TARGET  (branch=$BRANCH)"
[ "$DRY_RUN" = 1 ] && say "Dry-run — no files will change, no service restart"

# ---------------------------------------------------------------------------
# 1. Backup
# ---------------------------------------------------------------------------
backup_files() {
  mkdir -p "$BACKUP_DIR"
  local manifest="$BACKUP_DIR/MANIFEST.txt"
  {
    echo "ems_upgrade_backup $TS"
    echo "target=$TARGET"
    echo "branch=$BRANCH"
    echo "host=$(hostname 2>/dev/null || true)"
    echo "user=${USER:-}"
  } > "$manifest"

  if [ -f "$CONFIG" ]; then
    cp -p "$CONFIG" "$BACKUP_DIR/config.yaml"
    echo "config.yaml" >> "$manifest"
    say "Backed up config.yaml → $BACKUP_DIR/config.yaml"
  else
    warn "No config.yaml at $CONFIG (fresh/broken install?)"
  fi

  local f
  for f in secrets.yaml .env; do
    if [ -f "$TARGET/$f" ]; then
      cp -p "$TARGET/$f" "$BACKUP_DIR/$f"
      echo "$f" >> "$manifest"
    fi
  done
  shopt -s nullglob
  for f in "$TARGET"/*.local.yaml; do
    cp -p "$f" "$BACKUP_DIR/$(basename "$f")"
    echo "$(basename "$f")" >> "$manifest"
  done
  shopt -u nullglob

  # Settings live in SQLite under ems/data — record presence; do not copy the DB by default
  # (can be large / locked). Daily VACUUM backups already rotate under ems/data/backups/.
  if [ -d "$DATA_DIR" ]; then
    echo "data_dir=$DATA_DIR" >> "$manifest"
    if [ -f "$DATA_DIR/ems.sqlite" ]; then
      local sz
      sz="$(wc -c < "$DATA_DIR/ems.sqlite" | tr -d ' ')"
      echo "ems.sqlite_bytes=$sz" >> "$manifest"
      say "Runtime settings/history DB present (ems/data/ems.sqlite, ${sz} bytes) — left in place"
    else
      say "No ems.sqlite yet — Settings store will be created on next boot"
    fi
  else
    mkdir -p "$DATA_DIR"
    echo "data_dir_created=1" >> "$manifest"
  fi

  if [ -f "$BACKUP_DIR/config.yaml" ]; then
    say "Pre-upgrade arming:"
    run_preserve snapshot "$BACKUP_DIR/config.yaml" || true
  fi
}

if [ "$DRY_RUN" = 1 ]; then
  say "Would create backup under $BACKUP_DIR"
  [ -f "$CONFIG" ] && run_preserve snapshot "$CONFIG" || true
  if [ -d "$TARGET/.git" ] && command -v git >/dev/null 2>&1; then
    say "Would: git fetch + ff-only merge of origin/$BRANCH (config.yaml side-stepped then restored)"
  else
    say "Would: download tarball refs/heads/$BRANCH and rsync excluding config.yaml + ems/data"
  fi
  [ "$MERGE_KEYS" = 1 ] && say "Would: merge missing keys from new upstream starter into operator config"
  if [ "$NO_RESTART" = 1 ]; then
    say "Would: ./scripts/install.sh --no-start"
  else
    say "Would: ./scripts/install.sh  (rebuild + restart LaunchAgent / systemd --user)"
  fi
  ok "Dry-run complete — no changes made"
  exit 0
fi

backup_files

# ---------------------------------------------------------------------------
# 2. Update code without clobbering operator config
# ---------------------------------------------------------------------------
UPSTREAM_STARTER="$BACKUP_DIR/config.yaml.upstream-after-pull"

side_step_config() {
  if [ -f "$CONFIG" ]; then
    mv "$CONFIG" "$BACKUP_DIR/config.yaml.aside"
  fi
}

restore_operator_config() {
  if [ -f "$BACKUP_DIR/config.yaml" ]; then
    cp -p "$BACKUP_DIR/config.yaml" "$CONFIG"
    ok "Restored operator config.yaml (byte-for-byte from backup)"
  elif [ -f "$BACKUP_DIR/config.yaml.aside" ]; then
    mv "$BACKUP_DIR/config.yaml.aside" "$CONFIG"
    ok "Restored operator config.yaml from aside copy"
  fi
  local f
  for f in secrets.yaml .env; do
    if [ -f "$BACKUP_DIR/$f" ] && [ ! -f "$TARGET/$f" ]; then
      cp -p "$BACKUP_DIR/$f" "$TARGET/$f"
    fi
  done
  shopt -s nullglob
  for f in "$BACKUP_DIR"/*.local.yaml; do
    local base
    base="$(basename "$f")"
    if [ ! -f "$TARGET/$base" ]; then
      cp -p "$f" "$TARGET/$base"
    fi
  done
  shopt -u nullglob
}

update_via_git() {
  # Brace ${BRANCH}: under set -u, macOS bash can treat unbraced $BRANCH + U+2026
  # ellipsis glued to the name as an unbound parameter. Keep the ellipsis literal.
  say "Fetching origin/${BRANCH}..."
  git fetch --prune origin "$BRANCH"

  local cur
  cur="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo HEAD)"

  # Move operator config aside so checkout/merge cannot abort on local edits and cannot
  # leave the tracked mock starter in place after the upgrade.
  side_step_config

  if [ "$cur" != "$BRANCH" ] && [ "$cur" != "HEAD" ]; then
    warn "Checkout is on '$cur' — switching to '$BRANCH' for the upgrade"
    git checkout "$BRANCH"
  fi

  # Put a clean tracked starter at config.yaml so ff-merge can touch that path.
  if git show "origin/$BRANCH:config.yaml" >/dev/null 2>&1; then
    git checkout "origin/$BRANCH" -- config.yaml
  fi

  say "Fast-forward merge origin/${BRANCH}..."
  if ! git merge --ff-only "origin/$BRANCH"; then
    restore_operator_config
    die "git merge --ff-only origin/$BRANCH failed (diverged history?).
  Resolve manually, then re-run. Your config backup is at:
    $BACKUP_DIR/config.yaml"
  fi

  if [ -f "$CONFIG" ]; then
    cp -p "$CONFIG" "$UPSTREAM_STARTER"
  fi
  restore_operator_config
}

update_via_tarball() {
  say "Downloading snapshot (git unavailable) — excluding config.yaml + ems/data…"
  local tmp
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/ems-upgrade.XXXXXX")"
  curl -fsSL "$REPO_URL/archive/refs/heads/$BRANCH.tar.gz" \
    | tar -xz -C "$tmp" --strip-components=1

  side_step_config
  if command -v rsync >/dev/null 2>&1; then
    rsync -a \
      --exclude config.yaml \
      --exclude ems/data/ \
      --exclude .git/ \
      --exclude .venv/ \
      --exclude node_modules/ \
      --exclude .tools/ \
      "$tmp"/ "$TARGET"/
  else
    ( cd "$tmp" && tar -cf - \
        --exclude=config.yaml \
        --exclude=ems/data \
        --exclude=.git \
        --exclude=.venv \
        --exclude=node_modules \
        --exclude=.tools \
        . ) | ( cd "$TARGET" && tar -xf - )
  fi
  if [ -f "$tmp/config.yaml" ]; then
    cp -p "$tmp/config.yaml" "$UPSTREAM_STARTER"
  fi
  restore_operator_config
  rm -rf "$tmp"
}

if [ -d "$TARGET/.git" ] && command -v git >/dev/null 2>&1; then
  update_via_git
else
  update_via_tarball
fi

if [ "$MERGE_KEYS" = 1 ] && [ -f "$UPSTREAM_STARTER" ] && [ -f "$CONFIG" ]; then
  say "Merging missing keys from upstream starter (--merge-keys)…"
  run_preserve merge-missing "$CONFIG" "$UPSTREAM_STARTER" \
    || warn "merge-missing failed (config left as restored backup)"
fi

# ---------------------------------------------------------------------------
# 3. Verify arming — never leave mock/dev.mode drift after a live install
# ---------------------------------------------------------------------------
if [ -f "$BACKUP_DIR/config.yaml" ] && [ -f "$CONFIG" ]; then
  say "Verifying arming keys survived the upgrade…"
  if ! run_preserve verify "$BACKUP_DIR/config.yaml" "$CONFIG"; then
    warn "Restoring backup again after verify failure…"
    cp -p "$BACKUP_DIR/config.yaml" "$CONFIG"
    if ! run_preserve verify "$BACKUP_DIR/config.yaml" "$CONFIG"; then
      die "Operator config could not be verified after restore. Backup is safe at:
  $BACKUP_DIR/config.yaml
  Re-copy it to $CONFIG manually before starting the service."
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 4. Rebuild + restart (install.sh is idempotent)
# ---------------------------------------------------------------------------
resolve_preserve_py

say "Rebuilding dashboard + syncing Python env…"
if [ ! -f "$TARGET/scripts/install.sh" ]; then
  die "scripts/install.sh missing after update — tree looks incomplete"
fi
chmod +x "$TARGET/scripts/install.sh" "$TARGET/scripts/upgrade.sh" \
  "$TARGET/scripts/upgrade_preserve.py" 2>/dev/null || true

if [ "$NO_RESTART" = 1 ]; then
  say "Updating install without restart…"
  ./scripts/install.sh "${INSTALL_ARGS[@]}"
  ok "Code updated. Config backup: $BACKUP_DIR
  Start/restart when ready: ./scripts/install.sh   or   ./scripts/restart.sh"
  exit 0
fi

say "Rebuilding + restarting service…"
if [ ${#INSTALL_ARGS[@]} -gt 0 ]; then
  exec ./scripts/install.sh "${INSTALL_ARGS[@]}"
fi
exec ./scripts/install.sh
