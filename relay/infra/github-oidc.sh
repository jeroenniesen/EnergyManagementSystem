#!/usr/bin/env bash
# One-time (idempotent) setup so GitHub Actions can roll the relay out without stored Azure
# credentials (.github/workflows/relay-deploy.yml, docs/release-automation.md).
#
#   relay/infra/github-oidc.sh          # show what it would do
#   relay/infra/github-oidc.sh apply    # do it
#
# Creates, with the operator's own `az login` (Owner or User Access Administrator on the RG):
#   - an Entra app registration + service principal `ems-relay-github-deploy`;
#   - a federated credential that trusts ONLY GitHub jobs running in the environment
#     `relay-production` of this repository (subject repo:<repo>:environment:relay-production);
#   - a custom role `EMS relay rollout` that may only read VMs and run commands on them;
#   - that role on the relay resource group (not the subscription), so the app can do nothing
#     else: no infra changes, no storage, no Key Vault.
# Then prints the three values for the environment's variables. No secret is created.
#
# Note: run-command runs as root on the VM. Treat the relay-production environment as production:
# deployment branch `main` only (docs/release-automation.md).
set -euo pipefail

mode="${1:-plan}"
repo="${EMS_GITHUB_REPO:-jeroenniesen/EnergyManagementSystem}"
env_name=relay-production
rg="${EMS_RELAY_RG:-JN-WEU-EMSRELAY-01}"
app_name=ems-relay-github-deploy
role_name="EMS relay rollout"
subject="repo:${repo}:environment:${env_name}"

sub_id="$(az account show --query id -o tsv)"
tenant_id="$(az account show --query tenantId -o tsv)"
rg_id="$(az group show -n "$rg" --query id -o tsv)"

echo "subscription $sub_id, tenant $tenant_id"
echo "app registration:     $app_name"
echo "federated subject:    $subject"
echo "custom role:          $role_name (VM read + runCommand) on $rg_id"
if [ "$mode" != apply ]; then
  echo
  echo "Nothing changed. Run '$0 apply' to create the above."
  exit 0
fi

app_id="$(az ad app list --display-name "$app_name" --query '[0].appId' -o tsv)"
if [ -z "$app_id" ]; then
  app_id="$(az ad app create --display-name "$app_name" --sign-in-audience AzureADMyOrg --query appId -o tsv)"
  echo "created app $app_id"
fi
sp_id="$(az ad sp show --id "$app_id" --query id -o tsv 2>/dev/null || true)"
if [ -z "$sp_id" ]; then
  sp_id="$(az ad sp create --id "$app_id" --query id -o tsv)"
  echo "created service principal $sp_id"
fi

if ! az ad app federated-credential list --id "$app_id" --query "[?subject=='$subject'] | [0].name" -o tsv | grep -q .; then
  az ad app federated-credential create --id "$app_id" --parameters "$(cat <<JSON
{"name": "github-${env_name}", "issuer": "https://token.actions.githubusercontent.com",
 "subject": "${subject}", "audiences": ["api://AzureADTokenExchange"],
 "description": "GitHub Actions, environment ${env_name} only"}
JSON
)" -o none
  echo "added federated credential for $subject"
fi

if ! az role definition list --name "$role_name" --scope "$rg_id" --query '[0].id' -o tsv | grep -q .; then
  az role definition create --role-definition "$(cat <<JSON
{"Name": "${role_name}", "IsCustom": true,
 "Description": "Run the relay updater on the EMS relay VM (GitHub relay-deploy.yml). Nothing else.",
 "Actions": ["Microsoft.Compute/virtualMachines/read",
             "Microsoft.Compute/virtualMachines/runCommand/action",
             "Microsoft.Compute/locations/operations/read"],
 "AssignableScopes": ["${rg_id}"]}
JSON
)" -o none
  echo "created role '$role_name'"
  sleep 30   # a new role definition takes a moment to replicate
fi

if ! az role assignment list --assignee "$sp_id" --scope "$rg_id" --role "$role_name" --query '[0].id' -o tsv | grep -q .; then
  az role assignment create --assignee-object-id "$sp_id" --assignee-principal-type ServicePrincipal \
    --role "$role_name" --scope "$rg_id" -o none
  echo "assigned '$role_name' on $rg"
fi

cat <<OUT

Done. Add these as VARIABLES (not secrets; none of them is secret) of the GitHub environment
'${env_name}' (Settings → Environments → ${env_name}), or with gh:

  gh variable set AZURE_CLIENT_ID       --env ${env_name} --body ${app_id}
  gh variable set AZURE_TENANT_ID       --env ${env_name} --body ${tenant_id}
  gh variable set AZURE_SUBSCRIPTION_ID --env ${env_name} --body ${sub_id}
OUT
