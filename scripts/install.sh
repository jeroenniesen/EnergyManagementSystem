#!/usr/bin/env bash
#
# One-command installer for the Smart Energy Manager on macOS or Linux.
#
#   git clone https://github.com/jeroenniesen/EnergyManagementSystem.git
#   cd EnergyManagementSystem
#   ./scripts/install.sh
#
# Or without git and Node: download ems-vX.Y.Z.zip (or .tar.gz) from GitHub Releases, unpack it,
# and run ./scripts/install.sh inside it.
#
# Then open http://localhost:8080 and configure everything in the UI (devices, prices, location,
# tokens, AI key). No credentials live in this repo — you add them through the web interface.
# On a fresh install the service listens on localhost only until the first admin exists; restart
# after onboarding (or set EMS_WEB_TOKEN before start) to enable LAN access.
#
# What it does (idempotent, no sudo, no system-wide changes):
#   1. installs `uv` (user-local) if missing — manages Python 3.12 for you
#   2. uses your Node if present (>=20.19 or >=22.12, what Vite 8 needs), else downloads a repo-local Node just for the build
#      (skipped for a release package from GitHub Releases: its dashboard is prebuilt)
#   3. builds the React dashboard (unless prebuilt) and syncs the Python environment
#   4. installs LaunchAgent (macOS) or a systemd user service (Linux), plus the external watchdog
#   5. starts it now and prints the URL
#
# Flags: --foreground (run in this terminal, skip auto-start)   --no-start (set up only)
set -euo pipefail

# The managed agent owns the Core lifecycle until the original service is restored.
if [ "$(uname -s)" = Darwin ] && grep -q 'supervisor[.]pyz' \
  "$HOME/Library/LaunchAgents/com.jeroenniesen.ems.plist" 2>/dev/null; then
  echo "Managed by EMS Supervisor. See docs/supervisor.md before changing this service." >&2
  exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
NODE_VERSION="v22.24.0"
LABEL="com.jeroenniesen.ems"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
# External watchdog (#478): a separate, short-lived check every minute — it notices when EMS itself
# is down, wedged or restart-looping (the in-process heartbeat can't report its own death).
WD_LABEL="com.jeroenniesen.ems.watchdog"
WD_PLIST="$HOME/Library/LaunchAgents/$WD_LABEL.plist"
PORT="$(grep -E '^[[:space:]]*port:' config.yaml | head -1 | grep -oE '[0-9]+' || echo 8080)"
FOREGROUND=0; START=1
# How long the new version may take to answer. A database migration runs before the first answer.
START_WAIT="${EMS_START_WAIT:-180}"
for a in "$@"; do case "$a" in --foreground) FOREGROUND=1;; --no-start) START=0;; esac; done

say() { printf '\033[1;36m▸ %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

OS="$(uname -s)"
case "$OS" in
  Darwin|Linux) ;;
  *) die "Unsupported operating system: $OS (use --foreground on a supported macOS or Linux host)" ;;
esac

# Never as root, and nothing in the checkout (or npm's cache) owned by someone else: a single
# earlier `sudo` run otherwise makes npm/uv/git fail halfway with EACCES.
# shellcheck source=scripts/preflight.sh
. "$REPO/scripts/preflight.sh"
ems_refuse_root
ems_check_ownership "$REPO" "${npm_config_cache:-$HOME/.npm}"

# Linux auto-start needs a reachable systemd *user* manager. Check before the (slow) build so a
# shell without a login session (su / sudo -u / cron) fails fast with a fix instead of at the end.
if [ "$OS" = "Linux" ] && [ "$FOREGROUND" = "0" ] && [ "$START" = "1" ]; then
  command -v systemctl >/dev/null 2>&1 || die "systemctl is required for Linux auto-start; use --foreground instead"
  # shellcheck source=scripts/systemd-user.sh
  . "$REPO/scripts/systemd-user.sh"
  if ! ems_systemd_user_ready; then
    ems_systemd_user_help
    die "systemctl --user is not reachable from this shell (see above)"
  fi
fi

