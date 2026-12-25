# Operator runbook

> Companion to `../SPEC.md` §11–§12. Practical "how do I…" procedures for running the EMS.
>
> **Current production ([#182](https://github.com/jeroenniesen/EnergyManagementSystem/issues/182)):** Mac Mini (Apple Silicon) · `scripts/install.sh` LaunchAgent · **direct-device** I/O · **no required HA/MQTT**. Many rows below still mention Docker Compose / HA `select.*` entities — those describe the **target** Pi (+ HA) layout (`SPEC §11.1`) and MQTT discovery (**planned** — [B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107)), not today's Mac Mini path. Prefer the web UI / `GET /api/*` on the live install.

## Quick reference

| I want to… | Do this |
|---|---|
| **Disable the EMS entirely** | `docker compose stop ems` — on graceful stop the EMS restores the battery's safe vendor mode (original mode, or `AUTO`); it then self-consumes as before, EMS-free. Nothing else is affected. |
| **Force `AUTO` for N hours** | Web UI → *Manual override* → "Force AUTO for 6 h" (sets an **expiring** override). Or HA `select.ems_mode_override` → `AUTO`. Or set `strategy.mode: manual` + an AUTO pin. |
| **Pin a specific mode** | UI manual override with an expiry, or HA `select.ems_mode_override`. The override lapses automatically at expiry. |
| **Inspect the last decision** | UI dashboard top line (current mode + reason + "why not"), or `GET /api/status` and `GET /api/plan`. Logs show each cycle's decision. |
| **See why it's NOT charging/discharging** | UI shows the no-action reason; `GET /api/status` includes it (e.g. "no-trade day: net benefit −€0.02/kWh"). |
| **Check data freshness** | UI per-source freshness indicators, or `GET /api/freshness`. |
| **Download plan / measurements** | UI export buttons, or `GET /api/export/plan` / `GET /api/export/measurements`. |
| **Export the full history (for analysis or a health check)** | System page → **"Download export package (ZIP)"**, or `GET /api/export/package?days=N`. One ZIP: all history CSVs (raw, derived, prices, forecast vs. actual, plan history, daily finance, gas, audit) + `manifest.json` + `validation_summary.txt`. **Redacted** — allowlisted config keys only, no tokens/IPs/location — so it's safe to share. Read the **"Solar forecast skill"** section (bias/MAE/band-coverage) and the **incident rollup** in the summary; missing finance days are backfilled into the window on export. |
| **Check whether the current plan matches measured battery behaviour** | `GET /api/plan-verification` — read-only comparison of planned intent, target SoC, and latest measured SoC/power. |
| **Interpret tariff warnings** | Review `tariff_warnings` in `/api/plan`, `/api/report`, or `/api/savings`; they identify missing or contradictory import/export fee assumptions. |
| **Check control-health incidents** | System page → *Control health* panel, or `GET /api/incidents` (rollup of command failures, cluster mismatches, fallbacks, reverts over the window). |
| **Check control-loop soak counters** | System → Model health ops row, or `GET /api/diagnostics` → `control_loop` (+ `perf.control_cycle` for latency percentiles). Logs: `control.cycle_summary`. |
| **Find a part that keeps failing** | System → *Caught errors*, or `GET /api/diagnostics` → `caught_errors` (count, last error type and time per part since the last restart). |
| **Enter/exit dry-run (watch-only)** | **Settings → Control & safety → "Watch only (no battery writes)"** (and/or "Let the system control the battery"). Save → **Apply & restart**. No daily `config.yaml` edit. The UI shows a large `DRY-RUN`/`LIVE` (Watching only / Controlling) badge **plus the primary cause** (demo/mock, config.yaml, Settings watch-only, unarmed, no live prices/devices, observing grace) so “Watching only” is not mistaken for a broken Settings save. **config.yaml `control.dry_run: true`** (or `dev.mode: mock`/`replay`) still always forces watch-only over the UI (#136). **Caution:** a restart in operational mode runs `shutdown_restore` → AUTO (#127). An active GRID_CHARGE commitment is **persisted** (#177): on the next boot EMS either **resumes** the charge (if still valid + live) or **aborts with an explicit audit reason** (e.g. `commitment_aborted: dry_run`) — never a silent wipe. Prefer flipping dry-run after the cheap window ends. |
| **Arm live trading export** | **Trading** → enable trading (stap 1) → **"Ik heb de vergelijking bekeken"** (stap 2, writes `trading.dry_run_reviewed_at`) → **Arm live export** (stap 3, sets `control.allow_export_discharge`). Watch-only/dry-run floors still block writes; disarm is always allowed and does not clear stap 2. Already-armed installs stay armed after deploy; stap 2 may show ✗ until you disarm and re-arm (#339). |
| **See yaml vs Settings vs apply** | See **Config authority** below (hot / restart / boot-only). Each Settings field is badged **active now** or **needs restart** / **restart_pending**. |
| **Run the capability probe again** | Restart `ems` (probe runs at startup) or hit the probe endpoint; review the logged service/entity surface. |
| **Run locally on a Mac/laptop for testing** | `docker compose -f docker-compose.dev.yml up` with `dev.mode: mock` — no HA/battery/GPU, `dry_run` forced; dashboard at `http://localhost:8080`. For UI work, `npm run dev` (Vite HMR) proxying to the backend. See `SPEC §11.6`. |

## Config authority (yaml defaults vs settings-store)

Effective config = **`config.yaml` defaults + runtime settings-store overlay** (`/data`). The UI edits the store; `config.yaml` is the file-level seed / floor for a few keys. **Saved ≠ live** for restart-tagged keys until Apply & restart (boot still runs the previous values).

Apply column: **hot** = on save (controller/plan picks it up); **restart** = connection / arming, read at next process start (`restart_pending` until then); **boot-only** = only from yaml/env at process start (no Settings twin, or Settings cannot override the floor).

### Control & arming (operator-critical)

| yaml / boot default | store key (Settings) | Apply | Notes |
|---|---|---|---|
| `control.dry_run` (default **true**) | `control.dry_run` | **restart** | Seeded from yaml on first boot. yaml / `dev.mode: mock\|replay` **always wins** over Settings (#136). Missing store ⇒ watch-only. |
| `dev.mode` (`live`\|`mock`\|`replay`) | — | **boot-only** | mock/replay force dry_run; no Settings twin. |
| — (no yaml twin) | `control.operational` | **restart** | Default **false** (unarmed). Needs Watch only OFF + live devices + live Tibber + Indevolt IP. |
| — | `connection.use_live_devices` / `use_live_prices` | **restart** | Live-prices gate (#126): mock prices never arm writes. |
| — | `meters.*_ip`, `battery.indevolt_*`, `prices.tibber_token` | **restart** | Device/service wiring. |
| — | `control.max_switches_per_day`, `min_dwell_seconds`, car-guard knobs, `grid_limit_w`, … | **hot** | Pushed onto the live mode controller on save. |

### Planner & strategy (replan path)

| yaml / related default | store key | Apply | Notes |
|---|---|---|---|
| strategy / arbitrage sample keys in `config.yaml` | `strategy.mode`, `strategy.*` | **hot** | Next plan / season pick uses the store. |
| arbitrage economics sample | `planner.*` (efficiency, wear, margins, slots, …) | **hot** | `/api/plan` recomputes; Settings shows plan-preview impact. |
| `planner.mode` (rule_based) | `planner.mode` | **hot** | ml/advisory greyed until M6; same §8.11 validator. |

Full key list: `docs/config-reference.md` + `GET /api/settings` `schema[].applies`.

## Rotate a token (Tibber / Solcast / HA / web)

1. Create the new token at the provider (Tibber, Solcast Toolkit, HA profile, or generate a new web token).
2. Update the **secret source** — Settings UI (Tibber / Solcast fields) or env (`TIBBER_TOKEN`, `SOLCAST_API_KEY`, `EMS_WEB_TOKEN`, …) — **never** put tokens in committed `config.yaml` literals or logs. There is no yaml `!secret` / secrets-file loader. For Solcast also keep the rooftop resource id in Settings (or `SOLCAST_RESOURCE_ID` on first boot); Solcast fields only appear when the forecast provider is set to Solcast.
3. Restart the EMS so connection settings reload. Confirm via `/health/ready` and the relevant freshness indicator going green.
4. Revoke the old token at the provider.

## Upgrading the install (macOS / Linux)

Use the config-preserving upgrade — not a raw `git pull` (that can overwrite a live `config.yaml`
with the tracked mock starter, or abort on local edits):

```bash
./scripts/upgrade.sh              # from the checkout
# or: make upgrade
# or: curl -fsSL …/scripts/upgrade.sh | bash
./scripts/upgrade.sh --dry-run    # show plan only
```

It writes `ems/data/upgrade-backups/<UTC-timestamp>/config.yaml` (plus any `*.local.yaml` /
`secrets.yaml`), updates code to the latest `vX.Y.Z` release (pin one with `--ref vX.Y.Z`, follow
development with `--branch main`; see `docs/releasing.md`), restores operator arming keys (`dev.mode`, `control.dry_run`),
rebuilds, and restarts the LaunchAgent or `systemd --user` unit. Settings in SQLite (`ems/data/`)
stay put. Optional `--merge-keys` fills *missing* yaml keys from the new upstream starter
(operator values always win; rewrites the file and drops comments).

**When an upgrade fails.** Before it changes anything, the script copies the database, the built
dashboard and your config to that same folder (database copies: the newest two are kept). When the
new version does not build, or does not answer within 180 seconds (`EMS_START_WAIT`), the script puts
the previous version back and starts it. The database copy is only put back when the new version had
already changed the schema; the changed one is kept as `ems.after-failed-upgrade.sqlite`. The script
stops before changing anything when there is no room for the copy; `--no-db-backup` skips it.
`--foreground` has no automatic rollback.

## Back up & restore

**From the app:** Manage → System → Backup downloads a copy, and restores a daily backup or an
uploaded file at the next restart. The restored EMS starts in watch-only without a go-live stamp;
accounts, tokens and paired phones stay as they are now. A prepared restore expires after an hour,
can be cancelled, and is dropped when EMS stopped before the battery was on automatic. The replaced database is kept as
`backups/before-restore-<time>.sqlite` until the next restore. The steps below are for when the app
does not start, or to restore the accounts too.

**Second folder:** Settings → Second backup folder also stores each daily backup on another drive.
EMS never creates that folder: when the drive is not connected you get a notification.

**Automatic (B-52):** the app snapshots its own DB daily — an online `VACUUM INTO` copy at
`<db_dir>/backups/ems-YYYYMMDD.sqlite`, keeping the newest `history.backup_keep` (default 7,
`0` disables). Check it ran: `GET /api/diagnostics` → `storage.backup` (last time/size/ok).
These snapshots live on the **same disk** — still copy the newest one off-machine on your own
schedule, plus:
- `config.yaml` (also snapshotted on every `./scripts/upgrade.sh`)
- a note of **where** each secret lives (env/secret file path) — **not** the secret values
- **`<db_dir>/secrets/settings.key`** (or your `EMS_SECRET_KEY` env value), stored **separately**
  from the DB snapshots (e.g. a password manager). API tokens in the DB and its snapshots are
  encrypted with this key (#231); a snapshot is useless to a thief without it — and without it,
  a restore on a new machine loses the stored tokens (you re-enter them in Settings; nothing else
  is affected).

**Restore:**
1. Stop the app (`docker compose stop ems` or `./scripts/uninstall.sh`). The scripts use LaunchAgent
   on macOS and a systemd user service on Linux.
2. Copy a snapshot from `backups/ems-YYYYMMDD.sqlite` over `ems.sqlite` (remove any leftover
   `ems.sqlite-wal`/`-shm` files); restore `config.yaml`.
3. Ensure secrets are present in their env/secret source, and that `secrets/settings.key` (or
   `EMS_SECRET_KEY`) is the one the snapshot was written with. Wrong/missing key ⇒ EMS logs
   `cannot decrypt stored …`, treats those tokens as unset (fail-safe: self-consumption), and
   you re-enter them in Settings.
   **Exception — the shared web token (`web.auth_token`) fails closed:** it stays "set" to a value
   nobody knows, so the API stays locked instead of opening up. Recover by restoring the key, by
   signing in with an admin account and setting a new token, or (stopped app) with
   `sqlite3 ems.sqlite "DELETE FROM settings WHERE key='web.auth_token'"` and then setting
   `EMS_WEB_TOKEN`.
4. Start the app; verify `/health/ready`, freshness, and that the last plan loads.

## Health & maintenance

- **Liveness/readiness:** `GET /health/live` (process up), `GET /health/ready` (config loaded, HA reachable or explicitly degraded, DB writable). The Docker `healthcheck` polls `/health/ready`.
- **External watchdog (#478):** `scripts/install.sh` also installs a second LaunchAgent, `com.jeroenniesen.ems.watchdog` (Linux: `smart-energy-manager-watchdog.timer`). It runs `python -m ems.watchdog --once` every minute as a fresh, short-lived process and probes `GET /health/live`. If the answer stays missing (process dead or crash-looping) or progress stays older than 10 min (wedged) for **15 minutes**, it sends **one** alert, "EMS draait niet". Recovery sends **one** "EMS draait weer" with the duration. Flapping that never stays down 15 min in one piece — ≥ 4 restarts or ≥ 15 unhealthy minutes within 60 min (e.g. wedging shortly after every start) — sends **one** "EMS hapert steeds" per hour. A gap between probes (Mac asleep) is not counted as downtime. If the watchdog cannot save its own state (full disk), it says so once an hour instead of going silent. It probes loopback unless EMS is bound to one specific address (`web.bind` / `EMS_WEB_BIND`). The alert does **not** promise a safe battery: a hard exit skips the AUTO restore, so it asks you to check the battery. Alerts go to the log (`ems/data/watchdog.log`) and to the ntfy topic from Settings, if one is set. The settings are read read-only (`sqlite mode=ro`). An iOS push channel (APNs) can plug in later behind the same `AlertSink`. State and history live in **their own files** under `ems/data/watchdog/` (`watchdog_state.json`, `outages.jsonl`, `imported.json`), never in the EMS database, so the watchdog can never cost EMS a write lock. Once EMS runs again, it turns each outage of 15 minutes or longer (from the last 30 days) into one in-app notification, "EMS draaide niet". A cursor file (`imported.json`) keeps it from returning after notification retention. The watchdog never talks to the battery. **Control silent:** inside EMS, control has a clock of its own next to the recorder's. No completed control round for 15 minutes (or three cycles, if longer) sends one notification and one when it is back. Settings → Restart EMS when control stops (default off) also exits after 30 minutes so the supervisor restarts EMS; that skips the AUTO restore, like any hard exit. It does **not** catch a Mac that is off or offline: that would need a check from another device.
- **NTP:** the Pi's clock **must** be synced (price/charge windows are time-critical). `health.ntp_check` alerts on drift; fix with the OS time-sync service.
- **DB growth:** a daily maintenance task purges samples older than `history.retention_days` (default 90; 0 = keep forever) from both sample tables atomically, then truncates the WAL and runs an incremental vacuum to reclaim space. Timestamp indexes keep the story/forecast windows fast as the DB ages. DB/WAL size + sample row counts are on `GET /api/diagnostics` (`storage`). If the disk fills, free space then restart.
- **Logs:** when `EMS_LOG_FILE` is set (the Mac LaunchAgent install sets it to `ems/data/server.log`), app logs go to a **size-rotated** file (`EMS_LOG_MAX_MB`×`EMS_LOG_BACKUPS`, default 5 MB × 5); per-request access logging is off. `server-crash.log` holds only launchd start/crash output. Tokens are redacted from logs and debug dumps.
- **Graceful shutdown:** on a clean stop (`docker compose stop`, a launchd stop/restart, or SIGTERM) **in operational mode**, the EMS issues **one final safe-restore command** — the battery's captured original vendor mode, or `AUTO` if unknown, and never a forced charge/discharge — so it never stops mid-forced-charge/discharge. It's bounded (won't hang shutdown on a slow/offline device) and audited (`shutdown_restore`). In dry-run nothing is written. **Charge commitment (#177):** if a `GRID_CHARGE_TO_TARGET` was active, it is **kept in control state** across that AUTO restore. After restart the control loop either resumes CHARGE (deadline still ahead, SoC below target, armed, not dry-run, data not unsafe) or clears it with an audited abort reason (`commitment_aborted: dry_run` / `expired` / `unsafe` / …). Operators see this in the audit log and on `GET /api/decision` → `charge_commitment`.
- **Recorder health:** if sampling stops (full disk, DB lock, dead device), `GET /api/diagnostics` (`recorder`) shows `consecutive_failures`, `last_success_at`, and `last_error` — so the cause is visible, not just inferred from stale data.
- **Control-loop soak counters (#179):** during a Mac Mini / Pi soak, open **System → Model health** (ops rows) or `GET /api/diagnostics` → `control_loop` for since-boot cycle latency, stale-sensor cycles, HTTP read retries, mode applies, validator rejects, and outcome breakdown (`idempotent` / `dry_run` / `fail_safe` / `applied`). Latency percentiles stay under `perf.control_cycle`. Grep app logs for `control.cycle_summary` (key=value). No Prometheus/`/metrics` stack — diagnostics and logs only. Counters reset on process restart; they advance on operational control ticks (dry-run advisory path does not write the battery).
- **SQLite lock incidents (F-45 / #311):** history, audit, settings, cache and control-state share one database file, and WAL still allows only one writer. A busy database must **not** turn steering off. `GET /api/diagnostics` → `storage_locks.<store>` shows `retries` (≥ 0) and `last_lock_event` (`writer`, `at`, `duration_ms`, `attempt`) for `history`, `settings`, `audit`, `auth`, `cache` and `control_state`. The process total is `storage_write_retries`. In the log, `sqlite lock event store=… writer=… duration_ms=… attempt=…` is one failed attempt; `sqlite lock wait writer=… duration_ms=… blocked_by=…` is a writer that waited on the in-process gate. A non-critical give-up (plan history, gas, carbon, finance rollup, audit, cache) is a single warning `non-critical sqlite write skipped after 3 attempts` and the control cycle stays on its normal outcome (`control.cycle_summary` `fail_safe` does not move for that hiccup). `control_state` is critical: after 3 attempts EMS writes an audit row `control_state_write_failed` (detail `audit_id` **F-45**) and raises the `control_state_locked` alert. It does **not** send an extra battery command. Real stale sensors, prices or an unreachable battery still fall back to AUTO — a lock line is not that fallback.

## When something looks wrong

1. Check the **freshness indicators** and **alerts** first (stale prices/forecast, battery write failed, fallback active, NTP).
2. If `FALLBACK ACTIVE`, the battery is in `AUTO` — safe but not optimising. Find the stale input via `/api/freshness`.
3. Check `docker compose logs ems` for the decision trace and any retry→AUTO recovery.
4. To stop all automation immediately: `docker compose stop ems` (reverts to battery `AUTO`).

See `failure-modes.md` for the full detection → safe-behaviour → recovery table.
