# One car, one charger and the home battery

## Release boundary

Version 0.24.0 ships advice and offline scheduling. The Mini does not send
commands to a charger or car. Editing a departure writes a goal to EMS.
Comparing an immediate start changes only the display. The installed battery
controller, its overrides and its validation remain authoritative.

## Live advice

With EV advice enabled, a recent car charge level and a departure, the existing
`GET /api/car/plan` response can include `journey`. Clients retain the weekly
schedule and manual controls when the optional field is absent. A one-time
departure replaces only the weekly occurrence on that date. Earlier trips
remain first because the energy used while driving is unknown.

- Recompute on read from the latest car level, settings, prices, forecasts,
  effective charger cap and the same home projection used on the dashboard.
  Each result carries an input fingerprint. It is not a write authorization.
- Reserve projected home consumption and battery charging once. Ignore home
  battery discharge as a source of car energy. Never compensate for a reduced
  current limit. Replan when the observed limit changes. Site ceilings are
  aggregate estimates and cannot establish instantaneous per-phase headroom.
- Split time into real UTC quarters including partial boundaries. Estimate AC
  energy including charging losses. Rank the known blocks by incremental
  cost including forgone export. Use unknown rates only as provisional
  coverage. Show grid purchases separately from opportunity cost. A missing
  price for an import produces a null cost.
- `recommended` and `immediate` share constraints. `latest_start` is a
  forecast at the available cap. Neither readiness nor charging is guaranteed.
  With missing home projection, use the expected load profile and flag the
  missing battery forecast. Unknown solar contributes no power.
- Use the existing plug reminder settings, three-hour lead and deduplication.
  A configured reader must confirm unplugged with recent, warning-free data.
  Without one, ask the driver to check the cable. Pause advice when away,
  skipped or operating from stale charge data.

## Verified profiles in offline simulation

Run `python -m ems.shadow_sim --scenarios` and
`python -m pytest ems/tests/test_joint_shadow.py ems/tests/test_car_advice.py`.
The simulation optimizes both batteries together under their deadlines, the
home reserve, phase and branch limits and the local balancer. Compare the
existing solar-first profile with `Session.economic=True`. A separately
verified single-phase profile permits a fixed alternative before charging.
Changing phase count between charging blocks also requires an explicit
`verified_switch_pause` in quarters, a verified idle connection and a
validated power profile. The simulation enforces at least that many complete
idle quarters. Its solar, mixed, grid and wait labels describe energy sources,
not specific Peblar firmware commands. No profile is inferred from a model name.

## Commissioning before future control

Follow the [Peblar Business roadmap](2026-12-18-peblar-business.md).
Verify firmware, installation limits, meter balance, management contract,
authorization, session identity and existing schedules on site. Record a
read-only baseline first. The charger owns local load balancing, RFID and
business accounting. Keep the vehicle charge source separate.

A future, separate write adapter requires explicit approval for a supervised
trial and independent proof of temporary limits, read-back, safe expiry and
each supported mode or phase transition. Reject stale or changed plans,
warnings, mismatched sessions, unknown limits and unconfirmed writes. Never
replay an old command after restart. Require an idle dwell before switching
and test refusal, disconnection, duplicate requests and loss of the Mini.
Require a further explicit approval before automatic operation.

## v1 advisory layer (exists today)

Design: [`../docs/superpowers/specs/2026-07-12-ev-charging-design.md`](superpowers/specs/2026-07-12-ev-charging-design.md); spec summary: `../SPEC.md` §16 "EV charging advice (v1: visual only)". Modules:

- `ems/cars.py` — static database of popular EU EVs (usable capacity + onboard AC limit) for the brand/model picker.
- `ems/ev_schedule.py` — the weekly per-day-of-week minimum-SoC schedule (`enabled`/`min_pct`/`ready_by`) and DST-safe deadline materialization.
- `ems/ev_session.py` — charging-session detection from the HomeWizard car meter + the manual-anchor SoC estimate (`soc = anchor + measured kWh × η_c / capacity`; driving not modeled).
- `ems/ev_planner.py` — the pure "math core": deadline-driven, cheapest-slot-first charge planning (solar surplus valued at feed-in), with a brute-force cost-optimality cross-check in its tests.
- `ems/web/api.py` — `GET /api/cars` (picker data), `GET /api/car/plan` (plan + advice), `POST /api/car/soc` (the manual anchor; auth-gated + audited like `POST /api/control/override`).
- Web: a Settings "Car" group (picker + schedule editor) and a dashboard Car card (SoC, next deadline, plug-in windows). iOS: a `CarPanel`. Export: `ev_sessions.csv` + a car plan/schedule snapshot.

All of the above is **advisory only** — it recommends a plug-in window, never actuates a charger or the car, and shares no code with the battery writer (`ems/sources/battery.py`) or `ems/control/`; the existing car-guard (never discharge the home battery into the car, `../SPEC.md §4.5`) is untouched.

### Winter EV exogenous (#181 / W-B1) — UI advice bridge toward B-17

Separately from the Car-card charge *advice*, the **winter battery planner** may surface a known EV-import day in slot reasons (`ems/planner/ev_load.py` → `expected_ev_kwh` into `_plan_winter` reasons only). It does **not** inflate house-battery shortfall / `n_charge` / `target_soc` (pack cannot feed the car). Sources (fail-soft): `skip_today`, manual `ev.expected_day_kwh` / `ev.day_hint`, schedule-enabled weekday (configured schedule owns off-days), or same-weekday `daily_energy.ev_kwh` history when the schedule is default all-off. Slot reasons include `EV load expected ~X kWh`.

This is an **advice/forecast bridge** for operator awareness on EV-import days (W-B1 —
house-battery buy sizing stays on peak house load only). It:

- **does not** write to Tesla/OCPP/charger hardware,
- **does not** inflate winter shortfall / `n_charge` / `target_soc`,
- **does not** unblock B-17 / #105 (charger control) or B-71 / #106 (peak-protect EV optimizer),
- **does not** change the car-guard or the single battery writer.
