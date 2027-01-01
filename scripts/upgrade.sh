#!/usr/bin/env bash
#
# Upgrade a RUNNING install to the latest release — preserving operator configuration.
#
# By default this installs the newest eligible published release (vMAJOR.MINOR.PATCH, see docs/releasing.md),
# not whatever is on main. Follow main instead with --branch main, or pin a release with --ref.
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
#   1. Back up config (+ local secrets), the database and the built dashboard under
#      ems/data/upgrade-backups/<timestamp>/ (database copies: the newest two are kept)
#   2. Update code (check out the latest release tag, or tarball) without clobbering that config
#      — if the working tree has staged/unstaged tracked edits (e.g. a dirty
#        scripts/upgrade.sh), stash or backup them first so ff-only merge can proceed,
#        then restore/report leftovers. Never discards live config.yaml or ems/data/.
#   3. Restore operator config.yaml; verify arming keys did not drift to mock
#   4. Rebuild dashboard + sync Python env + restart LaunchAgent / systemd --user
#   5. When the new version does not build or start: put the previous version back and start it
#      (the database too, but only when the new version had already changed its schema)
#
# Flags
#   --dry-run       Show the plan (backup path, pull/tar, restore, restart); change nothing
#   --no-restart    Update + rebuild but skip service reload (passes --no-start to install.sh)
#   --merge-keys    After restore, fill *missing* yaml keys from the new upstream starter
#                   (operator values always win; rewrites yaml and drops comments)
#   --ref REF       Install this release tag (e.g. v0.2.0) or branch instead of the latest release
#   --branch NAME   Follow a branch (e.g. main) instead of releases: git fetch + ff-only merge
#   --channel NAME  quiet: only releases that have been out for 7 days; direct: the newest release.
#                   Remembered for the next upgrade. New installs start on quiet, installs from
#                   before this option stay on direct. --ref and --branch ignore it.
#   --no-db-backup  Skip the database copy (not enough disk space)
#   --foreground    Passed through to install.sh
#   --no-start      Alias of --no-restart (install.sh compatible)
#
# Env: EMS_DIR=/path/to/checkout  (default: this repo when run from a clone, else
# ~/EnergyManagementSystem). EMS_REF=<tag|branch> is the same as --ref. Idempotent: re-running
# with nothing new to pull is a rebuild. An install that is already newer than the latest
# release (it used to follow main) is left on its code and only rebuilt — never downgraded.
#
# Smoke:  ./scripts/upgrade.sh --dry-run
# Tests:  uv run pytest ems/tests/test_upgrade_preserve.py
set -euo pipefail

# The managed agent owns the Core lifecycle until the original service is restored.
if [ "$(uname -s)" = Darwin ] && grep -q 'supervisor[.]pyz' \
  "$HOME/Library/LaunchAgents/com.jeroenniesen.ems.plist" 2>/dev/null; then
  echo "Managed by EMS Supervisor. See docs/supervisor.md before changing this service." >&2
  exit 1
fi

REPO_URL="${EMS_REPO_URL:-https://github.com/jeroenniesen/EnergyManagementSystem}"
RELEASES_API="${EMS_RELEASES_API:-https://api.github.com/repos/jeroenniesen/EnergyManagementSystem/releases}"
QUIET_DAYS=7
CHANNEL=""
DB_BACKUP=1
BRANCH="main"
# What to install: "" = the latest stable release tag (default); a tag (vX.Y.Z) or a branch name
# otherwise. A value that looks like a version tag is installed as a release; anything else is
# followed as a branch. EMS_REF is the curl|bash friendly spelling of --ref.
REF="${EMS_REF:-}"
DRY_RUN=0
NO_RESTART=0
MERGE_KEYS=0
FOREGROUND=0
INSTALL_ARGS=()
# Dirty-tree autostash state — always set so `set -u` is safe even when unused.
DIRTY_STASH_CREATED=0
DIRTY_STASH_MESSAGE=""
DIRTY_BACKUP_DIR=""