# 1. uv (Python toolchain) -----------------------------------------------------------------------
if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (Python package/Python-version manager)…"
  # Download then run: `curl | sh` under `set -o pipefail` can exit 141 (SIGPIPE) after `sh`
  # finishes, even when the install succeeded — make upgrade then falsely fails.
  _uv_installer="$(mktemp "${TMPDIR:-/tmp}/ems-uv-install.XXXXXX")"
  curl -LsSf https://astral.sh/uv/install.sh -o "$_uv_installer"
  sh "$_uv_installer"
  rm -f "$_uv_installer"
fi
# Make uv visible in this shell whether it landed in ~/.local/bin or ~/.cargo/bin.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
command -v uv >/dev/null 2>&1 || die "uv install failed — see https://docs.astral.sh/uv/"
UV="$(command -v uv)"
say "uv: $UV"

# 2. Node (only needed to build the dashboard) ---------------------------------------------------
# A release package (ems-vX.Y.Z.zip / .tar.gz from GitHub Releases) ships the dashboard prebuilt,
# with a fingerprint of its sources. Skip Node and the build only while those sources are unchanged.
PREBUILT=0
if [ -f ems/web/static/dist/.prebuilt ] && [ -f ems/web/static/dist/index.html ] \
   && [ "$(cat ems/web/static/dist/.prebuilt)" = "$(bash scripts/frontend-hash.sh 2>/dev/null || true)" ]; then
  PREBUILT=1
fi
# Vite 8 (the dashboard build) needs Node ^20.19 or >=22.12; an older Node fails mid-build.
node_ok() {
  local v major minor
  v="$(node -v 2>/dev/null | sed -E 's/^v//')" || return 1
  major="${v%%.*}"; minor="$(echo "$v" | cut -d. -f2)"
  [ "$major" -ge 23 ] 2>/dev/null && return 0
  [ "$major" -eq 22 ] 2>/dev/null && [ "$minor" -ge 12 ] && return 0
  [ "$major" -eq 20 ] 2>/dev/null && [ "$minor" -ge 19 ] && return 0
  return 1
}
if [ "$PREBUILT" = 1 ]; then
  say "Dashboard is prebuilt (release package); Node is not needed"
elif command -v node >/dev/null 2>&1 && node_ok; then
  say "Using existing Node $(node -v)"
else
  arch="$(uname -m)"; [ "$arch" = "arm64" ] && narch="arm64" || narch="x64"
  os="darwin"; [ "$(uname -s)" = "Linux" ] && os="linux"
  pkg="node-${NODE_VERSION}-${os}-${narch}"
  if [ ! -x ".tools/$pkg/bin/node" ]; then
    say "Downloading a local Node ($NODE_VERSION $os-$narch) just for the build…"
    mkdir -p .tools
    # Download then extract: `curl | tar` under `set -o pipefail` can exit 141 (SIGPIPE)
    # after tar finishes reading, even when the extract succeeded.
    _node_tgz="$(mktemp "${TMPDIR:-/tmp}/ems-node.XXXXXX.tar.gz")"
    curl -LsSf "https://nodejs.org/dist/${NODE_VERSION}/${pkg}.tar.gz" -o "$_node_tgz"
    tar -xz -C .tools -f "$_node_tgz"
    rm -f "$_node_tgz"
  fi
  export PATH="$REPO/.tools/$pkg/bin:$PATH"
  say "Using local Node $(node -v)"
fi

# 3. Build the dashboard + sync the Python env ---------------------------------------------------
if [ "$PREBUILT" = 1 ]; then
  say "Using the prebuilt dashboard"
else
  say "Building the dashboard (React/Vite)…"
  ( cd ems/web/frontend && npm ci --no-audit --no-fund && npm run build )
  # A fresh build is not the packaged one: drop a stale marker so it is never trusted later.
  rm -f ems/web/static/dist/.prebuilt
fi
say "Syncing the Python environment (uv will fetch Python 3.12 if needed)…"
"$UV" sync
mkdir -p ems/data   # SQLite history + UI settings live here (gitignored)

START_CMD=("$UV" run python -m ems.main)

