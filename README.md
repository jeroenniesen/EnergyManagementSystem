# Energy Management System (HEMS)

A **mode-switching home energy manager** that smart-charges an Indevolt home battery using a free
solar forecast and dynamic (Tibber) electricity prices.

- **Summer:** fill the battery from solar surplus so the house runs the night on battery (+ reserve).
- **Winter:** charge at the daily price *dip* and discharge during the price *peaks* (arbitrage).
- **`auto`:** picks the strategy from the actual forecast surplus + price spread, not the calendar.
- **[Full every night](docs/nightly-full.md)** optionally targets 100% by 07:00 in the cheapest
  overnight charging window. Your daytime strategy stays in place.
- **Built-in web UI** with graphs (price, forecast vs actual, SoC, mode timeline, savings), a map to
  set your location, plain-language explanations, and an optional AI chat.
- **Fail-safe by design:** ships in simulation, and **never writes to the battery** until you
  deliberately turn on operational mode — sensing is read-only.

## Install on macOS or Linux (one command)

On macOS (including Apple Silicon) or Linux, run:

```bash
curl -fsSL https://raw.githubusercontent.com/jeroenniesen/EnergyManagementSystem/main/scripts/bootstrap.sh | bash
```

That's it. It downloads the latest [release](https://github.com/jeroenniesen/EnergyManagementSystem/releases)
to `~/EnergyManagementSystem` and bootstraps everything (no sudo,
Homebrew, or system-wide package changes): installs `uv` if needed, fetches a repo-local Node only
if needed, builds the dashboard, syncs the Python environment, starts the app, and prints the URL.
On macOS it installs a LaunchAgent; on Linux it installs a `systemd --user` service. Then open
**http://localhost:8080**.

