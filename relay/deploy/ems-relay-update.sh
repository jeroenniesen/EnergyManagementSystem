#!/usr/bin/env bash
# Update the EMS relay to the signed :stable image, with rollback (#500).
#
# 1. cosign verifies :stable was signed by relay-image.yml on main (keyless, GitHub OIDC)
#    and resolves it to a digest;
# 2. nothing to do when that digest is already running;
# 3. pull by digest, tag it locally as :stable, restart the service;
# 4. wait for the container to report healthy; otherwise tag the previous image back, restart,
#    and exit non-zero (the unit shows as failed in `systemctl --failed`).
set -euo pipefail

IMAGE=ghcr.io/jeroenniesen/ems-relay
IDENTITY="https://github.com/jeroenniesen/EnergyManagementSystem/.github/workflows/relay-image.yml@refs/heads/main"
ISSUER=https://token.actions.githubusercontent.com
STATE=/var/lib/ems-relay/digest
UNIT=ems-relay.service
HEALTH_WAIT_S=${HEALTH_WAIT_S:-300}

mkdir -p "$(dirname "$STATE")"
exec 9>/run/ems-relay-update.lock
flock -n 9 || { echo "another update is running"; exit 0; }
export HOME=/var/lib/ems-relay   # cosign's TUF cache

digest=$(cosign verify "$IMAGE:stable" \
  --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER" --output json 2>/dev/null \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["critical"]["image"]["docker-manifest-digest"])') \
  || { echo "signature verification of $IMAGE:stable failed; not updating" >&2; exit 1; }

current=$(cat "$STATE" 2>/dev/null || true)
if [ "$digest" = "$current" ] && podman image exists "$IMAGE:stable"; then
  echo "up to date ($digest)"
  exit 0
fi

echo "updating to $digest (was ${current:-none})"
podman pull -q "$IMAGE@$digest" >/dev/null
new_id=$(podman image inspect --format '{{.Id}}' "$IMAGE@$digest")
old_id=$(podman image inspect --format '{{.Id}}' "$IMAGE:stable" 2>/dev/null || true)
podman tag "$new_id" "$IMAGE:stable"
systemctl restart "$UNIT"

healthy() {
  local deadline=$((SECONDS + HEALTH_WAIT_S))
  sleep 10
  while [ $SECONDS -lt $deadline ]; do
    if systemctl is-active -q "$UNIT" && podman healthcheck run ems-relay >/dev/null 2>&1; then
      return 0
    fi
    sleep 10
  done
  return 1
}

if healthy; then
  echo "$digest" > "$STATE"
  podman image prune -f >/dev/null || true
  echo "updated to $digest"
  exit 0
fi

echo "new image is not healthy after ${HEALTH_WAIT_S}s" >&2
if [ -n "$old_id" ] && [ "$old_id" != "$new_id" ]; then
  podman tag "$old_id" "$IMAGE:stable"
  systemctl restart "$UNIT"
  echo "rolled back to the previous image ($current)" >&2
fi
exit 1
