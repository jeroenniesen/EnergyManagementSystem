#!/usr/bin/env bash
# Preview or deploy the EMS relay infrastructure as a deployment stack (#500).
#
#   relay/infra/deploy.sh what-if   # show what would change, deploys nothing
#   relay/infra/deploy.sh deploy    # create/update the stack
#
# Personal values come from the environment, never from the repo:
#   EMS_RELAY_ALERT_EMAIL   e-mail for budget and availability alerts (required)
#   EMS_RELAY_SSH_PUBKEY    path to the admin SSH public key (default ~/.ssh/ems-relay.pub)
#   EMS_RELAY_RG            resource group (default JN-WEU-EMSRELAY-01)
set -euo pipefail

cmd="${1:-what-if}"
here="$(cd "$(dirname "$0")" && pwd)"
rg="${EMS_RELAY_RG:-JN-WEU-EMSRELAY-01}"
pubkey_file="${EMS_RELAY_SSH_PUBKEY:-$HOME/.ssh/ems-relay.pub}"
: "${EMS_RELAY_ALERT_EMAIL:?set EMS_RELAY_ALERT_EMAIL}"

[ -r "$pubkey_file" ] || { echo "SSH public key not found: $pubkey_file" >&2; exit 1; }
operator_id="$(az ad signed-in-user show --query id -o tsv)"

# main.bicepparam reads these with readEnvironmentVariable().
export EMS_RELAY_ALERT_EMAIL
export EMS_RELAY_OPERATOR_ID="$operator_id"
EMS_RELAY_SSH_PUBKEY_DATA="$(cat "$pubkey_file")"
export EMS_RELAY_SSH_PUBKEY_DATA

params=(--parameters "$here/main.bicepparam")

case "$cmd" in
  what-if)
    az deployment group what-if -g "$rg" --template-file "$here/main.bicep" "${params[@]}"
    ;;
  deploy)
    # denyDelete: resources in the stack cannot be deleted outside the stack.
    # Resources removed from main.bicep are deleted on the next deploy (action-on-unmanage).
    # EMS_RELAY_DENY_MODE=none skips the lock: some tenants fail the one-time deny-settings
    # registration (DeploymentStackTenantRegistrationFailed); retry later with denyDelete.
    deny_mode="${EMS_RELAY_DENY_MODE:-denyDelete}"
    deny_args=(--deny-settings-mode "$deny_mode")
    [ "$deny_mode" = none ] || deny_args+=(--deny-settings-excluded-principals "$operator_id")
    az stack group create \
      --name ems-relay \
      -g "$rg" \
      --template-file "$here/main.bicep" \
      "${params[@]}" \
      --action-on-unmanage deleteResources \
      "${deny_args[@]}" \
      --yes
    ;;
  *)
    echo "usage: $0 what-if|deploy" >&2
    exit 2
    ;;
esac