Linux auto-start requires a user `systemd` session. For a headless machine, enable user lingering
for your account (`loginctl enable-linger "$USER"`, subject to your administrator's policy), or use
`./scripts/install.sh --foreground` under your existing supervisor. The installer never uses sudo.

<details><summary>Prefer to clone first?</summary>

```bash
git clone https://github.com/jeroenniesen/EnergyManagementSystem.git
cd EnergyManagementSystem
# Choose a published version on GitHub Releases. A git tag alone may still be pending.
git checkout --detach vX.Y.Z  # replace with that version
./scripts/install.sh        # auto-start for macOS/Linux
./scripts/install.sh --foreground  # run in this terminal, no service
# or: make install / make dev
```
</details>

### Isolated deployment pilots

Start with the [Dutch Mac mini installation and test guide](docs/mac-mini-pilot.md) to try the container alongside an existing EMS installation.

See [managed containers](docs/managed-container.md) for the watch-only Mac and Linux
pilot, [signed updates](docs/container-updates.md) for version selection and rollback,
[local recovery](docs/container-recovery.md) for encrypted export and test restores,
and [EMS Supervisor](docs/supervisor.md) for the opt-in native macOS handover.
Existing installations stay on their current launcher. A native pilot must return to
the original launcher before an in-place upgrade.

### Upgrading

To update a running install (macOS or Linux) to the latest release without losing configuration:

```bash
curl -fsSL https://raw.githubusercontent.com/jeroenniesen/EnergyManagementSystem/main/scripts/upgrade.sh | bash
# or from a checkout:  make upgrade   /   ./scripts/upgrade.sh
# plan only:            ./scripts/upgrade.sh --dry-run
# a specific release:   ./scripts/upgrade.sh --ref v0.1.0
# development (main):   ./scripts/upgrade.sh --branch main
# wait a week first:    ./scripts/upgrade.sh --channel quiet   (--channel direct: newest at once)
```

`upgrade.sh` first checks for a published release. If verification fails it leaves
the installation in place. It **backs up** `config.yaml` (and any `*.local.yaml` / `secrets.yaml`) under
`ems/data/upgrade-backups/<timestamp>/`, updates the code to the selected published `vX.Y.Z` release
(git checkout, or a release tarball without git; never backwards),
**restores your operator `config.yaml`**, verifies live arming keys did not drift back to the
tracked `mock` / `dry_run: true` starter, then rebuilds and restarts the LaunchAgent or
`systemd --user` service. When the new version does not build or start, the previous version is put
back. Runtime Settings in `ems/data/` (SQLite) are copied first and never touched by the
pull/tarball. See `scripts/upgrade.sh --help`, [CHANGELOG.md](CHANGELOG.md) for what changed, and
[docs/releasing.md](docs/releasing.md) for the version scheme.

### Managing it

```bash
make restart      # restart after changing device/connection settings (or: ./scripts/restart.sh)
make uninstall    # stop + remove the auto-start service (keeps your data)
make dev          # run in this terminal instead of as a service (./scripts/install.sh --foreground)
```

Most settings (strategy, planner, AI, theme) apply instantly. **Device/connection changes** — meter
IPs, the Tibber token, the live-devices toggle — take effect on the next restart; the UI flags those
fields. Restart with `make restart` (or `./scripts/restart.sh`); the script uses LaunchAgent on
macOS and the systemd user service on Linux. Logs are at `ems/data/server.log`.

## Everything is configured in the web UI

**This repository contains no credentials, IP addresses, or tokens** — it ships in credential-free
*simulation* mode. You set up your own system entirely in the UI (Settings), and your values are
stored locally in `ems/data/` (which is never committed):

| In the UI you set… | for… |
|---|---|
| **Connection** — "use live devices / live prices" | switch from the simulator to your real hardware |
| **Energy meters** — HomeWizard P1 / solar / car IPs | live power + house-load reconstruction |
| **Battery** — Indevolt IP(s), capacity, reserve | battery sensing (and, later, control) |
| **Electricity prices** — your Tibber token | live day-ahead prices |
| **Solar & location** — pin on a map, tilt/azimuth/kWp; optional Solcast provider + key | the solar forecast (Forecast.Solar by default) |
| **AI explanations & chat** — MiniMax API key (optional) | natural-language explanations + chat |
| **Access & security** — an optional access token | require a token to change settings/control |

Nothing here needs an environment variable or a config file edit — it's all in the UI.

## Safety

- Ships in **mock + dry-run**: the simulator runs with no devices, and the battery is never written.
- **You go live in the app, not in a file.** Settings → **Watch only** (default ON) and **Let the
  system control the battery** (default OFF) are the switches; both take effect after **Apply &
  restart** (#171). Missing/uncertain store value ⇒ watch-only. Turning them toward live is
  **gated on the server**: only an **admin signed in with a password** (no access tokens, never
  remotely), and only when the go-live checks pass — running on live meters + battery and live
  Tibber prices (#126), battery reachable, usable sensor data, and **at least 24 h of watching**
  live data. Manage → **Go live** shows the checklist. Every go-live is in the audit log.
- **`config.yaml` is an optional host lock (#136).** The starter leaves `dev.mode` and
  `control.dry_run` out. Adding `dev.mode: mock`/`replay` or `control.dry_run: true` locks that
  machine in watch-only and always wins over Settings — the web UI can never lift it.
- Reads always work for a guest; only *changes* can be protected by the access token.

### Migration note (upgrade from pre-#136)

If you already run live battery control:

1. Keep `dev.mode: live` and `control.dry_run: false` in **your** `config.yaml` (they still mean
   "no host lock"). An older untouched starter (`mock` + `dry_run: true`) stays locked in
   watch-only — remove those two lines to use the in-app go-live flow.
2. Use **`./scripts/upgrade.sh`** (not a raw `git pull`). It side-steps and restores operator
   `config.yaml`, so local edits no longer abort the pull and are not replaced by the mock
   starter. Backups land in `ems/data/upgrade-backups/`.

## Developing

```bash
make test     # Python test suite (uv run pytest -m "not slow")
# Stress tests (not in make test / the blocking CI backend job):
# uv run pytest -m slow ems/tests
# EMS_STRESS_P99_MAX_S=5 uv run pytest -m slow ems/tests/test_storage_concurrency.py
make lint     # ruff
make build    # build the React/Vite dashboard
make e2e      # Playwright end-to-end tests (hermetic: isolated DB, forced mock)
make dev      # run in the foreground on this machine
```

A `Dockerfile` is included for container deployments (Raspberry Pi / server).

## Architecture & docs

**[`SPEC.md`](./SPEC.md)** is the single source of truth (architecture, APIs, decision logic,
config, deployment). Supporting docs in **[`docs/`](./docs/)**:

- [`docs/compatibility.md`](./docs/compatibility.md) — **does EMS fit your home?** Supported
  battery, meters, tariffs, forecast providers, EV (advice-only), and honest limitations.
- [`docs/control-model.md`](./docs/control-model.md) — P1-zeroing contract, `BatteryIntent`,
  target-SoC math, the `Plan` object + validator, ownership state machine.
- [`docs/energy-model.md`](./docs/energy-model.md) — sign conventions, house-load reconstruction.
- [`docs/config-reference.md`](./docs/config-reference.md) — every config key.
- [`docs/live-integration.md`](./docs/live-integration.md) — wiring real HomeWizard/Tibber/Indevolt.
- [`docs/operator-runbook.md`](./docs/operator-runbook.md) — disable EMS, force AUTO, restore.
- [`docs/ml-layer.md`](./docs/ml-layer.md) — the optional, accelerator-gated ML layer.
- [`docs/legacy-retirement.md`](./docs/legacy-retirement.md) — retirement register for
  compatibility shims (owner / reason / usage signal / removal trigger).

Project conventions are in [`CLAUDE.md`](./CLAUDE.md); the north-star vision in [`GOAL.md`](./GOAL.md).

## System at a glance

| Component | Choice |
|---|---|
| Battery | Indevolt **SolidFlex 2000 (Gen-2)** — one tower or a multi-tower cluster, controlled as one logical device |
| Prices | **Tibber** day-ahead (15-min) |
| Solar forecast | **Forecast.Solar** (keyless) by default; switch to **Solcast** in Settings → Solar & location (API key + rooftop resource id — or env `SOLCAST_API_KEY` / `SOLCAST_RESOURCE_ID` on first boot) |
| Live power | **HomeWizard** P1 + kWh meters (solar, car) — local, read-only |
| EMS Core | **Python 3.12 / FastAPI** — planner · mode controller · §8.11 validator · **SQLite** history |
| UI | **React + Vite** SPA served by the EMS, no runtime CDN |
| Optional AI | `template` (default) / `external_llm` (MiniMax) explainer + chat — minimal redacted payload |
| Hardware | **Mac (Apple Silicon)** · **Raspberry Pi 5** · containerised |

## What you'll see

- **Dashboard** — live status, the current strategy, the next-24h plan, and today's energy Sankey.
- **Car card** (optional, off by default) — set a weekly minimum-charge schedule and it tells you the
  cheapest window to plug in before each ready-by, from a manual SoC anchor plus the car's measured
  charging (dashboard and iOS app). Advisory only — v1 never controls a charger or the car.
- **Insights** — three 0–100 scores that trend over **day / week / month / year**: *self-consumption*
  (solar kept on-site), *CO₂* (% avoided vs. a no-solar/battery/EMS home), and *best-price* (how well
  grid imports were timed) — each explaining itself — plus a *where-your-energy-went* panel (kWh from
  solar/grid/battery → house/car). Read-only, rolled up from local history.
- **Chat · Settings · Audit · System** — assistant, configuration, the decision log, and health checks.
  The System page also offers a one-click **export package**: your whole history as CSVs (energy,
  prices, solar forecast vs. actual, plan history, daily savings, gas & CO₂, decision log) plus a
  plain-language health summary — redacted (no tokens, IPs or location), for your own analysis or to
  share for a check-up.
