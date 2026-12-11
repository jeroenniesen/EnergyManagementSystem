# Live device integration

How to run the EMS against the real devices. **Sensing is read-only and is the default.** Battery
*control* is a separate, deliberately-armed step: it stays OFF (`dry_run`, no writes) until you turn
on **`control.operational`**, configure a live Indevolt IP with live devices, **and** wire a live
Tibber price source — only then is the write driver armed (#126). See
[Hands (battery control)](#hands-battery-control) below and `docs/control-model.md` for the
ownership state machine and guardrails.

## Enable live mode

```bash
# read the real devices defined in config.yaml (devices: block)
EMS_SOURCES=live uv run python -m ems.main
```

`config.yaml` holds the LAN addresses (not secrets):

```yaml
sources: { mode: mock }        # or: live  (env EMS_SOURCES=live overrides)
prices:  { provider: mock }    # or: tibber (env EMS_PRICES=tibber)
devices:
  p1_ip: 192.168.1.10         # HomeWizard P1 (net grid)
  solar_ip: 192.168.1.11      # HomeWizard kWh (solar)
  car_ip: 192.168.1.12        # HomeWizard kWh (EV)
  indevolt_ip: 192.168.1.20   # Indevolt main tower; also works as a single tower
  indevolt_ips_extra: ""       # Optional comma-separated additional towers
```

Secrets are never committed. Bootstrap via env (`TIBBER_TOKEN`, `EMS_WEB_TOKEN`, …) or paste them in the Settings UI (SQLite settings store, masked on read). Plain-string `web.auth_token` in yaml also works for the shared web token — there is no `!secret` yaml tag.

## Status (verified 2026-06-28)

| Sense | Source | Status | Notes |
|---|---|---|---|
| Grid (net) | HomeWizard P1 `/api/v1/data` | ✅ **live** | `active_power_w` = +import/−export, used directly |
| Solar | HomeWizard kWh | ✅ **live** | production = magnitude of `active_power_w` |
| EV load | HomeWizard kWh (3-phase) | ✅ **live** | `max(0, active_power_w)` |
| Prices | Tibber GraphQL | ✅ **live** | verified end-to-end — 96 quarter-hourly slots feed the planner (token note: the value includes a trailing `-1`; it is NOT pure hex). |
| Battery power + SoC | Indevolt OpenData RPC | ✅ **live** | keyless `POST /rpc/Indevolt.GetData?config={"t":[keys]}` — keys 6002 SoC, 6000 power, 6001 state, 7101 mode (decoded from the official INDEVOLT/homeassistant-indevolt integration). Verified: SoC 40 %, power signed +discharge/−charge. |

Status (2026-06-28): **ALL 3 device groups live — data_quality `complete`.** HomeWizard meters,
Tibber prices, and the Indevolt battery (SoC + power) all verified end-to-end through the running
server. The Indevolt read needs **no key**: the local API is open and the `GetData` `config` is
`{"t":[<register keys>]}` (POST), decoded from the official Indevolt HA integration. Modbus/502 is
closed; the RPC on :8080 is the interface.

If the battery ever becomes unreadable, `soc`/`battery` age to MISSING, data-quality goes
**unsafe**, and the decision falls back to **AUTO** (self-consumption) — fail-safe by design.
Watch it on the **System** page (per-signal sensor checks) and the dashboard freshness chips.

### How the Indevolt read was solved (no key needed)

The local API is open and needs no device key. `GET /rpc/Sys.GetConfig` returns the device identity
(`type: CMS-SF2000, sn: 3301958491`); the data read is `POST /rpc/Indevolt.GetData?config={"t":[…]}`
(JSON, ≤8 keys/call) — the `config` shape and register keys (6002 SoC, 6000 power, 6001 state,
7101 mode, 142 capacity) were decoded from the official `INDEVOLT/homeassistant-indevolt`
integration. `ems/sources/indevolt.py` implements exactly this.

```
TIBBER_TOKEN='<token>' uv run python scripts/verify_live.py    # all 3 groups -> PASS
```

## Hands (battery control)

The real control driver — `IndevoltBatteryDriver` (`ems/sources/indevolt_driver.py`) — IS
implemented and wired into the live control loop. It maps a `PhysicalMode` to the documented
SetData registers (mode 47005 · state 47015 · power 47016 · target-SoC 47017) and confirms each
write by re-reading. The full chain (plan intent → `ModeController.decide()` → `driver.apply()` →
correct `SetData`, confirmed) is unit-tested end-to-end against a mock device.

Control is **off by default and gated** — the battery is never written until you deliberately arm
it. In the shipped config the driver is built unarmed and `dry_run` stays on. `build_wiring`
(`ems/connection.py`) arms the real driver (a real `SetData` transport, `armed=True`) and lifts
`dry_run` **only when all of** these hold:
1. **no host lock in `config.yaml`** — `dev.mode: mock`/`replay` or an explicit
   `control.dry_run: true` lock the machine in watch-only and always win (#136). The starter leaves
   both keys out (= no lock); an explicit `false` / `live` also means no lock,
2. **Settings → Watch only OFF** (`control.dry_run: false`; #171; missing store value ⇒
   watch-only),
3. **`control.operational` is enabled** (Settings → Control & safety; off by default),
4. a live **Indevolt IP** is configured with live devices on, and
5. a **live Tibber price source** is wired (`connection.use_live_prices` + `prices.tibber_token`).
   Mock/demo prices keep `dry_run` on (#126) — EMS never live-commands on synthetic prices.

When any gate fails (the default), `apply()` refuses to write and `decide()` is never even reached
in dry-run. If the UI operational toggle is ON while config or Settings still forces dry-run,
startup logs a WARNING and the System **Run mode** row explains why writes stay off. Going live is
therefore: turn on live devices (read-only sensing), configure Tibber, restart and let EMS watch
for at least 24 h, then an **admin** uses Settings **Watch only OFF** + **operational ON** and
**Apply & restart**. The server refuses that lift (403/409) unless the caller is an admin password
session and the go-live checks pass (`GET /api/control/go-live`, Manage → Go live;
`ems/control/go_live.py`). The live-watch clock starts on the first boot with live meters +
battery + Tibber and resets on a boot without them. A go-live that passes the gate writes a stamp
(`runtime_state` `control.go_live_at`); **boot requires it**: Settings Watch only OFF without a
stamp (e.g. saved while config.yaml still locked the host) is reset to ON before wiring and
audited. Installs whose yaml explicitly says `control.dry_run: false` (and is not otherwise
locked) are pre-gate live installs: boot writes the stamp for them once. A restart while charging still hands the battery back to AUTO
(`shutdown_restore`, #127). Active `GRID_CHARGE` commitments are **persisted** (#177): after
restart EMS either **resumes** the charge (if still valid and live) or **aborts with an explicit
audit reason** (e.g. `commitment_aborted: dry_run`) — never a silent wipe. Prefer flipping
dry-run / restarting after the cheap window ends when possible; see
`docs/operator-runbook.md`.

### Migration (pre-#136 installs)

Production often runs from the git checkout via `scripts/upgrade.sh` (config-preserving: backs up
and restores operator `config.yaml`, then `git merge --ff-only` / tarball excluding that file and
`ems/data/`). After the #136 floors, an operational Mac Mini / Pi whose **operator** `config.yaml`
still has `dev.mode: mock` and `control.dry_run: true` **stays watch-only** on restart (safe). To
keep live control across upgrade, set `dev.mode: live` and `control.dry_run: false` in your
config (or remove both lines — absent means no host lock since the in-app go-live flow)
**before** upgrading (and keep live Tibber prices configured — #126). Do not use a raw
`git pull` on a dirty `config.yaml` — use `./scripts/upgrade.sh` (or `--dry-run` first).

Once armed, extra guardrails still apply: idempotency (no write unless the mode actually changes),
minimum dwell, a daily switch cap (failed writes count too), fail-safe to `AUTO` on unsafe data, and
a **graceful-shutdown safe-restore** that hands the battery back to its safe vendor mode on stop
(see the operator runbook). The plan's target SoC / power are wired through to `setdata_registers`,
so `apply()` charges to the planned target, never silently to 100%.

**Tibber outage while live (#126):** day-ahead cache stays usable per SPEC §6 (the 15‑min cache TTL
only throttles polls). Control fails over to vendor self-use only after **2 hours** since the last
successful Tibber fetch **and** **3** consecutive failed/empty fetches — so a single 429 cannot
burn a mode switch. The status badge's "sinds hh:mm" is the frozen start of that failure streak.
The car-charging hold still applies on top of the outage fail-safe (never AUTO-discharge into the
car).

## What's intentionally NOT done

- **No live battery write was ever issued** — by design (the triple gate above).
- **Solar forecast stays mock** (no Solcast key / configured lat-lon yet).
- Daylight sign conventions for solar/EV were validated at night (both ~0 W); confirm the solar
  sign during production (the adapter takes the magnitude, which is correct for a one-way PV meter).

## Tests

Unit tests use **recorded device payloads** — no hardware in the test suite (CLAUDE.md). Live
verification is done by running the probe/server manually against the device IPs.