# The first `key: value` with this key in config.yaml, without quotes and comment.
yaml_value() {
  sed -nE "s/^[[:space:]]+$1:[[:space:]]*(.*)$/\1/p" "config.yaml" 2>/dev/null | head -n 1 \
    | sed -E 's/[[:space:]]+#.*$//; s/^["'"'"']//; s/["'"'"'][[:space:]]*$//; s/[[:space:]]+$//'
}

# Which process answers on the port now. The old one can keep answering for a few seconds while it
# shuts down; that must not count as the new version being up.
# EMS bound to one address (web.bind) does not answer on localhost; before the first admin exists it
# answers only there. So ask both.
BIND="${EMS_WEB_BIND:-}"
[ -n "$BIND" ] || BIND="$(yaml_value bind)"
case "$BIND" in ""|0.0.0.0|::|localhost|127.*) HOSTS="127.0.0.1" ;; *:*) HOSTS="127.0.0.1 [$BIND]" ;; *) HOSTS="127.0.0.1 $BIND" ;; esac
boot_id() {
  local host id
  for host in $HOSTS; do
    id="$(curl -gfsS --max-time 5 "http://$host:$PORT/health/live" 2>/dev/null \
      | sed -nE 's/.*"boot_id" *: *"([^"]+)".*/\1/p' || true)"
    if [ -n "$id" ]; then printf '%s\n' "$id"; return 0; fi
  done
}
OLD_BOOT="$(boot_id)"

if [ "$START" = "0" ]; then
  say "Setup complete (not started). Run: ${START_CMD[*]}"; exit 0
fi

if [ "$FOREGROUND" = "1" ]; then
  say "Starting in the foreground on http://localhost:$PORT  (Ctrl-C to stop)…"
  exec "${START_CMD[@]}"
fi

# 4. Auto-start service --------------------------------------------------------------------------
if [ "$OS" = "Darwin" ]; then
  say "Installing the auto-start service (LaunchAgent)…"
  mkdir -p "$HOME/Library/LaunchAgents" "$REPO/ems/data"
  NODE_PATH_ENTRY=""; case ":$PATH:" in *":$REPO/.tools/"*) NODE_PATH_ENTRY="$(dirname "$(command -v node)"):";; esac
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key>
  <array>
    <string>$UV</string><string>run</string><string>python</string>
    <string>-m</string><string>ems.main</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>${NODE_PATH_ENTRY}$HOME/.local/bin:$HOME/.cargo/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>EMS_LOG_FILE</key><string>$REPO/ems/data/server.log</string>
    <!-- Under launchd KeepAlive (below), a self-SIGTERM relaunches. This flag arms the in-app
         "Apply & restart" endpoint; without it the endpoint refuses (no supervisor to relaunch). -->
    <key>EMS_SUPERVISED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <!-- App logs go to the size-rotated server.log (EMS_LOG_FILE). launchd captures only pre-logging
       startup/crash output here, which stays tiny (per-request access logging is off). -->
  <key>StandardOutPath</key><string>$REPO/ems/data/server-crash.log</string>
  <key>StandardErrorPath</key><string>$REPO/ems/data/server-crash.log</string>
</dict></plist>
PLIST
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load "$PLIST"
  cat > "$WD_PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$WD_LABEL</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key>
  <array>
    <!-- --no-sync --frozen: a tick must never (re)install packages into the venv EMS runs from,
         nor re-lock uv.lock. -->
    <string>$UV</string><string>run</string><string>--no-sync</string><string>--frozen</string>
    <string>python</string>
    <string>-m</string><string>ems.watchdog</string><string>--once</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$HOME/.local/bin:$HOME/.cargo/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$REPO/ems/data/watchdog.log</string>
  <key>StandardErrorPath</key><string>$REPO/ems/data/watchdog.log</string>
</dict></plist>
PLIST
  launchctl unload "$WD_PLIST" 2>/dev/null || true
  launchctl load "$WD_PLIST"
