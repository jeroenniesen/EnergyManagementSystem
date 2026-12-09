#!/usr/bin/env bash
# Update the EMS relay to the signed :stable image, with rollback (#500).
#
# 1. resolve :stable to a digest at the registry (anonymous; the package is public);
# 2. nothing to do when that digest runs already, or when it failed before (known bad);
# 3. cosign verifies *that digest* was signed by relay-image.yml on main (keyless, GitHub OIDC);
# 4. pull by digest, tag it locally as :stable, restart the service;
# 5. require three healthy checks in a row; otherwise tag the previous image back, restart,
#    remember the digest as bad and exit non-zero (`systemctl --failed`).
set -euo pipefail

REPO=jeroenniesen/ems-relay
IMAGE=ghcr.io/$REPO
IDENTITY="https://github.com/jeroenniesen/EnergyManagementSystem/.github/workflows/relay-image.yml@refs/heads/main"
ISSUER=https://token.actions.githubusercontent.com
STATE_DIR=/var/lib/ems-relay
UNIT=ems-relay.service
HEALTH_WAIT_S=${HEALTH_WAIT_S:-300}

mkdir -p "$STATE_DIR"
export HOME=$STATE_DIR   # cosign's TUF cache
exec 9>/run/ems-relay-update.lock
flock -w 900 9 || { echo "another update holds the lock" >&2; exit 75; }

token=$(curl -fsS --retry 3 "https://ghcr.io/token?scope=repository:$REPO:pull" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
digest=$(curl -fsS --retry 3 -o /dev/null -D - -I \
  -H "Authorization: Bearer $token" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://ghcr.io/v2/$REPO/manifests/stable" \
  | tr -d '\r' | awk -F': ' 'tolower($1)=="docker-content-digest"{print $2}')
case "$digest" in sha256:*) ;; *) echo "could not resolve $IMAGE:stable" >&2; exit 1 ;; esac

current=$(cat "$STATE_DIR/digest" 2>/dev/null || true)
if [ "$digest" = "$current" ] && podman image exists "$IMAGE:stable"; then
  echo "up to date ($digest)"
  exit 0
fi
if [ "$digest" = "$(cat "$STATE_DIR/bad-digest" 2>/dev/null || true)" ]; then
  echo "$digest failed its health check before; not retrying until :stable moves" >&2
  exit 1
fi

if ! cosign verify "$IMAGE@$digest" --certificate-identity "$IDENTITY" \
     --certificate-oidc-issuer "$ISSUER" >/dev/null; then
  echo "signature verification of $IMAGE@$digest failed; not updating" >&2
  exit 1
fi

echo "updating to $digest (was ${current:-none})"
new_id=$(podman pull -q "$IMAGE@$digest")
old_id=$(podman image inspect --format '{{.Id}}' "$IMAGE:stable" 2>/dev/null || true)
podman tag "$new_id" "$IMAGE:stable"
systemctl restart "$UNIT"

healthy() {
  local deadline=$((SECONDS + HEALTH_WAIT_S)) ok=0
  sleep 10
  while [ $SECONDS -lt $deadline ]; do
    if systemctl is-active -q "$UNIT" && podman healthcheck run ems-relay >/dev/null 2>&1; then
      ok=$((ok + 1))
      [ $ok -ge 3 ] && return 0
    else
      ok=0
    fi
    sleep 15
  done
  return 1
}

if healthy; then
  echo "$digest" > "$STATE_DIR/digest"
  echo "$(date -u +%FT%TZ) $digest" >> "$STATE_DIR/history"
  # Keep the previous image for a manual rollback; prune anything older.
  podman image prune -f --filter "until=720h" >/dev/null || true
  echo "updated to $digest"
  exit 0
fi

echo "new image $digest is not healthy after ${HEALTH_WAIT_S}s" >&2
echo "$digest" > "$STATE_DIR/bad-digest"
if [ -n "$old_id" ] && [ "$old_id" != "$new_id" ]; then
  podman tag "$old_id" "$IMAGE:stable"
  systemctl restart "$UNIT"
  echo "rolled back to the previous image (${current:-unknown})" >&2
fi
exit 1
