#!/usr/bin/env bash
#
# One-line bootstrap. Run this single command on your Mac:
#
#   curl -fsSL https://raw.githubusercontent.com/jeroenniesen/EnergyManagementSystem/main/scripts/bootstrap.sh | bash
#
# It downloads the app to ~/EnergyManagementSystem (override with EMS_DIR=...) and runs the
# installer, which builds everything, starts the app, and prints the URL. Everything else — your
# devices, prices, location, tokens — is configured afterwards in the web UI.
#
# Extra installer flags pass straight through, e.g. run in the foreground:
#   curl -fsSL .../bootstrap.sh | bash -s -- --foreground
set -euo pipefail

REPO_URL="https://github.com/jeroenniesen/EnergyManagementSystem"
TARGET="${EMS_DIR:-$HOME/EnergyManagementSystem}"
BRANCH="main"

say() { printf '\033[1;36m▸ %s\033[0m\n' "$*"; }

if [ -d "$TARGET" ] && { [ -d "$TARGET/.git" ] || [ -f "$TARGET/scripts/install.sh" ]; }; then
  # Existing install → config-preserving upgrade (never a raw pull/tarball that clobbers
  # operator config.yaml). Use on-disk upgrade only when the preserve helper is present;
  # otherwise curl main so pre-preserve installs still get a safe upgrade path.
  say "Existing install at ${TARGET} — upgrading (preserves config.yaml + ems/data)…"
  export EMS_DIR="$TARGET"
  if [ -f "$TARGET/scripts/upgrade_preserve.py" ] && [ -f "$TARGET/scripts/upgrade.sh" ]; then
    exec bash "$TARGET/scripts/upgrade.sh" "$@"
  fi
  curl -fsSL "$REPO_URL/raw/$BRANCH/scripts/upgrade.sh" | bash -s -- "$@"
  exit $?
fi

if command -v git >/dev/null 2>&1; then
  say "Cloning into ${TARGET}…"
  git clone "$REPO_URL.git" "$TARGET"
else
  # No git (rare on macOS) — fetch a snapshot tarball for a fresh install.
  say "git not found — downloading a snapshot into ${TARGET}…"
  mkdir -p "$TARGET"
  curl -fsSL "$REPO_URL/archive/refs/heads/$BRANCH.tar.gz" \
    | tar -xz -C "$TARGET" --strip-components=1
fi

cd "$TARGET"
say "Running the installer…"
exec ./scripts/install.sh "$@"
