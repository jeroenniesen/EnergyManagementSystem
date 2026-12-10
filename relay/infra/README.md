# EMS relay — Azure infrastructure (#500)

Bicep for the relay host described in `docs/adr/2026-12-08-ems-relay.md`, deployed as a
**deployment stack** into the existing resource group `JN-WEU-EMSRELAY-01` (West Europe).

| Resource | SKU | ≈ €/month |
|---|---|---|
| VM `jn-weu-emsrelay-01-vm` | Standard_B2pts_v2 (ARM, 2 vCPU, 1 GiB), Ubuntu 24.04 LTS arm64 | 6.40 |
| OS disk | StandardSSD_LRS 32 GB (E4) | 2.50 |
| Public IP | Standard, static IPv4 | 3.50 |
| Storage `jnweuemsrelay01st` | StorageV2 Standard_ZRS: relay tables + `exports` | < 0.50 |
| Key Vault `jn-weu-emsrelay-01-kv` | Standard, RBAC, purge protection; APNs EC P-256 key | < 0.10 |
| VNet, NSG, NIC, action group, budget | — | 0 |
| VM availability alert | metric alert | 0.10 |

**Total ≈ €13/month.** ARM sizes have Trusted Launch disabled. That is accepted: the VM holds no
data or keys, exposes only 443, and a suspected compromise means replacing it, not repairing
it. For Secure Boot + vTPM set `vmSize = 'Standard_B2ats_v2'` and `cpuArch = 'x64'` (~€0.75 more);
Trusted Launch then switches on. The relay image must be built for arm64 (multi-arch in CI).

## Naming

`{owner}-{region}-{workload}-{instance}-{type}`, lowercase, following the resource group
`JN-WEU-EMSRELAY-01`: e.g. `jn-weu-emsrelay-01-vm`, `jn-weu-emsrelay-01-kv`. The storage account
cannot hold hyphens: `jnweuemsrelay01st`. The deployment stack is `ems-relay`.

## Design

- **Inbound:** only TCP 443 (nginx SNI router; the Minis' tunnel also runs over 443). No port 80 (TLS-ALPN-01)
  and **no SSH**: use `az vm run-command invoke`, or add a temporary NSG rule for one IP.
- **No secrets on the VM:** the VM's managed identity has Key Vault Crypto User (sign with the APNs
  key), Storage Table Data Contributor and Storage Blob Data Contributor on `exports` only.
  Shared-key access on storage is off.
- **Network:** Storage and Key Vault firewalls deny everything except the relay subnet (service
  endpoints; no paid private endpoints).
- **The VM is stateless:** relay state lives in Table Storage; a broken VM is a redeploy.
- **Maintenance:** platform patching (`AutomaticByPlatform`) plus unattended-upgrades with a 04:00
  reboot. Podman comes from the Ubuntu archive and is patched the same way.
- **Container runtime: Podman**, no daemon. The relay runs as a systemd quadlet
  (`/etc/containers/systemd/`, delivered by #499); `podman-auto-update.timer` pulls the new image
  nightly and rolls back when the health check fails. snapd is removed to save memory.
- **The stack** deletes resources that are removed from `main.bicep` and blocks deleting them
  outside the stack (`denyDelete`), except by the operator who deploys it.
- **Key Vault:** purge protection on, soft delete 7 days (fixed at creation). The vault holds only
  the APNs key, which can be re-imported from the `.p8`.

## Changing the VM or cloud-init

`customData` cannot change on an existing VM. Because the VM holds no data, the procedure is:
delete the VM and its three role assignments (they would otherwise point at the old identity),
then run `deploy.sh deploy`. The budget start date is fixed in `main.bicepparam`; Cost Management
rejects start dates too far in the past, so update it when redeploying the budget much later.

## Deploy

Infrastructure only. Installing and operating the relay on the VM (`deploy.sh install`):
[`docs/relay-deploy.md`](../../docs/relay-deploy.md).


Personal values come from the environment and are never committed:

```sh
export EMS_RELAY_ALERT_EMAIL=you@example.com   # budget + availability alerts
# EMS_RELAY_SSH_PUBKEY defaults to ~/.ssh/ems-relay.pub (emergency access only)
relay/infra/deploy.sh what-if    # preview, changes nothing
relay/infra/deploy.sh deploy     # create/update the stack
relay/infra/deploy.sh install    # install/update the relay on the VM
```

If the first deploy fails with `DeploymentStackTenantRegistrationFailed` (a one-time, transient
registration for deny settings), deploy once with `EMS_RELAY_DENY_MODE=none` and rerun without it
later to add the `denyDelete` lock. That happened on the first deploy (2026-12-09); the retry
succeeded.

## Importing the APNs key (once, and on rotation)

Bicep cannot import a local key, and the key should not appear in any deployment. After the
deploy, open the vault firewall for your IP for the import only:

```sh
kv=jn-weu-emsrelay-01-kv
myip=$(curl -4 -s https://api.ipify.org)   # Key Vault IP rules are IPv4 only
az keyvault network-rule add --name "$kv" --ip-address "$myip/32"
sleep 120   # IP rules and a fresh role assignment take a few minutes; retry on 403
az keyvault key import --vault-name "$kv" --name apns-signing \
  --pem-file /path/to/AuthKey_XXXXXXXXXX.p8 --ops sign verify --protection software
az keyvault network-rule remove --name "$kv" --ip-address "$myip/32"
```

The next stack deploy also resets the firewall to the Bicep state.

Then switch push on (#502, `docs/relay-push.md`): rerun `install` with the Apple team id and the
key id (the 10 characters in the `.p8` file name). Only these ids reach the VM's `relay.env`; the
key itself never leaves Key Vault, and the relay signs each APNs token there.

```sh
EMS_RELAY_APNS_TEAM_ID=XXXXXXXXXX EMS_RELAY_APNS_KEY_ID=XXXXXXXXXX relay/infra/deploy.sh install
```

Without these the push API answers `503` and the relay sends no offline pushes; everything else
works as before.

## DNS (TransIP, by hand)

Domain `smart-energy-manager.com` (TransIP, DNSSEC on). Records, with the IP from the `publicIp`
output:

| Name | Type | Value |
|---|---|---|
| `relay` | A | relay IP |
| `*.home` | A | relay IP |
| `relay` | CAA | `0 issue "letsencrypt.org; validationmethods=tls-alpn-01"` |
| `home` | CAA | `0 issue "letsencrypt.org; validationmethods=tls-alpn-01"` |
| `relay`, `home` | CAA | `0 iodef "mailto:<owner>"` |
| `@` | MX | `0 .` (null MX: the domain sends no mail) |
| `@` | TXT | `v=spf1 -all` |
| `_dmarc` | TXT | `v=DMARC1; p=reject;` |

Use a short TTL (300 s) while setting up. If the DNS ever moves to a proxying provider, the relay
records must stay unproxied: a proxy breaks the TLS passthrough.