else
  command -v systemctl >/dev/null 2>&1 || die "systemctl is required for Linux auto-start; use --foreground instead"
  say "Installing the auto-start service (systemd user service)…"
  SYSTEMD_USER_DIR="$HOME/.config/systemd/user"
  SERVICE_NAME="smart-energy-manager.service"
  SERVICE_FILE="$SYSTEMD_USER_DIR/$SERVICE_NAME"
  mkdir -p "$SYSTEMD_USER_DIR" "$REPO/ems/data"
  cat > "$SERVICE_FILE" <<SERVICE
[Unit]
Description=Smart Energy Manager
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$REPO
Environment=PATH=$(dirname "$UV"):$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin
Environment=EMS_LOG_FILE=$REPO/ems/data/server.log
Environment=EMS_SUPERVISED=1
ExecStart=$UV run python -m ems.main
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
SERVICE
  cat > "$SYSTEMD_USER_DIR/smart-energy-manager-watchdog.service" <<SERVICE
[Unit]
Description=Smart Energy Manager external watchdog (one check)

[Service]
Type=oneshot
WorkingDirectory=$REPO
Environment=PATH=$(dirname "$UV"):$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$UV run --no-sync --frozen python -m ems.watchdog --once
SERVICE
  cat > "$SYSTEMD_USER_DIR/smart-energy-manager-watchdog.timer" <<TIMER
[Unit]
Description=Run the Smart Energy Manager watchdog every minute

[Timer]
# OnActiveSec: also fire right after enable --now (OnBootSec is long past on a running system,
# and OnUnitActiveSec needs a first run to count from).
OnActiveSec=1min
OnBootSec=2min
OnUnitActiveSec=1min

[Install]
WantedBy=timers.target
TIMER
  systemctl --user daemon-reload
  systemctl --user enable "$SERVICE_NAME"
  # Always bounce like macOS unload/load: enable --now alone leaves an already-active
  # unit on the old process (Python + SPA mount from boot). restart starts if stopped.
  say "Restarting $SERVICE_NAME…"
  systemctl --user restart "$SERVICE_NAME"
  systemctl --user enable --now smart-energy-manager-watchdog.timer
  ems_systemd_linger_hint
fi

# 5. Wait for health + report --------------------------------------------------------------------
say "Waiting for the app to come up…"
_deadline=$((SECONDS + START_WAIT))
while [ "$SECONDS" -lt "$_deadline" ]; do
  NEW_BOOT="$(boot_id)"
  if [ -n "$NEW_BOOT" ] && [ "$NEW_BOOT" != "$OLD_BOOT" ]; then
    if [ "$OS" = "Darwin" ]; then
      LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || echo "")"
      LOCAL_LABEL="On this Mac"
    else
      LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
      LOCAL_LABEL="On this Linux machine"
    fi
    printf '\n\033[1;32m✅ Smart Energy Manager is running.\033[0m\n'
    printf '   %s:  http://localhost:%s\n' "$LOCAL_LABEL" "$PORT"
    if "$UV" run python -c "
from pathlib import Path
import os
from ems.config import load_config
from ems.web_bind import boot_onboarding_posture, resolve_bind_host
cfg = load_config('config.yaml')
db = Path(cfg.db_path)
if not db.is_absolute():
    db = Path('$REPO') / db
env_tok = os.environ.get('EMS_WEB_TOKEN')
yaml_tok = (cfg.web_auth_token or '').strip() or None
u, t = boot_onboarding_posture(str(db), env_tok, yaml_tok)
host = resolve_bind_host(configured=cfg.web_bind, users_exist=u, shared_token_configured=t)
raise SystemExit(0 if host != '127.0.0.1' else 1)
" 2>/dev/null; then
      [ -n "$LAN_IP" ] && printf '   On your LAN:  http://%s:%s\n' "$LAN_IP" "$PORT"
    else
      printf '   LAN access: create the first admin here, then restart the service (or set EMS_WEB_TOKEN before start).\n'
    fi
    printf '   Next: open it and set up your devices, prices and location in the UI.\n'
    printf '   Logs: %s/ems/data/server.log    Stop/remove: ./scripts/uninstall.sh\n\n' "$REPO"
    exit 0
  fi
  sleep 1
done
die "App did not become healthy in time — check $REPO/ems/data/server.log"