say()  { printf '\033[1;36m▸ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \?//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage ;;
    --dry-run) DRY_RUN=1 ;;
    --no-restart|--no-start) NO_RESTART=1 ;;
    --merge-keys) MERGE_KEYS=1 ;;
    --foreground) FOREGROUND=1; INSTALL_ARGS+=(--foreground) ;;
    --no-db-backup) DB_BACKUP=0 ;;
    --channel) [ $# -ge 2 ] || die "--channel requires quiet or direct"; CHANNEL="$2"; shift ;;
    --channel=*) CHANNEL="${1#--channel=}" ;;
    --branch|--ref)
      [ $# -ge 2 ] || die "$1 requires a value"
      REF="$2"
      shift
      ;;
    --branch=*) REF="${1#--branch=}" ;;
    --ref=*) REF="${1#--ref=}" ;;
    *) die "Unknown flag: $1 (try --help)" ;;
  esac
  shift
done
[ "$NO_RESTART" = 1 ] && INSTALL_ARGS+=(--no-start)

# Release tags are vMAJOR.MINOR.PATCH; a "-suffix" (v0.2.0-rc.1) is a pre-release that the
# default channel skips. Anything that is not a version tag is treated as a branch.
is_version_tag() { [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; }
if [ -n "$REF" ] && ! is_version_tag "$REF"; then
  BRANCH="$REF"
fi
# MODE: release (latest tag), tag (pinned tag) or branch.
if [ -z "$REF" ]; then
  MODE="release"
elif is_version_tag "$REF"; then
  MODE="tag"
else
  MODE="branch"
fi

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
  Install first:  curl -fsSL $REPO_URL/raw/main/scripts/bootstrap.sh | bash
  Or point at it: EMS_DIR=/path/to/EnergyManagementSystem $0"

# Never as root, and stop before git/npm when an earlier sudo run left root-owned files.
PREFLIGHT=""
for _pf in "$TARGET/scripts/preflight.sh" "${SCRIPT_REPO:+$SCRIPT_REPO/scripts/preflight.sh}"; do
  if [ -n "$_pf" ] && [ -f "$_pf" ]; then PREFLIGHT="$_pf"; break; fi
done
if [ -n "$PREFLIGHT" ]; then
  # shellcheck source=scripts/preflight.sh
  . "$PREFLIGHT"
  ems_refuse_root
  ems_check_ownership "$TARGET" "${npm_config_cache:-$HOME/.npm}"
elif [ "$(id -u)" = "0" ] && [ "${EMS_ALLOW_ROOT:-0}" != "1" ]; then
  die "Do not run the upgrade with sudo or as root — run it as the user that owns $TARGET."
fi

cd "$TARGET"
CONFIG="$TARGET/config.yaml"
DATA_DIR="$TARGET/ems/data"
BACKUP_ROOT="$DATA_DIR/upgrade-backups"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BACKUP_ROOT/$TS"

CHANNEL_FILE="$DATA_DIR/update-channel"
CHANNEL_GIVEN="$CHANNEL"
if [ -z "$CHANNEL" ] && [ -f "$CHANNEL_FILE" ]; then
  CHANNEL="$(tr -d '[:space:]' < "$CHANNEL_FILE")"
fi
CHANNEL="${CHANNEL:-direct}"
case "$CHANNEL" in
  quiet|direct) ;;
  *) die "Unknown channel '$CHANNEL': use --channel quiet or --channel direct" ;;
esac

case "$MODE" in
  release) say "Upgrade target: $TARGET  (latest release, channel $CHANNEL)" ;;
  tag)     say "Upgrade target: $TARGET  (release $REF)" ;;
  *)       say "Upgrade target: $TARGET  (branch=${BRANCH})" ;;
esac
[ "$DRY_RUN" = 1 ] && say "Dry-run — no files will change, no service restart"

# The install's own Python when it is there, else the system's. Standard library only.
run_python() {
  if [ -x "$TARGET/.venv/bin/python" ]; then
    "$TARGET/.venv/bin/python" "$@"
  else
    python3 "$@"
  fi
}

# ---------------------------------------------------------------------------
# 1. Backup
# ---------------------------------------------------------------------------
# The first `key: value` with this key in config.yaml, without quotes and comment.
yaml_value() {
  sed -nE "s/^[[:space:]]+$1:[[:space:]]*(.*)$/\1/p" "$CONFIG" 2>/dev/null | head -n 1 \
    | sed -E 's/[[:space:]]+#.*$//; s/^["'"'"']//; s/["'"'"'][[:space:]]*$//; s/[[:space:]]+$//'
}

