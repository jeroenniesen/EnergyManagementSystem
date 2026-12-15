#!/usr/bin/env bash
# Build the downloadable release package for macOS and Linux (release.yml).
#
#   scripts/package-release.sh v0.2.0 out/
#
# Writes out/ems-v0.2.0.zip, out/ems-v0.2.0.tar.gz and out/SHA256SUMS. The package is the committed
# tree at HEAD (without ios/, relay/ and .github/, which users do not run) plus the dashboard that
# must already be built in ems/web/static/dist/, stamped with scripts/frontend-hash.sh so
# install.sh can skip Node and the build. Unpack it and run ./scripts/install.sh.
set -euo pipefail
tag="${1:?usage: $0 TAG OUTDIR}"
out="${2:?usage: $0 TAG OUTDIR}"
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root="$PWD"
[ -f ems/web/static/dist/index.html ] || { echo "build the dashboard first (ems/web/frontend: npm run build)" >&2; exit 1; }
if ! git diff --quiet HEAD -- ems/web/frontend; then
  echo "ems/web/frontend has uncommitted changes; the prebuilt dashboard would not match the package" >&2
  exit 1
fi

name="ems-${tag}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

git archive --format=tar --prefix="${name}/" HEAD -- . \
  ':(exclude)ios' ':(exclude)relay' ':(exclude).github' | tar -xf - -C "$work"
mkdir -p "$work/$name/ems/web/static/dist"
cp -R ems/web/static/dist/. "$work/$name/ems/web/static/dist/"
# Fingerprint the frontend sources as they are in the package (same tree as HEAD).
bash "$work/$name/scripts/frontend-hash.sh" > "$work/$name/ems/web/static/dist/.prebuilt"
printf '%s\n' "$tag" > "$work/$name/RELEASE"

rm -f "$out/$name.zip" "$out/$name.tar.gz"
( cd "$work" && COPYFILE_DISABLE=1 tar -czf "$out/$name.tar.gz" "$name" )
( cd "$work" && zip -qry "$out/$name.zip" "$name" )
( cd "$out" && if command -v sha256sum >/dev/null; then sha256sum "$name.zip" "$name.tar.gz"; else shasum -a 256 "$name.zip" "$name.tar.gz"; fi > SHA256SUMS )
cd "$root"
ls -l "$out"
