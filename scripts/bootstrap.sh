#!/usr/bin/env bash
#
# One-line bootstrap. Run this single command on your Mac:
#
#   curl -fsSL https://raw.githubusercontent.com/jeroenniesen/EnergyManagementSystem/main/scripts/bootstrap.sh | bash
#
# It downloads the latest release of the app to ~/EnergyManagementSystem (override with
# EMS_DIR=...) and runs the installer, which builds everything, starts the app, and prints the
# URL. Everything else — your devices, prices, location, tokens — is configured afterwards in the
# web UI.
#
# Releases are tagged vMAJOR.MINOR.PATCH (docs/releasing.md). To install something else, set
# EMS_REF to a release tag or a branch:
#   curl -fsSL .../bootstrap.sh | EMS_REF=v0.1.0 bash     # a specific release
#   curl -fsSL .../bootstrap.sh | EMS_REF=main bash       # the development branch
#
# Extra installer flags pass straight through, e.g. run in the foreground:
#   curl -fsSL .../bootstrap.sh | bash -s -- --foreground
set -euo pipefail

REPO_URL="${EMS_REPO_URL:-https://github.com/jeroenniesen/EnergyManagementSystem}"
TARGET="${EMS_DIR:-$HOME/EnergyManagementSystem}"
REF="${EMS_REF:-}"

say()  { printf '\033[1;36m▸ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*" >&2; }

is_version_tag() { [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; }

# Newest published release, from the /releases/latest redirect (no API token, no JSON parser).
latest_release_tag() {
  local url tag
  url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$REPO_URL/releases/latest" 2>/dev/null || true)"
  tag="${url##*/tag/}"
  if [ "$tag" != "$url" ] && is_version_tag "$tag"; then
    printf '%s\n' "$tag"
  fi
}

if [ -d "$TARGET" ] && { [ -d "$TARGET/.git" ] || [ -f "$TARGET/scripts/install.sh" ]; }; then
  # Existing install → config-preserving upgrade (never a raw pull/tarball that clobbers
  # operator config.yaml). upgrade.sh reads EMS_REF itself. Use on-disk upgrade only when the
  # preserve helper is present; otherwise curl the newest upgrade.sh so pre-preserve installs
  # still get a safe upgrade path.
  say "Existing install at ${TARGET} — upgrading (preserves config.yaml + ems/data)…"
  export EMS_DIR="$TARGET"
  export EMS_REF="$REF"
  if [ -f "$TARGET/scripts/upgrade_preserve.py" ] && [ -f "$TARGET/scripts/upgrade.sh" ]; then
    exec bash "$TARGET/scripts/upgrade.sh" "$@"
  fi
  curl -fsSL "$REPO_URL/raw/main/scripts/upgrade.sh" | bash -s -- "$@"
  exit $?
fi

if [ -z "$REF" ]; then
  REF="$(latest_release_tag)"
  if [ -z "$REF" ]; then
    warn "No release has been published yet — installing the main branch instead"
    REF="main"
  fi
fi

if command -v git >/dev/null 2>&1; then
  say "Cloning ${REF} into ${TARGET}…"
  git clone "$REPO_URL.git" "$TARGET"
  if is_version_tag "$REF"; then
    # Detached on the release tag; scripts/upgrade.sh moves it to newer releases later.
    git -C "$TARGET" checkout --quiet --detach "$REF"
  elif [ "$REF" != "main" ]; then
    git -C "$TARGET" checkout --quiet "$REF"
  fi
else
  # No git (rare on macOS): a release comes as its own package, checked against SHA256SUMS.
  say "git not found — downloading ${REF} into ${TARGET}…"
  work="$(mktemp -d "${TMPDIR:-/tmp}/ems-bootstrap.XXXXXX")"
  if is_version_tag "$REF"; then
    file="ems-$REF.tar.gz"
    curl -fsSL "$REPO_URL/releases/download/$REF/$file" -o "$work/$file"
    curl -fsSL "$REPO_URL/releases/download/$REF/SHA256SUMS" -o "$work/SHA256SUMS"
    want="$(awk -v f="$file" '$2 == f || $2 == "*" f { print $1 }' "$work/SHA256SUMS")"
    if command -v sha256sum >/dev/null 2>&1; then
      got="$(sha256sum "$work/$file" | cut -d' ' -f1)"
    else
      got="$(shasum -a 256 "$work/$file" | cut -d' ' -f1)"
    fi
    if [ -z "$want" ] || [ "$want" != "$got" ]; then
      warn "The download does not match its checksum. Nothing was installed. Try again later."
      exit 1
    fi
  else
    file="source.tar.gz"
    curl -fsSL "$REPO_URL/archive/refs/heads/$REF.tar.gz" -o "$work/$file"
  fi
  mkdir -p "$TARGET"
  tar -xzf "$work/$file" -C "$TARGET" --strip-components=1
  rm -rf "$work"
fi

cd "$TARGET"
# New installs get releases that have been out for a week (upgrade.sh --channel direct changes it).
mkdir -p ems/data
[ -f ems/data/update-channel ] || echo quiet > ems/data/update-channel
say "Running the installer…"
exec ./scripts/install.sh "$@"