# Where EMS keeps its database: EMS_DB_PATH, else history.db_path in config.yaml (like ems/config.py).
DB="${EMS_DB_PATH:-}"
[ -n "$DB" ] || DB="$(yaml_value db_path)"
DB="${DB:-ems/data/ems.sqlite}"
case "$DB" in /*) ;; *) DB="$TARGET/$DB" ;; esac

# A consistent copy of the live database, for when the new version changes it and then fails.
backup_database() {
  if [ "$DB_BACKUP" = 0 ]; then
    return 0
  fi
  if [ ! -s "$DB" ]; then
    warn "No database at $DB, so there is nothing to copy"
    return 0
  fi
  # Older copies first: they may be what fills the disk. The newest one stays.
  local old
  # shellcheck disable=SC2012  # names are our own timestamps
  ls -1d "$BACKUP_ROOT"/*/ems.sqlite 2>/dev/null | sort -r | tail -n +2 \
    | while IFS= read -r old; do rm -f "$old"; done || true
  local need free
  need=$(( $(wc -c < "$DB") / 1024 + 1 ))
  free="$(df -Pk "$DATA_DIR" | awk 'NR==2 {print $4}')"
  if [ "$free" -lt $(( need * 2 + 512000 )) ]; then
    die "Not enough free disk space for a safe upgrade: $(( free / 1024 )) MB free, $(( (need * 2 + 512000) / 1024 )) MB needed.
  Nothing was changed. Free some space, or upgrade without a database copy: --no-db-backup"
  fi
  say "Copying the database..."
  if run_python - "$DB" "$BACKUP_DIR/ems.sqlite" <<'PY'
import sqlite3
import sys

source = sqlite3.connect(sys.argv[1], timeout=30)
try:
    source.execute("SELECT count(*) FROM sqlite_master")
except sqlite3.DatabaseError as exc:
    print(f"  {exc}", file=sys.stderr)
    raise SystemExit(3)
source.execute("VACUUM INTO ?", (sys.argv[2],))
PY
  then
    ok "Database copied to $BACKUP_DIR/ems.sqlite"
  else
    rm -f "$BACKUP_DIR/ems.sqlite"
    die "The database could not be copied, so this upgrade could not be undone. Nothing was changed.
  Check it with: scripts/verify_backup.py. To upgrade anyway: --no-db-backup"
  fi
}

# What a rollback needs besides config and database.
PREV_SHA=""
PREV_BRANCH=""
backup_code() {
  if [ -d "$TARGET/.git" ] && command -v git >/dev/null 2>&1; then
    PREV_SHA="$(git rev-parse HEAD)"
    PREV_BRANCH="$(git symbolic-ref --quiet --short HEAD || true)"
    echo "previous_sha=$PREV_SHA" >> "$BACKUP_DIR/MANIFEST.txt"
    git diff --binary HEAD -- . ':(exclude)config.yaml' > "$BACKUP_DIR/local-changes.patch" || true
  else
    ( cd "$TARGET" && tar -czf "$BACKUP_DIR/code.tar.gz" \
        --exclude=./ems/data --exclude=./.venv --exclude=./.tools --exclude=./.git \
        --exclude=node_modules . )
  fi
  if [ -f "$TARGET/ems/web/static/dist/index.html" ]; then
    cp -R "$TARGET/ems/web/static/dist" "$BACKUP_DIR/dist"
    # Lets install.sh use this dashboard again without Node or a network.
    if [ -f "$TARGET/scripts/frontend-hash.sh" ]; then
      bash "$TARGET/scripts/frontend-hash.sh" > "$BACKUP_DIR/dist/.prebuilt" || rm -f "$BACKUP_DIR/dist/.prebuilt"
    fi
  fi
}

schema_version() {
  run_python -c 'import sqlite3, sys
print(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("PRAGMA user_version").fetchone()[0])' \
    "$1" 2>/dev/null || echo unknown
}

stop_service() {
  if [ "$(uname -s)" = "Darwin" ]; then
    launchctl unload "$HOME/Library/LaunchAgents/com.jeroenniesen.ems.plist" 2>/dev/null || true
  else
    systemctl --user stop smart-energy-manager.service 2>/dev/null || true
  fi
}

