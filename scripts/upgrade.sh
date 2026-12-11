#!/usr/bin/env bash
#
# Upgrade a RUNNING install to the latest release — preserving operator configuration.
#
# By default this installs the newest tagged release (vMAJOR.MINOR.PATCH, see docs/releasing.md),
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
#   1. Back up config (+ local secrets) under ems/data/upgrade-backups/<timestamp>/
#   2. Update code (check out the latest release tag, or tarball) without clobbering that config
#      — if the working tree has staged/unstaged tracked edits (e.g. a dirty
#        scripts/upgrade.sh), stash or backup them first so ff-only merge can proceed,
#        then restore/report leftovers. Never discards live config.yaml or ems/data/.
#   3. Restore operator config.yaml; verify arming keys did not drift to mock
#   4. Rebuild dashboard + sync Python env + restart LaunchAgent / systemd --user
#
# Flags
#   --dry-run       Show the plan (backup path, pull/tar, restore, restart); change nothing
#   --no-restart    Update + rebuild but skip service reload (passes --no-start to install.sh)
#   --merge-keys    After restore, fill *missing* yaml keys from the new upstream starter
#                   (operator values always win; rewrites yaml and drops comments)
#   --ref REF       Install this release tag (e.g. v0.2.0) or branch instead of the latest release
#   --branch NAME   Follow a branch (e.g. main) instead of releases: git fetch + ff-only merge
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

REPO_URL="https://github.com/jeroenniesen/EnergyManagementSystem"
BRANCH="main"
# What to install: "" = the latest stable release tag (default); a tag (vX.Y.Z) or a branch name
# otherwise. A value that looks like a version tag is installed as a release; anything else is
# followed as a branch. EMS_REF is the curl|bash friendly spelling of --ref.
REF="${EMS_REF:-}"
DRY_RUN=0
NO_RESTART=0
MERGE_KEYS=0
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
  sed -n '2,45p' "$0" | sed 's/^# \?//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage ;;
    --dry-run) DRY_RUN=1 ;;
    --no-restart|--no-start) NO_RESTART=1 ;;
    --merge-keys) MERGE_KEYS=1 ;;
    --foreground) INSTALL_ARGS+=(--foreground) ;;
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

case "$MODE" in
  release) say "Upgrade target: $TARGET  (latest release)" ;;
  tag)     say "Upgrade target: $TARGET  (release $REF)" ;;
  *)       say "Upgrade target: $TARGET  (branch=${BRANCH})" ;;
esac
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
    case "$MODE" in
      release) say "Would: git fetch --tags + check out the newest vX.Y.Z release tag (config.yaml side-stepped then restored; falls back to origin/main when no release exists)" ;;
      tag)     say "Would: git fetch --tags + check out release $REF (config.yaml side-stepped then restored)" ;;
      *)       say "Would: git fetch + ff-only merge of origin/${BRANCH} (config.yaml side-stepped then restored)" ;;
    esac
    # Tracked dirty only (--untracked-files=no): never treat ems/data as blocking.
    if [ -n "$(git -C "$TARGET" status --porcelain --untracked-files=no 2>/dev/null || true)" ]; then
      say "Would: stash/backup staged+unstaged tracked edits before ff-merge, then restore/report"
    fi
  else
    case "$MODE" in
      release) say "Would: download the latest release tarball and rsync excluding config.yaml + ems/data" ;;
      tag)     say "Would: download tarball refs/tags/$REF and rsync excluding config.yaml + ems/data" ;;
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

# Newest stable release tag known locally (after a fetch --tags); empty when there is none.
latest_local_release_tag() {
  git tag -l 'v[0-9]*' --sort=-v:refname 2>/dev/null \
    | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true
}

# Newest stable release from GitHub (for installs without git): follow the /releases/latest
# redirect, which needs no API token and no JSON parser. Empty when no release is published.
latest_remote_release_tag() {
  local url tag
  url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$REPO_URL/releases/latest" 2>/dev/null || true)"
  tag="${url##*/tag/}"
  if [ "$tag" != "$url" ] && is_version_tag "$tag"; then
    printf '%s\n' "$tag"
  fi
}

update_via_git_tag() {
  local tag="$1"
  local target_sha head_sha
  target_sha="$(git rev-parse "refs/tags/${tag}^{commit}")"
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
  if git show "${tag}:config.yaml" >/dev/null 2>&1; then
    git checkout "$tag" -- config.yaml
  fi

  say "Checking out release ${tag}..."
  if ! git checkout --quiet --detach "$tag"; then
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
    say "Fetching release tags..."
    git fetch --tags --force origin
    local tag="$REF"
    if [ "$MODE" = "release" ]; then
      tag="$(latest_local_release_tag)"
    fi
    if [ -n "$tag" ]; then
      git rev-parse -q --verify "refs/tags/${tag}" >/dev/null \
        || die "Release ${tag} not found. See $REPO_URL/releases"
      update_via_git_tag "$tag"
      return 0
    fi
    warn "No release has been published yet — following origin/${BRANCH} instead"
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

update_via_tarball() {
  local archive="refs/heads/${BRANCH}"
  if [ "$MODE" = "tag" ]; then
    archive="refs/tags/${REF}"
  elif [ "$MODE" = "release" ]; then
    local tag
    tag="$(latest_remote_release_tag)"
    if [ -n "$tag" ]; then
      archive="refs/tags/${tag}"
    else
      warn "No release has been published yet — downloading ${BRANCH} instead"
    fi
  fi
  say "Downloading ${archive#refs/*/} (git unavailable) — excluding config.yaml + ems/data…"
  local tmp
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/ems-upgrade.XXXXXX")"
  curl -fsSL "$REPO_URL/archive/${archive}.tar.gz" \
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
