#!/usr/bin/env bash
# Install or update the EMS relay host configuration (#500). Idempotent; runs as root on the VM,
# normally through `relay/infra/deploy.sh install` (az vm run-command — there is no SSH).
#
# Environment:
#   RELAY_HOSTNAME, RELAY_MINI_ZONE   public names (relay.<domain>, home.<domain>)
#   RELAY_STORE                       azure-tables:https://<account>.table.core.windows.net
#   RELAY_EXPORT_URL                  https://<account>.blob.core.windows.net/exports
#   RELAY_ACME_EMAIL                  Let's Encrypt contact
#   RELAY_ACME_CA                     optional: ACME directory (staging for the first run)
#   RELAY_APNS_TEAM_ID, RELAY_APNS_KEY_ID, RELAY_KEYVAULT_URL
#                                     optional: push (#502); the key itself stays in Key Vault
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
: "${RELAY_HOSTNAME:?}" "${RELAY_MINI_ZONE:?}" "${RELAY_STORE:?}" "${RELAY_EXPORT_URL:?}" "${RELAY_ACME_EMAIL:?}"

COSIGN_VERSION=v3.1.6
declare -A COSIGN_SHA256=(
  [arm64]=bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334
  [amd64]=318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6
)

# 1. cosign (pinned, checksummed) for the signature check in ems-relay-update.sh.
arch=$(dpkg --print-architecture)
have=$(cosign version 2>/dev/null || true)
if [[ "$have" != *"GitVersion:    ${COSIGN_VERSION}"* ]]; then
  tmp=$(mktemp)
  curl -fsSL --retry 3 -o "$tmp" \
    "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-${arch}"
  echo "${COSIGN_SHA256[$arch]}  $tmp" | sha256sum -c --quiet -
  install -m 0755 "$tmp" /usr/local/bin/cosign
  rm -f "$tmp"
fi

# Missing on the first install; `|| true` because pipefail would abort the script silently.
config_hash() {
  { cat /opt/ems-relay/relay.env /etc/containers/systemd/ems-relay.container \
      /etc/apparmor.d/ems-relay 2>/dev/null || true; } | sha256sum
}
before=$(config_hash)

# 2. Configuration. The relay holds no secrets: Minis sign with their own keys.
install -d -m 0750 /opt/ems-relay
umask 027
cat > /opt/ems-relay/relay.env <<ENV
RELAY_HOSTNAME=${RELAY_HOSTNAME}
RELAY_MINI_ZONE=${RELAY_MINI_ZONE}
RELAY_STORE=${RELAY_STORE}
RELAY_EXPORT_URL=${RELAY_EXPORT_URL}
RELAY_TLS_MODE=acme
RELAY_ACME_EMAIL=${RELAY_ACME_EMAIL}
ENV
[ -z "${RELAY_ACME_CA:-}" ] || echo "RELAY_ACME_CA=${RELAY_ACME_CA}" >> /opt/ems-relay/relay.env
if [ -n "${RELAY_APNS_TEAM_ID:-}" ] && [ -n "${RELAY_APNS_KEY_ID:-}" ]; then
  { echo "RELAY_APNS_TEAM_ID=${RELAY_APNS_TEAM_ID}"; echo "RELAY_APNS_KEY_ID=${RELAY_APNS_KEY_ID}"
    echo "RELAY_KEYVAULT_URL=${RELAY_KEYVAULT_URL:?RELAY_KEYVAULT_URL is required for push}"
  } >> /opt/ems-relay/relay.env
fi
umask 022

# 3. AppArmor profile (see ems-relay.apparmor: signals inside the container on Ubuntu 24.04).
#    Files in /etc/apparmor.d are loaded again at boot by apparmor.service.
if [ "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)" != Y ]; then
  echo "AppArmor is not enabled on this host; the relay quadlet needs it (Ubuntu 24.04)" >&2
  exit 1
fi
install -m 0644 "$here/ems-relay.apparmor" /etc/apparmor.d/ems-relay
apparmor_parser -r -W /etc/apparmor.d/ems-relay

# 4. Units. podman auto-update cannot roll back on health with Podman 4.9; our timer does.
install -m 0644 "$here/ems-relay.container" /etc/containers/systemd/ems-relay.container
install -m 0755 "$here/ems-relay-update.sh" /opt/ems-relay/ems-relay-update.sh
for u in ems-relay-update.service ems-relay-update.timer ems-relay-export.service ems-relay-export.timer; do
  install -m 0644 "$here/$u" "/etc/systemd/system/$u"
done
systemctl disable --now podman-auto-update.timer 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now ems-relay-update.timer ems-relay-export.timer

# 5. First start or update (the updater pulls and restarts when the image changed); a changed
#    relay.env or quadlet alone needs a restart too.
out=$(/opt/ems-relay/ems-relay-update.sh) || { echo "$out"; echo "update failed" >&2; exit 1; }
echo "$out"
if [ "$before" != "$(config_hash)" ] && printf '%s' "$out" | grep -q "^up to date"; then
  echo "configuration changed; restarting"
  systemctl restart ems-relay.service
fi
# The frp token of the frp era (before the relay's own tunnel) is no longer used.
if podman secret exists ems-relay-frp-token 2>/dev/null \
    && podman secret rm ems-relay-frp-token >/dev/null 2>&1; then
  echo "removed the old frp token secret"
fi
systemctl --no-pager --lines=0 status ems-relay.service | head -5
