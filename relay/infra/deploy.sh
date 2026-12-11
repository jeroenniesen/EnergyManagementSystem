#!/usr/bin/env bash
# Preview or deploy the EMS relay infrastructure as a deployment stack (#500).
#
#   relay/infra/deploy.sh what-if   # show what would change, deploys nothing
#   relay/infra/deploy.sh deploy    # create/update the stack
#   relay/infra/deploy.sh install   # install/update the relay on the VM (relay/deploy, run-command)
#   relay/infra/deploy.sh github-vars  # print the repository variables release.yml signs in with
#
# Personal values come from the environment, never from the repo:
#   EMS_RELAY_ALERT_EMAIL   e-mail for budget and availability alerts (required)
#   EMS_RELAY_SSH_PUBKEY    path to the admin SSH public key (default ~/.ssh/ems-relay.pub)
#   EMS_RELAY_RG            resource group (default JN-WEU-EMSRELAY-01)
#   EMS_RELAY_ACME_EMAIL    Let's Encrypt contact for `install` (default EMS_RELAY_ALERT_EMAIL)
#   EMS_RELAY_ACME_CA       ACME directory for `install` (default: Let's Encrypt production)
#   EMS_RELAY_DOMAIN        public domain (default smart-energy-manager.com)
#   EMS_RELAY_APNS_TEAM_ID  Apple team id, for push (#502); without it and the key id push is off
#   EMS_RELAY_APNS_KEY_ID   id of the APNs key imported into Key Vault as `apns-signing`
set -euo pipefail

cmd="${1:-what-if}"
here="$(cd "$(dirname "$0")" && pwd)"
rg="${EMS_RELAY_RG:-JN-WEU-EMSRELAY-01}"
pubkey_file="${EMS_RELAY_SSH_PUBKEY:-$HOME/.ssh/ems-relay.pub}"
: "${EMS_RELAY_ALERT_EMAIL:?set EMS_RELAY_ALERT_EMAIL}"

if [ "$cmd" = github-vars ]; then
  # The stack's outputs: set them as repository *variables* (not secrets; none of them is secret)
  # under GitHub → Settings → Secrets and variables → Actions → Variables.
  read -r client tenant sub < <(az stack group show --name ems-relay -g "$rg" -o tsv \
    --query '[outputs.githubDeployClientId.value, outputs.tenantId.value, outputs.subscriptionId.value]' \
    | tr '\n' ' ')
  echo "AZURE_CLIENT_ID=$client"
  echo "AZURE_TENANT_ID=$tenant"
  echo "AZURE_SUBSCRIPTION_ID=$sub"
  echo "With the gh CLI: gh variable set NAME --body VALUE  (for each line above)"
  exit 0
fi

if [ "$cmd" = install ]; then
  # Ship relay/deploy to the VM and run install.sh there. No SSH: az vm run-command.
  domain="${EMS_RELAY_DOMAIN:-smart-energy-manager.com}"
  account=jnweuemsrelay01st
  payload="$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here/../deploy" -czf - . | base64 | tr -d '\n')"
  q() { printf '%q' "$1"; }
  script="set -e; rm -rf /opt/ems-relay/src; mkdir -p /opt/ems-relay/src
echo $payload | base64 -d | tar --no-same-owner --no-same-permissions -xzf - -C /opt/ems-relay/src
RELAY_HOSTNAME=$(q "relay.$domain") RELAY_MINI_ZONE=$(q "home.$domain") \\
RELAY_STORE=$(q "azure-tables:https://$account.table.core.windows.net") \\
RELAY_EXPORT_URL=$(q "https://$account.blob.core.windows.net/exports") \\
RELAY_ACME_EMAIL=$(q "${EMS_RELAY_ACME_EMAIL:-$EMS_RELAY_ALERT_EMAIL}") \\
RELAY_ACME_CA=$(q "${EMS_RELAY_ACME_CA:-}") \\
RELAY_APNS_TEAM_ID=$(q "${EMS_RELAY_APNS_TEAM_ID:-}") \\
RELAY_APNS_KEY_ID=$(q "${EMS_RELAY_APNS_KEY_ID:-}") \\
RELAY_KEYVAULT_URL=$(q "https://jn-weu-emsrelay-01-kv.vault.azure.net/") \\
bash /opt/ems-relay/src/install.sh 2>&1 && echo install-exit=0 || echo install-exit=\$?"
  # run-command succeeds whatever the script does: read the script's own exit status.
  out="$(az vm run-command invoke -g "$rg" -n jn-weu-emsrelay-01-vm --command-id RunShellScript \
    --scripts "$script" --query 'value[0].message' -o tsv)"
  echo "$out"
  grep -q '^install-exit=0$' <<<"$out"
  exit $?
fi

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
    echo "usage: $0 what-if|deploy|install" >&2
    exit 2
    ;;
esac
