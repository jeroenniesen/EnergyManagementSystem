# EMS relay — deploy and operate (#500)

Runbook for the relay host. The infrastructure is in `relay/infra/` (Bicep, see its README),
the image in `relay/` (see `docs/relay.md`), the host configuration in `relay/deploy/`.

## What runs on the VM

| Piece | Where | What |
|---|---|---|
| `ems-relay.service` | quadlet `/etc/containers/systemd/ems-relay.container` | the relay container: 443 → 8443 (the only port); read-only, no capabilities, 600 MB memory cap; health check every 30 s, killed and restarted after 3 failures |
| AppArmor profile `ems-relay` | `/etc/apparmor.d/ems-relay`, loaded by the installer | Podman's default profile plus signals between the container's own processes. Ubuntu 24.04 runs crun under its own profile, so container processes are labelled `<profile>//&crun` and the default profile blocks every signal inside the container: stopping nginx and Caddy failed and stops waited out the timeout. The installer refuses to run without AppArmor |
| `ems-relay-update.timer` | daily 03:00 UTC (+≤20 min) | `ems-relay-update.sh`: resolve `:stable` to a digest, verify the signature of that digest, pull it, restart, require three healthy checks in a row within 5 min, else roll back and remember the digest as bad (not retried until `:stable` moves) |
| `ems-relay-export.timer` | daily 02:30 UTC | `ems-relay export` → `exports/relay-YYYY-MM-DD.json` (30 days) |
| `/opt/ems-relay/relay.env` | 0640 root | names, store, ACME contact; **no secrets** |
| `ems-relay-data` volume | Podman | Caddy's certificates and ACME account |
| `cosign` | `/usr/local/bin`, pinned and checksummed | signature check |

`:stable` only moves with a release: `.github/workflows/relay-deploy.yml` (called by
`release.yml`) promotes the image of the tagged tree and starts `ems-relay-update` on the VM
straight away (via run-command, as the GitHub identity `ems-relay-github-deploy`), and the weekly
rebuild of the latest release promotes that rebuild. A merge to main builds and verifies
`:sha-<commit>` but changes nothing in production. See `docs/release-automation.md`.

OS patches: unattended-upgrades nightly, reboot at 04:00 if needed (cloud-init). The relay image
update runs before that window. `podman-auto-update.timer` from cloud-init is disabled by the
installer: Podman 4.9 cannot roll back on health.

**Signature identity:** keyless, issued to
`https://github.com/jeroenniesen/EnergyManagementSystem/.github/workflows/relay-image.yml@refs/heads/main`
by `https://token.actions.githubusercontent.com`. A forged or unsigned `:stable` is not pulled; the
running image keeps running and the update unit fails. An older signed digest would be accepted
if `:stable` were pointed back at it (deliberate rollbacks work the same way).

State in `/var/lib/ems-relay/`: `digest` (running), `history` (one line per update),
`bad-digest` (last rolled-back digest).

## Install or change the configuration

From a machine with `az` logged in (no SSH; `az vm run-command`):

```sh
export EMS_RELAY_ALERT_EMAIL=you@example.com     # also the Let's Encrypt contact by default
relay/infra/deploy.sh install
```

The installer is idempotent: it writes the files, enables the timers and runs the updater. A
changed `relay.env` or quadlet restarts the container. It removes the Podman secret
`ems-relay-frp-token` left from the frp era. Port 7000 is closed in `main.bicep`; apply that with
`relay/infra/deploy.sh deploy`.

### First certificate: staging first

Let's Encrypt rate-limits failed validations. Install once against staging, check, then switch:

```sh
EMS_RELAY_ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory relay/infra/deploy.sh install
# wait ~1 min, then: the certificate comes from "(STAGING)"
echo | openssl s_client -connect relay.smart-energy-manager.com:443 \
  -servername relay.smart-energy-manager.com 2>/dev/null | openssl x509 -noout -issuer
relay/infra/deploy.sh install          # production
```

The supervisor only uses certificates from the configured issuer, so the staging certificate is
ignored after the switch.

## Everyday operations

Run on the VM with `az vm run-command invoke -g JN-WEU-EMSRELAY-01 -n jn-weu-emsrelay-01-vm
--command-id RunShellScript --scripts '…'`:

| Task | Command |
|---|---|
| Status | `systemctl status ems-relay; podman healthcheck run ems-relay && echo healthy` |
| Logs (incl. nginx IP + SNI) | `journalctl -u ems-relay --since -1h` |
| Invite a household | they sign up at `https://relay.<domain>/signup`; approve them in `/admin`. By hand: `podman exec ems-relay ems-relay invite create --note "family X"` |
| First admin | add `RELAY_ADMIN_SETUP_TOKEN=<≥32 random chars>` to `/opt/ems-relay/relay.env`, restart, open `/admin/setup`; remove the token afterwards. Or `podman exec -it ems-relay ems-relay admin create <e-mail>` |
| Revoke a Mini | `podman exec ems-relay ems-relay mini revoke <id>` (its tunnel and streams close ≤ 30 s) |
| Who is connected | `journalctl -u ems-relay --since -1h \| grep -E 'tunnel (connected\|disconnected)'` |
| Update now | GitHub → Actions → **Relay deploy** (also part of every release, `docs/release-automation.md`), or `systemctl start ems-relay-update; journalctl -u ems-relay-update -n 20` |
| Export now | `systemctl start ems-relay-export` |
| Last update result | `systemctl status ems-relay-update; cat /var/lib/ems-relay/digest` |

## Monitoring

- **Uptime** (`.github/workflows/relay-uptime.yml`, every 30 min, free): `/health` over TLS,
  certificate valid ≥ 14 days, and the tunnel endpoint answering `401` to an unsigned
  connection. Enabled by the repository variable
  `RELAY_UPTIME_HOST` (unset: the job is skipped and shows green). A failed scheduled run
  e-mails whoever last changed the workflow's schedule. Scheduled runs can be delayed under load.
- **Not yet alerted:** a failed update, rollback or export only shows in `systemctl --failed` and
  the journal. The admin portal (#499) will show the last update and export.
- **VM availability** and the **€20 budget** alert by e-mail (Bicep).

## Recovery

| Situation | Action |
|---|---|
| Bad image got through | the updater rolls back by itself. To pin a known-good version (from `history`): `systemctl stop ems-relay-update.timer; id=$(podman pull -q ghcr.io/jeroenniesen/ems-relay@sha256:<good>); podman tag $id ghcr.io/jeroenniesen/ems-relay:stable; systemctl restart ems-relay` — fix main and release a patch version, then `systemctl start ems-relay-update.timer` |
| VM broken | it is stateless: delete the VM and its role assignments, `deploy.sh deploy`, `deploy.sh install`. Certificates are re-issued; Minis reconnect by themselves (they hold their own keys; the relay holds no secret) |
| Table data damaged | restore from `exports/` (JSON; Minis, invites, audit) — a restore command follows with the admin portal |
| Container stops take the full 30 s | `dmesg \| grep DENIED` shows an AppArmor signal denial when the profile is missing or not selected: run `deploy.sh install` again |
| A Mini shows "relay refused the connection (401)" | its signature or clock is wrong; the body's `relay_time` tells which. A revoked Mini gets 403 instead |
| Let's Encrypt down | the current certificate stays valid (renewal starts 30 days before expiry); the uptime check warns at 14 days |

## Prerequisites

- DNS: `relay.<domain>` and `*.home.<domain>` → the VM's public IP (A records).
- GHCR: the `ems-relay` package must be **public** (packages start private), otherwise the VM
  cannot pull it anonymously.
