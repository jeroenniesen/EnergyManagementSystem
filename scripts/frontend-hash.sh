#!/usr/bin/env bash
# Print one fingerprint of the dashboard sources (ems/web/frontend, without node_modules).
#
# The release package (release.yml → ems-vX.Y.Z.zip / .tar.gz) ships a prebuilt dashboard in
# ems/web/static/dist/ with this fingerprint in ems/web/static/dist/.prebuilt. install.sh skips
# the Node download and the npm build only when the fingerprint of the sources next to it still
# matches, so a later upgrade that changes the frontend (or a git checkout with edits) always
# rebuilds instead of serving a stale dashboard.
#
# Works on macOS (shasum) and Linux (sha256sum); run from anywhere.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if command -v sha256sum >/dev/null 2>&1; then sum() { sha256sum; }; else sum() { shasum -a 256; }; fi
find ems/web/frontend \( -name node_modules -o -name test-results -o -name playwright-report \) -prune \
  -o -type f -print \
  | LC_ALL=C sort \
  | while IFS= read -r f; do printf '%s  %s\n' "$(sum < "$f" | cut -d' ' -f1)" "$f"; done \
  | sum | cut -d' ' -f1