# Put the previous version back after a failed build or start. Best-effort per step: a half
# restored install that starts is better than none, and every original stays in $BACKUP_DIR.
roll_back() {
  warn "The new version did not build or start. Putting the previous version back..."
  if [ "$NO_RESTART" = 0 ]; then stop_service; fi
  if [ -n "$PREV_SHA" ]; then
    if [ -n "$PREV_BRANCH" ]; then
      git checkout --quiet --force -B "$PREV_BRANCH" "$PREV_SHA" || return 1
    else
      git checkout --quiet --force --detach "$PREV_SHA" || return 1
    fi
    if [ -s "$BACKUP_DIR/local-changes.patch" ]; then
      git apply --whitespace=nowarn "$BACKUP_DIR/local-changes.patch" \
        || warn "Your local code changes were not put back; they are in $BACKUP_DIR/local-changes.patch"
    fi
  else
    # Files the new version added to the dashboard sources would make install.sh rebuild it.
    rm -rf "$TARGET/ems/web/frontend/src"
    tar -xzf "$BACKUP_DIR/code.tar.gz" -C "$TARGET" || return 1
  fi
  cp -p "$BACKUP_DIR/config.yaml" "$CONFIG" 2>/dev/null || true
  if [ -d "$BACKUP_DIR/dist" ]; then
    rm -rf "$TARGET/ems/web/static/dist"
    cp -R "$BACKUP_DIR/dist" "$TARGET/ems/web/static/dist"
  fi
  if [ "$NO_RESTART" = 0 ] && [ -f "$BACKUP_DIR/ems.sqlite" ] \
     && [ "$(schema_version "$DB")" != "$(schema_version "$BACKUP_DIR/ems.sqlite")" ]; then
    warn "The new version had changed the database: putting back the copy from before the upgrade"
    local part
    for part in "" -wal -shm; do
      if [ -f "$DB$part" ]; then mv "$DB$part" "$BACKUP_DIR/ems.after-failed-upgrade.sqlite$part"; fi
    done
    cp -p "$BACKUP_DIR/ems.sqlite" "$DB" || return 1
  fi
  # An older install.sh only asks localhost, and calls EMS on another address (web.bind) down.
  run_install || { [ "$NO_RESTART" = 0 ] && ems_answers; }
}

ems_answers() {
  local port bind
  port="$(yaml_value port)"
  bind="${EMS_WEB_BIND:-}"
  [ -n "$bind" ] || bind="$(yaml_value bind)"
  case "$bind" in ""|0.0.0.0|::) return 1 ;; *:*) bind="[$bind]" ;; esac
  curl -gfsS --max-time 5 "http://$bind:${port:-8080}/health/live" >/dev/null 2>&1
}

run_install() {
  if [ ${#INSTALL_ARGS[@]} -gt 0 ]; then
    ./scripts/install.sh "${INSTALL_ARGS[@]}"
  else
    ./scripts/install.sh
  fi
}

remember_channel() {
  if [ -n "$CHANNEL_GIVEN" ]; then
    mkdir -p "$DATA_DIR"
    printf '%s\n' "$CHANNEL" > "$CHANNEL_FILE"
  fi
}

backup_files() {
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"  # config, tokens and the whole history
  local manifest="$BACKUP_DIR/MANIFEST.txt"
  {
    echo "ems_upgrade_backup $TS"
    echo "target=$TARGET"
    echo "mode=$MODE"
    echo "ref=${REF:-latest-release}"
    echo "from=$(git -C "$TARGET" describe --tags --always 2>/dev/null || echo unknown)"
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

  # Settings live in SQLite under ems/data — record presence (the copy is made below).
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

  remember_channel
  backup_database
  backup_code

  if [ -f "$BACKUP_DIR/config.yaml" ]; then
    say "Pre-upgrade arming:"
    run_preserve snapshot "$BACKUP_DIR/config.yaml" || true
  fi
}

if [ "$DRY_RUN" = 1 ]; then
  say "Would create backup under $BACKUP_DIR"
  [ -f "$CONFIG" ] && run_preserve snapshot "$CONFIG" || true
  if [ -d "$TARGET/.git" ] && command -v git >/dev/null 2>&1; then
    case "$MODE" in
      release) say "Would: check the published stable release and its origin/main ancestry" ;;
      tag)     say "Would: check the publication and ancestry of release $REF (config.yaml side-stepped then restored)" ;;
      *)       say "Would: git fetch + ff-only merge of origin/${BRANCH} (config.yaml side-stepped then restored)" ;;
    esac
    # Tracked dirty only (--untracked-files=no): never treat ems/data as blocking.
    if [ -n "$(git -C "$TARGET" status --porcelain --untracked-files=no 2>/dev/null || true)" ]; then
      say "Would: stash/backup staged+unstaged tracked edits before ff-merge, then restore/report"
    fi
  else
    case "$MODE" in
      release) say "Would: download the latest release package, check it against SHA256SUMS and copy it without config.yaml + ems/data" ;;
      tag)     say "Would: download the release package $REF, check it against SHA256SUMS and copy it without config.yaml + ems/data" ;;
      *)       say "Would: download tarball refs/heads/${BRANCH} and rsync excluding config.yaml + ems/data" ;;
    esac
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

# Git tags can predate publication (including the relay-first reservation).
# Resolve once, before touching the service, config, channel file or backups.
# True when release tag $1 is older than $2.
older_release() {
  local a="${1#v}" b="${2#v}"
  [ "$a" != "$b" ] || return 1
  if [ "${a%%-*}" = "${b%%-*}" ]; then
    # 1.2.0-rc.1 comes before 1.2.0; two pre-releases of the same version are not compared.
    [ "$a" != "${a%%-*}" ] && [ "$b" = "${b%%-*}" ]
    return
  fi
  [ "$(printf '%s\n%s\n' "${a%%-*}" "${b%%-*}" | sort -t. -k1,1n -k2,2n -k3,3n | head -n 1)" = "${a%%-*}" ]
}

published_release() {
  local url="$RELEASES_API/latest"
  if [ "$MODE" = tag ]; then
    url="$RELEASES_API/tags/$REF"
  elif [ "$CHANNEL" = quiet ]; then
    url="$RELEASES_API?per_page=100"
  fi
  curl -fsSL --connect-timeout 10 --max-time 40 "$url" | run_python -c '
import json, re, sys
from datetime import datetime, timedelta, timezone
ref, channel, days = sys.argv[1:]
data = json.load(sys.stdin)
many = not ref and channel == "quiet"
if not isinstance(data, list if many else dict):
    sys.exit("Invalid release metadata")
before = datetime.now(timezone.utc) - timedelta(days=int(days) if many else 0)
tags = []
for r in data if many else [data]:
    tag = r["tag_name"]
    if r["draft"] is not False or not r["published_at"]:
        continue
    if ref:
        if tag != ref:
            continue
    elif r["prerelease"] is not False or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        continue
    if datetime.fromisoformat(r["published_at"].replace("Z", "+00:00")) <= before:
        tags.append(tag)
if not many and not tags:
    sys.exit("Release is not published")
print(tags[0] if ref else max(tags, key=lambda t: [int(p) for p in t[1:].split(".")], default=""))
' "$REF" "$CHANNEL" "$QUIET_DAYS"
}

if [ "$MODE" != branch ]; then
  RELEASE_TAG="$(published_release)" || die "Cannot verify a published release. Keeping the current installation."
  if [ -z "$RELEASE_TAG" ]; then
    remember_channel
    ok "No eligible release on the quiet channel. Keeping the current installation."
    exit 0
  fi
  if [ -d "$TARGET/.git" ] && command -v git >/dev/null 2>&1; then
    git fetch --no-tags origin "refs/heads/main:refs/remotes/origin/main" \
      "refs/tags/$RELEASE_TAG:refs/tags/$RELEASE_TAG"
    RELEASE_COMMIT="$(git rev-parse --verify "refs/tags/$RELEASE_TAG^{commit}")"
    git merge-base --is-ancestor "$RELEASE_COMMIT" refs/remotes/origin/main \
      || die "Release $RELEASE_TAG is not on main."
    if [ "$MODE" = release ] && ! git merge-base --is-ancestor "$RELEASE_COMMIT" HEAD; then
      installed_tags="$(git tag --points-at HEAD)"
      while IFS= read -r installed; do
        if is_version_tag "$installed" && older_release "$RELEASE_TAG" "$installed"; then
          remember_channel
          ok "Already on a newer version than $RELEASE_TAG. Keeping the current installation."
          exit 0
        fi
      done <<<"$installed_tags"
    fi
  fi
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

# Porcelain for tracked paths only. Untracked (ems/data, secrets, .env) stay put.
tracked_dirty_status() {
  git status --porcelain --untracked-files=no
}

# Copy dirty tracked paths into BACKUP_DIR/dirty-workdir, then reset them so
# ff-only merge can proceed. Never touches config.yaml (already aside) or ems/data/.
backup_and_clear_dirty_tracked() {
  DIRTY_BACKUP_DIR="$BACKUP_DIR/dirty-workdir"
  mkdir -p "$DIRTY_BACKUP_DIR"
  local line path
  while IFS= read -r line || [ -n "${line}" ]; do
    [ -z "${line}" ] && continue
    # Porcelain: first two cols are XY status; path follows.
    path="${line:3}"
    # Rename/copy: "XY old -> new"
    case "$path" in
      *' -> '*) path="${path##* -> }" ;;
    esac
    # Strip optional porcelain quotes
    path="${path#\"}"
    path="${path%\"}"
    [ -z "${path}" ] && continue
    [ "${path}" = "config.yaml" ] && continue
    case "${path}" in
      ems/data|ems/data/*) continue ;;
    esac
    if [ -e "$TARGET/$path" ] || [ -L "$TARGET/$path" ]; then
      mkdir -p "$DIRTY_BACKUP_DIR/$(dirname "$path")"
      cp -a "$TARGET/$path" "$DIRTY_BACKUP_DIR/$path"
    fi
    # Clear index + worktree for this path (portable: no `git restore` required).
    git reset HEAD -- "$path" >/dev/null 2>&1 || true
    git checkout HEAD -- "$path" >/dev/null 2>&1 || true
  done <<EOF
$(tracked_dirty_status || true)
EOF
  echo "dirty_workdir_backup=$DIRTY_BACKUP_DIR" >> "$BACKUP_DIR/MANIFEST.txt"
  ok "Backed up dirty tracked files → $DIRTY_BACKUP_DIR"
}

# Stash (preferred) or backup+clear tracked dirt so ff-only merge is not blocked
# by a staged scripts/upgrade.sh (Mini tip 1037a6a) or similar local edits.
stash_or_backup_dirty_tree() {
  local dirty
  dirty="$(tracked_dirty_status || true)"
  if [ -z "${dirty}" ]; then
    return 0
  fi

  say "Local tracked changes detected — preserving before ff-merge..."
  printf '%s\n' "$dirty" > "$BACKUP_DIR/pre-merge-dirty-status.txt"
  echo "pre_merge_dirty=1" >> "$BACKUP_DIR/MANIFEST.txt"

  DIRTY_STASH_MESSAGE="ems-upgrade-autostash ${TS}"
  # No -u / --include-untracked: never scoop ems/data, secrets, or .env.
  if git stash push -m "$DIRTY_STASH_MESSAGE" --quiet; then
    if [ -z "$(tracked_dirty_status || true)" ]; then
      DIRTY_STASH_CREATED=1
      echo "dirty_stash_message=$DIRTY_STASH_MESSAGE" >> "$BACKUP_DIR/MANIFEST.txt"
      ok "Stashed local tracked changes ($DIRTY_STASH_MESSAGE)"
      return 0
    fi
    warn "git stash left tracked dirt — falling back to dirty-workdir backup"
  else
    warn "git stash failed — falling back to dirty-workdir backup"
  fi

  backup_and_clear_dirty_tracked
  if [ -n "$(tracked_dirty_status || true)" ]; then
    restore_operator_config
    die "Could not clear tracked local changes for ff-only merge.
  Dirty status saved at: $BACKUP_DIR/pre-merge-dirty-status.txt
  File backup (if any): ${DIRTY_BACKUP_DIR:-"(none)"}
  Config backup: $BACKUP_DIR/config.yaml"
  fi
}

# After merge + operator config restore: pop autostash / report leftovers.
# Always re-assert operator config.yaml so a stash pop cannot clobber live arming.
# On stash-pop conflict: reset tracked files to the ff tip (stash kept) so install.sh
# never runs against <<<<<<< markers — then restore operator config and refuse install
# if any unmerged paths remain.
restore_dirty_tree_after_merge() {
  if [ "${DIRTY_STASH_CREATED}" = 1 ]; then
    local stash_ref=""
    # Match our message; take the newest hit.
    stash_ref="$(
      git stash list --format='%gd %s' 2>/dev/null \
        | awk -v m="$DIRTY_STASH_MESSAGE" 'index($0, m) { print $1; exit }'
    )"
    if [ -n "${stash_ref}" ]; then
      say "Restoring pre-upgrade local changes from ${stash_ref}..."
      if git stash pop "${stash_ref}"; then
        ok "Restored local changes from ${stash_ref}"
      else
        warn "Stash pop had conflicts — resetting tracked files to HEAD (stash kept).
  Re-apply manually from: git stash list  # look for: $DIRTY_STASH_MESSAGE
  Status snapshot: $BACKUP_DIR/pre-merge-dirty-status.txt"
        # Clears UU / conflict markers. Does not touch ignored ems/data or untracked secrets.
        # Must run BEFORE restoring operator config.yaml (reset would replace it with starter).
        git reset --hard HEAD
      fi
    else
      warn "Autostash entry not found (already applied?). See git stash list /
  $BACKUP_DIR/pre-merge-dirty-status.txt"
    fi
  elif [ -n "${DIRTY_BACKUP_DIR}" ] && [ -d "$DIRTY_BACKUP_DIR" ]; then
    warn "Pre-upgrade dirty tracked files backed up at $DIRTY_BACKUP_DIR
  (not auto-merged). Compare and re-apply manually if still needed."
  fi

  # Operator config always wins over anything a stash pop / reset restored.
  if [ -f "$BACKUP_DIR/config.yaml" ]; then
    cp -p "$BACKUP_DIR/config.yaml" "$CONFIG"
  fi

  local unmerged=""
  unmerged="$(git diff --name-only --diff-filter=U 2>/dev/null || true)"
  if [ -n "${unmerged}" ]; then
    die "Unmerged paths remain after dirty-tree restore — refusing install:
  ${unmerged}
  Config backup: $BACKUP_DIR/config.yaml
  Clear with: git reset --hard HEAD && cp -p \"$BACKUP_DIR/config.yaml\" \"$CONFIG\""
  fi
}

update_via_git_tag() {
  local tag="$1"
  local target_sha head_sha
  target_sha="$RELEASE_COMMIT"
  head_sha="$(git rev-parse HEAD)"
  if [ "$target_sha" = "$head_sha" ]; then
    ok "Already on ${tag} — rebuilding only"
    return 0
  fi
  # Never move an install backwards: a checkout that followed main past the newest release keeps
  # its code (and is just rebuilt) until a newer release catches up with it.
  if git merge-base --is-ancestor "$target_sha" "$head_sha" 2>/dev/null; then
    warn "This install is already newer than ${tag} (it followed main) — keeping its code.
  It moves onto releases once a newer one is tagged. Keep following main: --branch main"
    return 0
  fi

  side_step_config
  if git show HEAD:config.yaml >/dev/null 2>&1; then
    git checkout HEAD -- config.yaml
  fi
  stash_or_backup_dirty_tree
  if git show "${target_sha}:config.yaml" >/dev/null 2>&1; then
    git checkout "$target_sha" -- config.yaml
  fi

  say "Checking out release ${tag}..."
  if ! git checkout --quiet --detach "$target_sha"; then
    restore_operator_config
    die "git checkout ${tag} failed. Resolve manually, then re-run. Your config backup is at:
    $BACKUP_DIR/config.yaml
  Autostash (if any): $DIRTY_STASH_MESSAGE"
  fi
  echo "installed_ref=${tag}" >> "$BACKUP_DIR/MANIFEST.txt"

  if [ -f "$CONFIG" ]; then
    cp -p "$CONFIG" "$UPSTREAM_STARTER"
  fi
  restore_operator_config
  restore_dirty_tree_after_merge
  ok "Installed release ${tag}"
}

update_via_git() {
  if [ "$MODE" != "branch" ]; then
    update_via_git_tag "$RELEASE_TAG"
    return 0
  fi
  # Brace ${BRANCH}: under set -u, macOS bash can treat unbraced $BRANCH + U+2026
  # ellipsis glued to the name as an unbound parameter. Keep the ellipsis literal.
  say "Fetching origin/${BRANCH}..."
  git fetch --prune origin "$BRANCH"

  local cur
  cur="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo HEAD)"

  # Move operator config aside so checkout/merge cannot abort on local edits and cannot
  # leave the tracked mock starter in place after the upgrade. Do this *before*
  # stashing so operator config.yaml is never part of the autostash payload.
  side_step_config

  # Rematerialize HEAD's tracked starter at config.yaml so the aside does not look
  # like a worktree deletion to `git stash` / porcelain. Operator bytes are already
  # safe in $BACKUP_DIR/config.yaml and are restored after the merge.
  if git show HEAD:config.yaml >/dev/null 2>&1; then
    git checkout HEAD -- config.yaml
  fi

  # Staged/unstaged tracked dirt (e.g. scripts/upgrade.sh) blocks ff-only merge —
  # stash or backup it now. Untracked ems/data stays untouched.
  stash_or_backup_dirty_tree

  # A detached HEAD (an install that was on a release tag) also switches back to the branch.
  if [ "$cur" != "$BRANCH" ]; then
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
    # Leave autostash in place for the operator; do not drop on merge failure.
    die "git merge --ff-only origin/$BRANCH failed (diverged history?).
  Resolve manually, then re-run. Your config backup is at:
    $BACKUP_DIR/config.yaml
  Autostash (if any): $DIRTY_STASH_MESSAGE
  Dirty snapshot: $BACKUP_DIR/pre-merge-dirty-status.txt"
  fi

  if [ -f "$CONFIG" ]; then
    cp -p "$CONFIG" "$UPSTREAM_STARTER"
  fi
  restore_operator_config
  restore_dirty_tree_after_merge
}

# Download the package that belongs to a release and check it against its SHA256SUMS.
download_release() {
  local tag="$1" dest="$2" file="ems-$1.tar.gz" base="$REPO_URL/releases/download/$1" want got
  say "Downloading release ${tag} (git unavailable)..."
  curl -fsSL "$base/$file" -o "$dest/$file" && curl -fsSL "$base/SHA256SUMS" -o "$dest/SHA256SUMS" \
    || die "Could not download release ${tag}. Nothing was changed. See $REPO_URL/releases"
  want="$(awk -v f="$file" '$2 == f || $2 == "*" f { print $1 }' "$dest/SHA256SUMS")"
  if command -v sha256sum >/dev/null 2>&1; then
    got="$(sha256sum "$dest/$file" | cut -d' ' -f1)"
  else
    got="$(shasum -a 256 "$dest/$file" | cut -d' ' -f1)"
  fi
  if [ -z "$want" ] || [ "$want" != "$got" ]; then
    die "The download of release ${tag} does not match its checksum. Nothing was changed. Try again later."
  fi
  ok "Checksum of $file is correct"
  mkdir "$dest/tree"
  tar -xzf "$dest/$file" -C "$dest/tree" --strip-components=1
}

update_via_tarball() {
  local tag="" work tmp
  if [ "$MODE" != branch ]; then tag="$RELEASE_TAG"; fi
  if [ "$MODE" = release ]; then
    if [ -n "$tag" ] && [ -f "$TARGET/RELEASE" ] \
       && older_release "$tag" "$(tr -d '[:space:]' < "$TARGET/RELEASE")"; then
      warn "This install is already newer than ${tag}: keeping its code"
      return 0
    fi
  fi
  work="$(mktemp -d "${TMPDIR:-/tmp}/ems-upgrade.XXXXXX")"
  tmp="$work/tree"
  if [ -n "$tag" ]; then
    download_release "$tag" "$work"
  else
    say "Downloading ${BRANCH} (git unavailable)..."
    mkdir "$tmp"
    curl -fsSL "$REPO_URL/archive/refs/heads/${BRANCH}.tar.gz" | tar -xz -C "$tmp" --strip-components=1
  fi

  # Sources that a release removed would stay behind and make the prebuilt dashboard look stale.
  if [ -d "$tmp/ems/web/frontend/src" ]; then rm -rf "$TARGET/ems/web/frontend/src"; fi
  side_step_config
  if command -v rsync >/dev/null 2>&1; then
    # --checksum: by default rsync skips a file of the same size and time, such as VERSION.
    rsync -a --checksum \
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
  rm -rf "$work"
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

if [ "$FOREGROUND" = 1 ]; then
  # Runs until Ctrl-C, so its exit says nothing about the upgrade: no automatic rollback here.
  exec ./scripts/install.sh "${INSTALL_ARGS[@]}"
fi

[ "$NO_RESTART" = 1 ] && say "Updating install without restart…" || say "Rebuilding + restarting service…"
if run_install; then
  if [ "$NO_RESTART" = 1 ]; then
    ok "Code updated. Config backup: $BACKUP_DIR
  Start/restart when ready: ./scripts/install.sh   or   ./scripts/restart.sh"
  fi
  exit 0
fi

if roll_back; then
  die "The upgrade failed. The previous version is back$([ "$NO_RESTART" = 1 ] || echo " and running").
  What went wrong is shown above and in $DATA_DIR/server.log. Backup: $BACKUP_DIR"
fi
die "The upgrade failed, and the previous version could not be started either.
  Your settings and history are safe in: $BACKUP_DIR
  Check $DATA_DIR/server.log, then run ./scripts/install.sh. Until EMS runs again the battery keeps
  its last mode: check it in the Indevolt app."
