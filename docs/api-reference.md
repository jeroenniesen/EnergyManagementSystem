# API Reference — devices & services

Quick, concrete cheat-sheet for every integration. Details and rationale are in `../SPEC.md` §6. **Verification is per-integration:** public API shapes (Tibber GraphQL, HomeWizard local API, Forecast.Solar) are checked against vendor docs; **device-/account-/firmware-specific values are runtime-specific** and tagged **CONFIRM@M0/M1** (see `../SPEC.md` §17). Re-check vendor docs before relying on a specific field.

---

## Battery options

`GET /api/battery-options` returns the saved choice, active mode, a revision,
and two projections of the same night. Add `?mode=safe&value=65` to compare a
different choice. The estimate covers grid energy used for charging between
23:00 and 07:00 local time. Missing prices or telemetry leave the estimate
unavailable. The history contains up to eight previous choices for editors.

`POST /api/battery-options` accepts exactly `mode`, `value`, `reserve` (0–20 kWh),
`advice` (boolean) and the revision returned by GET. Values are integers.
Use zero for `auto`, `full`, `self` and `room`. Set `safe` to 20–90 percent,
`trip` to 1–28 local calendar days or `cheap` to an exclusive 10–40 ct/kWh ceiling.
A 409 requires reloading and confirming again. On a lost acknowledgement,
read back the saved choice before retrying. Restoring a choice follows the same flow.
The existing admin phone control grant covers these signed writes at home and away.
There is no general settings write access through this endpoint.

The server distinguishes `trial` from `watch`. Trial modes only run in parallel
until reviewed. Reserve and advice changes still take effect as usual.
The separate watch-only and operational controls continue to apply to every mode.

## Battery day detail

`GET /api/battery-day?day=today&language=nl` is a read-only dashboard detail for
`today` or `yesterday` in the installation time zone. Supported languages are `nl`
and `en`. Clients load it on demand. A client paired with an older host can keep
using the regular dashboard if the route returns 404.

Two optional fields support the personal day view. `pattern` compares home load
excluding EV charging from 12–15 and 17–20 on the same weekday over four weeks.
It requires at least two days with all 24 quarters, each with at least 75%
coverage and no quality flags. `shift` contrasts the average EUR/kWh of the next
complete hour starting on a quarter with the lowest non-overlapping later hour
of known prices that day. Both are nullable. The comparison assumes steady grid
use and does not change any schedule.

The response carries `date`, elapsed `duration` in minutes, `now` (today only),
`points`, chronological `events` and an optional `goal`. Use elapsed `minute` for
positions and the supplied local `time` label for display, including clock changes.
Prices are EUR/kWh. A null state of charge or price means unknown. Historical
readings are quarter averages except for the specific end reading of a charge
request. Separate events can share a timestamp. An unconfirmed command is a
decision, never a measurement. A late settlement outside the two-minute window
does not establish the charge at the deadline. The route returns no raw audit
messages. Forecast revisions compare matching future quarters and do not imply
a change in battery mode.

## Indevolt battery — OpenData API (local)

- **Model:** SolidFlex 2000, Gen-2. One tower and multi-tower clusters are supported and controlled
  as one logical device. `/api/battery` reports the configured topology and per-tower status.
- **Tariff economics:** `/api/plan` and `/api/report` include `tariff_policy`, showing the import and
  export fee assumptions applied to economics. This affects planning and reporting only; it never
  becomes a direct battery power command.
- **Insights costs (2026-12-13):** `/api/report` (day/week/month; `null` for year and future
  windows) carries an optional `costs` block: `used_kwh`, `used_eur`, `eur_per_kwh`,
  `base_load_w` (always-on load from night quarters), `by_consumer[]` (`car` / `base` / `house`
  with `kwh` + `eur`), `expensive_moments[]` (≤ 3 runs in the day's dearest quarter where the car
  charged or the house drew ≥ 1.6 kW above always-on: `source`, `start`, `end`, `kwh`, `eur`,
  `alt_start`, `alt_eur`, `delta_eur`) and `tips[]` (`car_later`, `base_load`). Solar is free;
  battery energy costs what it cost to store. Display only. Push key `ev_charging_expensive`
  (settings `notify.ev_expensive`, default on; `notify.ev_expensive_min_eur`, default €1).
- **Resident must-charge override (#322 / F-41):** `GET/POST /api/override/must-charge` and `DELETE /api/override/must-charge`. POST body `{target_soc, deadline}`. `deadline` is either an ISO-8601 timestamp with a timezone offset, or `HH:MM` (the next occurrence strictly after now in the site timezone), at most 24 h ahead. `target_soc` is between the effective floor + 5 and 100. Missing or invalid prices, or an unknown battery capability, return **422** `{"detail": "geen sturing"}` and store nothing. While scheduled, `GET /api/battery-plan` can include `graph.charge_goal` with the requested percentage, deadline, estimated first rise and completion, and time-stamped charge levels. These are projections, not measured power. A missing estimate is expected during pauses, watch-only operation or an incomplete plan. The optional boolean `keep_until_deadline` defaults to false (one-shot). When true, the target remains scheduled after it is reached. EMS protects the last percentage point above the target and replans if the level falls below it, subject to all price, budget and device limits. The flag persists with the override across restarts. `scheduled` indicates a stored request, `target_met` reports a reached target, and `active` means the planner is asked to charge. None of these is a measurement of current flow. The response includes `unreachable_reason` when the price cap, daily ceiling, cycle budget or battery power cannot reach the target, and `execution: "alleen kijken — niet uitgevoerd"` when watch-only or dry-run is on. POST and DELETE require operate; GET is view. Audit categories: `must_charge_override_start`, `must_charge_override_end`, `must_charge_override_cancel`.
- **Charge comparison (0.19)**. Supply `target_soc` and `deadline` on GET to read
  `preview.options` and `preview.revision`. Each option carries a deadline, forecast,
  power samples, charge-only import estimate and total estimated charging cost
  until that deadline. The comparison excludes unrelated house imports.
  To apply an option send the exact absolute deadline, target, `keep_until_deadline: true`,
  `choice` (base, later or higher), `price_limit` (option limit) and `revision`.
  A changed goal or lost feasibility returns 409. Invalid limits return 422.
  Ordinary POSTs still use the configured price. The higher limit only affects
  the resident overlay, never the automatic precautionary charge.
- **Recent week**. `GET /api/finance?period=week&rolling=true` ends on the
  requested site-local date (today by default) and includes six preceding dates.
- **Buy-pool explainability (#315):** `/api/plan` and `/api/decision` (and `decision_reason` on
  `/api/battery-plan`) may include optional `buy_pool` — `state`, `max_buy_eur_per_kwh`,
  `cheapest_slot`, `shortfall_kwh`, `next_chance`, `pool_size` — when the planner sized a grid
  charge need. Explain-only; does not change control.
- **Verification:** `GET /api/plan-verification` compares the current planned intent with the latest
  measured SoC and battery/grid power. It returns `awaiting_measurement`, `observed`,
  `unexpected_charge`, or `unexpected_discharge`; it is observational and never commands hardware.
- **Implemented reality ([#182](https://github.com/jeroenniesen/EnergyManagementSystem/issues/182) refresh; B-26):** only the **direct RPC** path below ships for live control (`ems/sources/indevolt.py` / `indevolt_driver.py`). `ems/sources/ha.py` is a **read-only skeleton** (not wired into the control loop). The "Primary control path = Home Assistant" bullet and the whole "Home Assistant (the EMS talks to HA)" section at the bottom of this file are **planned, not yet implemented** ([B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107)). The device also needs **no auth in practice** — plain HTTP POST, IP-only — contrary to the Digest-auth line below.
- **Primary control path (target design) = Home Assistant** (official integration, repo `github.com/INDEVOLT/homeassistant-indevolt`). **Resolve the exact surface with the M1a capability probe** (`../SPEC.md` §6.5) — the integration exposes **fewer services than you might assume**:
  - **Services (the only two):** `indevolt.charge` and `indevolt.discharge` — each runs *until a target SoC*. Treat `{power: W, target_soc: %}` as **candidate** params and **confirm the schema at the probe**.
  - **No `indevolt.stop`, no `indevolt.change_mode`.** Those are **entities**, not services:
    - **Standby / idle hold** → a **button** entity ("Enable standby mode").
    - **Self-consumption / mode** → a **select** entity ("Energy mode") — read its options at the probe.
    - **Discharge floor (min SoC)** → a **number** entity ("Discharge limit").
    - **Max AC output / feed-in / inverter input limit** → **number** entities (Gen-2).
    - **Grid charging** → a **switch** entity ("Allow grid charging"). Plus bypass/LED switches.
  - SoC/power exposed as **sensors**. `battery.py` builds its mode→action mapping from what the probe finds (`../SPEC.md` §6.5).
- **Fallback (target design) / actually-shipped path today = direct RPC** (enable local API in the Indevolt app first):
  - `POST http://<ip>:8080/rpc/Indevolt.GetData` (read) · `…/Indevolt.SetData` (write) · `…/Sys.GetConfig`
  - Auth: **HTTP Digest** (user `opend` + device key) per the OpenData docs — **not observed or required in practice**; the shipped client (`ems/sources/indevolt.py`) posts unauthenticated and it works.
  - **Mode** = data point `47005`: `1` self-consumption · `4` real-time control · `5` ToU schedule · `0` outdoor.
  - **Real-time control** (mode 4), write together: `47015` state (`0` idle / `1` charge / `2` discharge) · `47016` power W (≈50–2400, model-dependent — read real max from GetData) · `47017` target SoC (5–100 %).
- **Rate limit:** ≥ 5 s between writes (1 s min). **Not** for continuous modulation.

## HomeWizard — local API

- Discover via mDNS `_hwenergy._tcp.local`. `GET http://<ip>/api` → `product_type` (branch on it; pin one API version per device).
- Your devices: grid = **P1 (`HWE-P1`)**; solar & car = **kWh meters (`HWE-KWH1/3`)**.
- **v1 (token-less):** `GET http://<ip>/api/v1/data`. P1 raw telegram: `GET /api/v1/telegram`.
  - Fields: `active_power_w` (P1 signed: + import / − export), per-phase `active_power_lN_w`, `total_power_import_kwh` (+ `_t1/_t2`), `total_power_export_kwh`, voltages/currents, gas `total_gas_m3`.
- **v2 (recommended):** HTTPS + **bearer token**. Token: press button → `POST https://<ip>/api/user {"name":"local/ems"}`. Measurements `GET https://<ip>/api/measurement`. v2 **drops prefixes** (`power_w`, `energy_import_kwh`).
- **Polling:** ≥ 500 ms; power refresh ~1–60 s, gas 5–60 min.
- HA: official **HomeWizard Energy** integration (mDNS auto-discovery).
- **Sign convention & house load:** the **P1 is *net grid flow*, not house load** (+ import / − export). House load is **reconstructed**: `house_load = grid + solar + battery_power` (battery: + discharge / − charge). See `../docs/energy-model.md`. Confirm each meter's native sign at M0; fall back safely if a meter is missing/stale.

## Tibber — GraphQL (cloud)

- `POST https://api.tibber.com/v1-beta/gql` · header `Authorization: Bearer <token>` (from `developer.tibber.com/settings/accesstoken`).
- **Hourly prices** (shipped EMS path): `viewer.homes[].currentSubscription.priceInfo` → `current` / `today[]` / `tomorrow[]`, each `{ total, energy, tax, startsAt, level, currency }`. `energy` = Nord Pool spot; `total` = energy + tax (**may not include all grid/transport fees** — confirm vs your tariff). `level` = `VERY_CHEAP…VERY_EXPENSIVE`. **`priceInfo` accepts optional `resolution: HOURLY | QUARTER_HOURLY`; default is `HOURLY`** (Tibber changelog 2025-09-30). The EMS query omits `resolution` → hourly arrays, expanded to 15-min in `ems/sources/tibber.py`. If a response is already quarter-hourly, the parser detects ~15-min spacing and does **not** re-expand (no duplicate quarters — #137; fixtures in `ems/tests/fixtures/tibber/`).
- **15-min prices (NL since 2025-10-01) — placement corrected.** `priceInfoRange` is **a field of `currentSubscription`** (not a top-level `viewer` query). Required arg `resolution` (`QUARTER_HOURLY` | `HOURLY` | `DAILY`) + pagination (`first`/`last`/`before`/`after`). **Capped at 672 quarter-hours (7 d) / 744 hours (31 d) / 31 days.** Tomorrow's prices land ~**13:00 CET** (poll with jitter). Cache past slots — Tibber prices are immutable, so never re-fetch them.

  **Exact quarter-hour query (today + tomorrow's forward window):**
  ```graphql
  {
    viewer {
      homes {
        currentSubscription {
          priceInfoRange(resolution: QUARTER_HOURLY, first: 192) {
            nodes {
              total
              energy
              tax
              startsAt
              level
              currency
            }
          }
          priceInfo {                 # hourly fallback / cross-check
            current { total startsAt level }
            today    { total startsAt level }
            tomorrow { total startsAt level }
          }
        }
      }
    }
  }
  ```
  *(`first: 192` ≈ 48 h of quarter-hours; raise toward the 672 cap if you want more horizon. Verify the connection field names — `nodes`/`edges` — at first call; if QUARTER_HOURLY is empty for the account, fall back to `priceInfo` hourly and **expand each hour into 4 identical 15-min slots**.)*
- Live power (optional, needs Pulse): `wss://websocket-api.tibber.com/v1-beta/gql/subscriptions` (`graphql-transport-ws`), `subscription { liveMeasurement(homeId) { power ... } }`.
- **Free no-key fallback / cross-check (not the default provider):** HA **EnergyZero** integration (NL day-ahead hourly, tomorrow ~14:00). Also ENTSO-E (free token) / Nord Pool.

## Solar forecast

- **Implemented reality:** Solcast Hobbyist ships as `SolcastSource` (`ems/sources/solcast.py`) when configured (BACKLOG B-14); Forecast.Solar remains the keyless fallback / default (`ems/sources/forecast_solar.py`). Without a Solcast key + rooftop resource id the live path stays on Forecast.Solar; its P10/P90 stay derived (0.6×/1.15×). Solcast returns real `pv_estimate` / `pv_estimate10` / `pv_estimate90`.
- **Solcast (primary when selected, free Hobbyist):** account → **10 calls/day** (new accounts; older = 50). `GET https://api.solcast.com.au/rooftop_sites/{resource_id}/forecasts?format=json` → `pv_estimate` (kW, P50), `pv_estimate10/90`, `period_end`. 30-min periods, resampled to 15-min slots. **The EMS owns the refresh** on a daylight schedule and keeps a **daily call-budget ledger** (resets at local midnight) so a retry/refresh loop can't burn the budget. Store each forecast's **issue time + provider**. Auth: `Authorization: Bearer <api_key>`. **Where to put credentials:** Settings → Solar & location → set provider to **Solcast** (Solcast-only fields then appear), or seed on first boot via env `SOLCAST_API_KEY` + `SOLCAST_RESOURCE_ID`. Never commit tokens.
- **Forecast.Solar (fallback, keyless — rate-limited, NOT "uncapped"):** `GET https://api.forecast.solar/estimate/{lat}/{lon}/{tilt}/{azimuth}/{kwp}` → `watts`, `watt_hours_period`, `watt_hours_day`. **Limit ~12/hr per IP**, 1 plane, today+tomorrow, hourly. Azimuth: **0 = south** (raw API); **HA UI uses 180 = south**.
- **Open-Meteo (documented optional fallback only — out of core scope):** `global_tilted_irradiance` w/ `tilt`/`azimuth` (0=south). `PV_kWh = GTI/1000 × kWp × PR` (PR ≈ 0.80). ~10k calls/day, CC-BY. Add only if Forecast.Solar proves insufficient.
- **PVGIS:** one-off annual baseline (not a forecast).

## Tesla Model Y (v2, optional control)

- Commands: `charge_start`, `charge_stop`, `set_charging_amps`, `set_charge_limit`. Model Y **requires Vehicle Command signing**.
- Options: **Tesla BLE** (ESP32 + `yoziru/esphome-tesla-ble`, local, no fees — best for a HEMS) · **Tessie** (~$13/mo, HA core, easiest) · **Teslemetry** (~€32/mo) · **Tesla Fleet API** (free ≤ $10/mo credit, self-host the HTTP proxy).
- Caution: amp changes wake the car; cloud ≈30 cmd/min; `set_charging_amps` min/max undocumented — debounce + min dwell, read bounds at runtime.
- v1: EV is read-only via the **HomeWizard car meter** (no Tesla credentials needed).

## EMS `GET /api/digest` — weekly digest (B-58, negative-day drivers F-49 / #325)

Read-only JSON for the Insights “Your week” panel and the Sunday notification. Existing keys are unchanged; clients that ignore unknown fields stay compatible.

| Field | Type | Meaning |
| --- | --- | --- |
| `negative_days` | array | One entry per calendar day in the requested week with `saved_eur` &lt; 0 (positive days omitted). |
| `negative_days[].date` | string | Local day `YYYY-MM-DD`. |
| `negative_days[].saved_eur` | number | That day’s measured saving (negative). |
| `negative_days[].drivers` | array | Up to three `{key, eur, text}` items from `explain_negative_day()` in `ems/digest.py` (sorted by \|eur\| desc; sum ≤ \|saved_eur\| + €0.05). Empty when inputs are insufficient — UI shows “Oorzaak niet te bepalen”. |

Driver keys and data sources (see the `explain_negative_day` docstring):

| `key` | Sources |
| --- | --- |
| `grid_charge_cost` | Day finance (`battery_contribution_eur`) + day energy flows (`grid_to_battery`). |
| `ev_import_during_hold` | Day audit (`hold_reserve`) + day flows (`grid_to_car`, `battery_to_car`) priced via finance `grid_cost_eur` / `grid_import_kwh`. |
| `expensive_peak_import` | Day finance `avoided_expensive_eur` when negative. |
| `low_spread` | Audit/plan no-trade text with projected savings vs `planner.daily_min_savings_eur` (spaarvloer copy names the setting only after #319). |

Query `week=YYYY-MM-DD` for any date in the week, or `week=current` for the ongoing local week.
The default is the last completed Monday–Sunday week.

## Dashboard refresh and diagnostics

- `GET /api/dashboard/refresh?day=YYYY-MM-DD&have=part:hash,…` answers eleven dashboard endpoints
  in one request. Each part runs as its own internal request with the caller's headers, so access
  rules are those of the endpoint. A part whose hash matches `have` comes back without `data`.
  A part that takes longer than 1.5 s comes back as `pending`; ask its endpoint and send
  `part:wait` until that answers. The separate
  endpoints stay available; the iPhone app uses those.
- `GET /api/diagnostics/meter-check` returns `active`, `ready` and `days`: the last seven completed
  days calculated from power samples and from the P1 counters. `ready` means they agree on all
  seven. The setting `history.money_from_meter` (default off) uses the counters for new days.
- `caught_errors` in `GET /api/diagnostics` counts errors that EMS logged and carried on from, per
  logger, since the process started. Handlers that do not log are not counted.

## EMS resident advice and iPhone pairing

- `GET /api/appliance-tip` returns `{advice: null}` or the two-hour window from the same
  calculation as the morning push. Advice includes ISO start and end times, the site time zone,
  estimated savings against an average remaining moment, assumed cycle energy, and whether
  expected solar surplus contributed. Missing or fixed-backup prices suppress advice.
- `GET /api/car/plan` includes `journey.simulation`, a version, the charging efficiency,
  `assumed_w` and `personal` when charge advice is available. The personal estimate is
  confined to the simulation and frozen comparison. It requires declared Tibber Smart
  Charging and a fresh connected charger. The current charger and wiring limits always
  cap the estimate. The schedule, control loop and reminders keep their original inputs. The optional window fields `pv_w`, `house_w`
  and `battery_w` describe average generation and demand during that window, in watts.
  Unknown PV and uncertain home battery demand are null. Display unknown grid flow if
  any required input is missing.
- `GET /api/car/plan?sun_pct=50&away=2026-06-18,2026-06-19` returns only `{version, option}`.
  Use 0, 50, 100 or 125 percent of the original PV forecast. The optional comma-separated
  list excludes 08:00–18:00 in the home time zone on up to eight dates. A request with
  only dates assumes 100 percent. A client must match the version to the current journey
  before displaying the result. Unavailable advice returns 409 and invalid parameters
  return 422. Clients seeing `journey.earlier_supported` can add `earlier=60` or `earlier=120`
  to move the preview departure one or two hours earlier, also without a solar change.
  Zero keeps the original time. A departure already in the past returns 409.
  Simulations leave the schedule, trial evidence and reminders unchanged.
- With declared Tibber Smart Charging, operators get `parallel.profile` and up to 64
  departures. Readers retain four departures. Only the latest four include detailed
  timelines and, for operators, available receipts. The archive can include legacy or
  unmatched installations. Filter on `matched` and `0 <= age_days < days` for rolling
  periods of 7, 14 or 28 days. The local installation fingerprint is never sent. The
  optional `assumptions` on a departure describe the original simulation before charging.
- The profile uses a rolling 28-day window. Completed charger sessions are counted
  separately from verified departures. Learning requires five comparable departures
  from the same vehicle and installation, each with a confirmed goal, at least ten
  percentage points gained, no active charging after the last battery reading, estimated
  efficiency within 70–100%, and at least three active intervals totalling ten minutes.
  Efficiency is weighted by energy. Typical power is the median of time-weighted
  session medians above 150 W. Ten comparable departures plus a usable profile enable
  review only. Neither threshold authorizes control or implies savings.
- Before a downgrade, back up trial data with the local store. Older servers using
  strict record validation can discard newer checkpoints and comparison fields.
- `GET /api/car/next-trip?ready_by=…&min_pct=…` previews a single departure with the existing
  advisory planner. `PUT /api/car/next-trip` saves the same fields after a new feasibility
  check. `DELETE` restores the weekly schedule. Writes require OPERATE. The departure must
  be in the next seven days, include a time zone and use a recent car charge estimate. It
  replaces the weekly departure for its local date and expires at departure. The charger
  remains under the resident's control.
- On EMS Web, Manage → Profile can show an address-only QR code. The iPhone app uses the
  address to prefill sign-in. Credentials and permissions still come from the normal login.
- `POST /api/push/devices` accepts explicit `alerts` and `tips` booleans. Existing clients
  may omit both. Weekly APNs delivery needs explicit tips opt-in. `POST /api/push/test` accepts
  an optional UUID as `test_id`. The app confirms receipt only after observing that ID in an
  incoming notification callback.

## EMS `GET /api/status` — live writing (display only, #314)

Optional fields on `StatusResponse` (`ems/web/models.py`). Older clients, including the iOS app, ignore unknown keys. Existing `dry_run`, `dry_run_cause` and `dry_run_reason` stay.

| Field | Type | Meaning |
| --- | --- | --- |
| `live_writing` | bool, optional | `true` only when EMS is controlling and current price, battery-capability, data-quality and reachability checks pass. |
| `live_writing_state` | `"yes"` \| `"no"` \| `"starting"`, optional | `starting` = startup grace (about 1–2 min), not Watch-only. `no` = a dry-run floor or any uncertainty. `yes` = controlling and not dry-run. |

These fields do **not** arm writes. Watch-only (`config.yaml`, Settings, `control.operational`) still wins; missing prices or an unknown capability report still leave the battery on its own AUTO mode.

## EMS `GET /api/opportunities` — ranked savings opportunities (UX review)

Read-only (VIEW tier). Response: `{window_days, simulation: true, items[], tried[], note?}`.
`items` are ranked: `kind: "check"` first (e.g. `export_model_unconfirmed`, `annual_eur: null`),
then `kind: "setting"` by `annual_eur` (linear per-year extrapolation of `delta_eur` over
`days_used`, rounded to €5). A setting item carries `overrides`, `current`, `delta_eur`,
`days_used`, `confidence` (`ok` | `low` < 7 days) and `trade_off` (`forecast_risk` | `buys_more` |
null). `tried` lists every replayed candidate incl. those without a gain. `note: "no_history"`
when no history store is configured. Cached in-process per (local day, relevant settings) for 6 h.

`GET /api/finance` totals also carry `baseline_cost_eur` (same home without a battery, same priced
slots) — `baseline − saved = grid_cost + battery_cost` (the Insights bill waterfall).
Days carry `tax_refund_eur` only when `prices.battery_tax_refund` is on: the estimated energy tax on
grid power the battery fed back (from 2027). `grid_cost = import_cost − export_credit − tax_refund`.

## Roles: admin configures, user uses (security review S1)

Two roles matter for writes. **admin** may do everything, including all configuration. **user**
may only use the app: dashboard, insights, car, chat and overrides. Nothing behind the Manage tab.

- `POST /api/settings` stays OPERATE at the gate, but below ADMIN (a `user` session, or any
  `operate`-scoped access token, also an admin's) the handler only accepts the fixed keys in
  `ems/web/authz.py` `USER_SETTINGS_KEYS`: `strategy.mode`, `strategy.summer_grid_topup`,
  `away.start`, `away.end`, `away.pause_car_advice`, `heating.done`,
  `control.hold_battery_when_car_charging`, `control.car_charging_battery_mode`,
  `control.car_discharge_w`, `ev.car_id`, `ev.battery_kwh`, `ev.schedule`. The safe direction
  of the floors (`control.dry_run: true`, `control.operational: false`) stays open too. Any other
  key refuses the whole payload with **403** `{"detail": "admin_only", "keys": [...]}` (go-live
  keys answer `go_live_admin_only`). Checked before validation.
- ADMIN for every method: `POST /api/consumers/ha/test-connection`, `POST /api/consumers/ha/disconnect`,
  `POST /api/trading/test-battery`, `POST /api/trading/dry-run-reviewed` (plus the existing
  `/api/setup/*`, `/api/users`, `/api/invites`, `/api/remote`, `/api/export/package`, `/api/system/restart`).
- `GET /api/settings` stays VIEW: secrets are never returned (masked to `""` with a `<key>.__set` flag).
- Legacy shared-token installs (no user accounts) keep their single-owner behaviour.
- Web: a signed-in non-admin has no Manage tab; the gear opens their own Profile (language, phone
  pairing, own access tokens). iOS: installation settings are read-only for a `user`.

### Home layout

- `GET /api/settings/house` (local VIEW) returns a proposed or saved `layout`, `draft` flag,
  confirmed `active` layout and `since`, `revision`, `editable`, meter labels, timestamped
  power in W, and a report of issues, residuals, total and any suggested move.
- `POST /api/settings/house` (local admin, legacy owner) accepts
  `{action, revision, layout}`. Actions are `preview`, `draft`, `discard` and `activate`.
  Preview is read-only. Activation validates again, retains the previous layout, clears the draft
  and updates the whole-home preference for a single charger. A stale revision gives 409, an
  invalid tree or incomplete activation gives 422. Signed LAN devices have read access only.
  Neither route is available over the relay.

## EMS Trading portal (`GET /api/trading`, #339 / F-30)

| Route | Tier | Notes |
| --- | --- | --- |
| `GET /api/trading` | VIEW | Snapshot: floors, T-vs-Z evaluation, `steps` (advice / dry_run / arm), `dry_run_reviewed_at`, `arm_allowed`, `arm_block_reason`. |
| `POST /api/trading/dry-run-reviewed` | ADMIN | Records `trading.dry_run_reviewed_at` (ISO UTC) + audit; does not arm. |
| `POST /api/settings` with `control.dry_run: false` or `control.operational: true` (go live) | OPERATE + **admin session** | Only on a lift (Watch only ON→OFF / control OFF→ON). **403** `go_live_admin_only` unless an admin password session (no access tokens; legacy no-identity installs are not role-checked). **409** `go_live_not_ready` with `go_live` (the checklist below) unless every check passes. Whole payload refused. The safer direction is never gated. Audited as `event: go_live`. |
| `GET /api/control/go-live` | VIEW | Go-live checklist: `{ready, checks:[{id, ok, detail}], blocking, watched_hours, min_watch_hours, recommended_watch_days, host_locked}`. Check ids: `host_unlocked`, `live_devices`, `live_prices`, `battery_reachable`, `data_ok`, `watched_long_enough`. Evaluated on what this process runs, not on saved-but-not-restarted Settings. Not on the remote allowlist. |
| `POST /api/settings` with `control.allow_export_discharge: true` | ADMIN (settings key) | **409** on false→true when Watch-only/dry-run floors block or stap 2 is missing (`Ontbreekt: stap 2 — bekijk de dry-run`). **422** if the client sends `trading.dry_run_reviewed_at`. Disarm (true→false) is never gated. |

## EMS planner advice (read-only, never applied)

- `GET /api/advisor/optimizer` → `{automatic:false, applied:false, available, comparison:{rule_based, optimizer, optimizer_saves_eur, terminal_value_eur_per_kwh, window_slots}, optimizer_plan[], rule_based_plan[]}`. Both plans priced with one continuous model over the optimiser's horizon; end-of-window stored energy valued at the terminal price (`adjusted_eur`). The rule-based side is the **applied** plan (`current_plan`, recovery included — no rebuild, no control-state side effects); the answer is memoised for 60 s. `EXPORT_FOR_PROFIT` is priced as AUTO, so on a trading day the saving is overstated. `GET /api/advisor/battery-economics` adds `basis_note`: RTE is measured on `battery_power_w` and reads high if that is DC-side.
- `GET /api/advisor/battery-economics?purchase_eur=&warranty_cycles=&end_of_life_pct=70&calendar_life_years=&cycles_per_year=` → configured vs measured round-trip efficiency (last 14 days of `raw_samples`; `rte:null` + reason when the window cannot support it) and an optional wear-cost suggestion. Never writes settings.

## Home Assistant (the EMS talks to HA) — planned, not yet implemented

> **[#182](https://github.com/jeroenniesen/EnergyManagementSystem/issues/182) / B-26 reconcile:** none of this section is on the **live control path** today. `ems/sources/ha.py` exists as a **read-only skeleton** (unit-tested) but is **not wired** into `sense` / `connection.py` / config / startup validation. There is no `entity_map` in the shipped `config.yaml`, no MQTT publisher (`paho-mqtt` isn't a dependency; no `ems/publish/`), and Home Assistant is **not required** to run the EMS — every device below is read/written **directly** (see the Indevolt and HomeWizard sections above, and `../SPEC.md` §5.2). This section describes the **target** integration: [B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107).

- WebSocket `ws://<host>:8123/api/websocket` (auth → `subscribe_entities` / `call_service`) — preferred for live state, for calling the `indevolt.charge`/`discharge` **services**, and for setting the Indevolt **entities** (energy-mode select, standby button, discharge-limit number, grid-charge switch). REST as fallback. *(Write-via-HA is separately out of scope for the read skeleton — one battery writer remains `ems/sources/battery.py`.)*
- **Entity mapping *(planned)*:** pin role→entity ids in config `entity_map` (don't rely only on discovery names); validate they exist with sane `state_class`/units at startup (`../SPEC.md` §5.2, §11.5). **Not present today.**
- EMS → HA entities via **MQTT discovery** (`homeassistant/<component>/<object_id>/config`, with `unique_id` + `device`) — **planned, not implemented**. **Retain** discovery **config** topics (survive restarts); retain slow state (mode/strategy/reason), don't retain fast telemetry. Do **not** use `POST /api/states` for durable entities (transient, lost on restart).

---

## EMS web API — onboarding setup writes (#291)

- **`POST /api/setup/settings`** — allowlisted settings for the setup wizard only (not a replacement for `POST /api/settings`). Body: JSON `{ "setting.key": value, … }`. Allowed keys: prefixes `battery.*`, `meters.*`, `prices.*`, `site.*`, `ev.*`, plus `connection.use_live_devices`. Device IP fields (`battery.indevolt_ip`, `battery.indevolt_ips_extra` entries, `meters.p1_ip`, `meters.solar_ip`, `meters.car_ip`) must be **RFC1918 private IPv4** literals (no hostnames, no public IPs, no empty disconnect; an empty `battery.indevolt_ips_extra` means one tower). Response `200`: `{ "values": {…}, "restart_required": bool }` (same shape as settings save; secrets masked). Errors `422` with `errors` per key. **Auth tier: ADMIN** (interactive session or admin role); also listed in `OPERATE_PATHS` for the legacy shared-token write gate. Never accepts `control.*`, `web.*`, or keys outside the allowlist.
- **`GET /api/setup/checklist`** — read-only onboarding checklist. Besides `items`/`headline`/`readiness` it returns `complete` (battery, P1, prices and location all `Werkt`; the optional `ev` item and the control-only items never count), `first_open_step` (first required key that is not green, or `null`) and `forecast_tomorrow_kwh` (P50 kWh for tomorrow from a real forecast fetched < 24 h ago, else `null`). Login required.
- **`POST /api/setup/discover`** — finds supported devices on the LAN for the wizard. No body. Sweeps at most two private /24 networks (the /24 of any device IP already saved, then this host's) and returns `{ "devices": [{ "kind": "battery"|"p1"|"kwh", "ip", "brand", "model", "detail" }], "subnets": [...], "duration_ms": n }`. Read-only: HomeWizard `GET http://<ip>/api` (port 80) and Indevolt `GetData` keys 142/606 (port 8080); writes no settings. `?house=true` adds chargers and `used` (EMS reads from this address already); `?plugs=true` adds smart plugs. `409` while a scan is running. **Auth tier: ADMIN, interactive session only.** With `?plugs=true` the list also has `plug` and `ha`. For `ha`, `detail` is the address EMS derived from the mDNS address and port (of the URL the hub announces only the scheme counts).

## EMS `/api/remote` — remote access through the EMS relay (#501)

ADMIN and interactive session only (no access tokens); never reachable through the relay
itself. Details and the security model: [`remote-access.md`](remote-access.md).

- `GET /api/remote` → `{enrolled, enabled, relay, mini_id, url, enrolled_at, tunnel:{state,
  detail, since, connected_since, caddy_error}, certificate:{not_after, issuer, spki_sha256} |
  null, pins:{primary, backup}, pin_ok}`. `tunnel.state`: `off`, `starting`, `connecting`,
  `connected`, `error`, `clock_wrong` (the Mini's clock is more than 4 minutes off), `revoked`.
  No secrets.
- `POST /api/remote/enroll` `{code}` — the 26-character invite code (dashes and spaces ignored).
  Errors as `detail`: `invalid_code` 400, `already_enrolled` 409, `rate_limited` 429,
  `unavailable` 503, `unreachable` / `bad_response` 502.
- `POST /api/remote/enabled` `{enabled: bool}` — `not_enrolled` 409.
- `DELETE /api/remote` — forget the enrolment locally; the TLS keys (pins) stay.
- 404 on installs without remote support (`EMS_REMOTE_PORT=off`).

**Paired phones (#503)**, contract in [`remote-pairing.md`](remote-pairing.md):

- `POST /api/remote/pairing` (any user, password session) → `{code, expires_at, remote_url,
  pins}`; a one-time code for the QR, 10 minutes, minted for the caller (the phone becomes theirs).
  `not_enrolled` 409.
- `GET /api/remote/phones` (any user, password session) → `{available, devices:[…]}`: the caller's
  own phones; `DELETE /api/remote/phones/{id}` → 204, or 404 when it is not the caller's.
- `POST /api/remote/devices` (**no auth**, LAN only) `{code, name, public_key}` → 201
  `{device_id, token, remote_url, relay_url, pins, expires_at, idle_days}`. Errors as `detail`:
  `invalid_request` 400, `invalid_code` 403 (unknown, used and expired look the same),
  `too_many_devices` 409, `rate_limited` 429. 404 when the Mini is not enrolled.
- `GET /api/remote/devices` (admin session) → every user's phones `{devices:[{id, name, username, created_at,
  last_used_at, expires_at, expired}]}`; `DELETE /api/remote/devices/{id}` → 204 / 404.
- `POST /api/remote/devices/self/renew` → `{expires_at}`, `DELETE /api/remote/devices/self` →
  204: a phone acting on itself, signed device token only (403 otherwise), LAN only.
- `POST /api/remote/devices/self/push` `{apns_token, env, topic, push_key, alerts?, tips?}` → 204 (#502): register
  this phone for end-to-end encrypted push through the relay; the signature covers the JSON body
  (≤ 2 KiB, 413 above). `invalid_request` 400, `relay_unavailable` 409 (not enrolled, or the
  relay refused; retry later). `DELETE` (no body) → 204 stops it.
  `POST /api/remote/devices/self/push/test` (signed, no body) → 200 `{sent: true}`: one encrypted
  test push to this phone via the relay; 409 `not_registered`, 404 `not_enrolled`, 429, 502. Contract:
  [`relay-push.md`](relay-push.md).
- A **device token** is sent as `Authorization: Bearer <token>` plus
  `X-EMS-Signature: v1 ts=…, nonce=…, sig=…`; VIEW tier, no request body (except the push
  registration above). Refusals are 401 with
  `detail` `device_revoked`, `device_expired` or `bad_signature` (+ `server_time`).

## EMS `PATCH /api/auth/me/preferences` — personal UI language (SPEC §9.1)

Body `{"language": "nl" | "en" | null}` → `{"ok": true, "language": …}`. VIEW tier (a reader may set their own
language); applies only to the calling user. `null` clears the choice (the UI then follows the browser). The saved
value is reported back as `user.language` on `GET /api/auth` and `language` on `GET /api/auth/me`. `422` for an
unsupported language or a body without `language`.

## Supplier presets (homeowner review gap 7)

`GET /api/suppliers` (read-only): the dynamic-contract supplier presets (`suppliers[]` with
`id`, `name`/`name_en`, `price_source` `tibber`|`dayahead`, `markup_eur_per_kwh`,
`export_fee_eur_per_kwh`, `battery_tax_refund` true|false|null, `note_nl`/`note_en`),
`last_checked`, `origin` (`relay` | `bundled`) and `current` (the chosen supplier, markup, export
fee, refund flag, `price_source`, `live_provider`). The choice itself is written with
`POST /api/settings` (`prices.supplier`, `prices.supplier_markup_eur_per_kwh`, …; restart applies).
Relay: `GET /v1/supplier-presets` (public, cacheable for an hour).

## Tibber home details

`GET /api/tibber/home` (read-only): what the household's Tibber account knows about the house,
used as suggestions in Setup (location) and Settings (main fuse). Returns `available`, `error`
(`no_token` | `no_home` | `unavailable` | null) and `home` with `time_zone`, `main_fuse_a`,
`fuse_suggestions` (presets matching the amperage; phases are unknown), `latitude`/`longitude`,
`grid_company`, `estimated_annual_kwh`, `subscription_status`, `subscription_valid_to` and
`price_split_today` (today's mean `total`/`energy`/`tax` in €/kWh, observation only: the planner
does not use it). Separate query from the price path, cached 6 h, never writes settings.

`GET /api/tibber/bill?period=day|week|month|year&date=YYYY-MM-DD` (read-only, also on the remote
allowlist): what Tibber billed for the report window. Returns `period`, `label`, `partial`,
`available`, `error` (`no_token` | `unavailable` | null) and, when available, `days_in_window`,
`days_with_data`, `through` (last billed day), `import_kwh`, `cost_eur` (incl. VAT, no fixed
fees), `export_kwh`, `profit_eur`, `net_eur` (cost − profit) and `days[]`. Tibber's data runs
about a day behind; today is never asked. Days are cached in the cache store (final days for a
year, recent or missing ones for 6 h), per Tibber account and home; a window is fetched in runs
of at most 30 days. Days more than three years back are never asked, and after a failed fetch
Tibber is left alone for 5 minutes (the token is shared with the price fetch).


### Charge target preview and monitoring

A GET to `/api/override/must-charge?target_soc=50&deadline=16:00` estimates a timed request without saving it. The optional preview includes estimated first charge, completion, projected percentage, and the reason for a limit or pause. Suggested percentages and later deadlines are independently checked against the planner. Clients must still submit a POST to change the goal.

For timed requests, the optional POST booleans notify_risk (default true) and notify_success (default false) govern this shared goal. Existing device preferences and quiet hours still apply. The notification keys are charge_goal_risk and charge_goal_reached. A recovered delay alone does not trigger a push.

The battery plan graph adds optional goal_progress. Its original, actual and forecast arrays use timestamped percentages. Events describe changes in state, estimated completion and observed charging power. The last result stays visible for 24 hours unless replaced or cleared. Only a fresh measurement at or within two minutes after the deadline can confirm reached or missed. Without one, the result is unknown. All times are offset-aware. Watch-only mode never steers or sends goal notifications.

## Where the energy goes

- `GET /api/energy-distribution?period=day&date=YYYY-MM-DD` returns recorded energy from source to use (`solar_to_home`, `grid_to_car` and so on). Period accepts `day` (default), `week` (the local week from Monday that holds the date) and `now`. Day and week are in kWh. `now` ignores the date and gives the newest recorded sample of at most seven minutes old in watts, with `home`, `car` and `at`. The answer carries `period` and `unit`. An older server ignores `period` and answers with the day without these two fields. `has_data` is false when nothing usable was recorded. No device is contacted.

## Smart plugs

- `GET /api/plugs?period=day&date=YYYY-MM-DD` returns the recorded household breakdown. Period accepts now (W), day, week, month and year (kWh). The optional date selects a local calendar period. A null value means unknown. The response includes devices, house, other, conflict, editable, parents and kinds. A remote read cannot enrol a plug.
- `POST /api/settings/house` with `{"action":"device_check","kind":"p1"|"kwh","ip"}` reads one HomeWizard meter without saving: `{source, model, watts, used}`. `used` is `house`, `solar`, `car` or empty. Local administrator on a live installation, or an interactive admin session during first setup. `422 meter_unavailable` when it does not answer.
- `GET /api/settings/house` has `draft_auto`: only the add-device route (`auto: true` in the pair request) added devices to the draft, so the add-device route may activate it. `activate` reads the meters again when the shared sample is older than five seconds.
- `POST /api/settings/plugs` `discover` returns `room` per option. A rejected Home Assistant token gives 409 `access_denied`.
- `GET /api/alerts?fresh=true` first reads the meters and battery again, at most once every five seconds.
- `POST /api/settings/plugs` requires local administrator access on a live installation. Discover with action `discover` and platform `shelly`, `homewizard`, `matter` or `ha`. Pass the opaque option id and platform to `check`. When the answer has `confirm`, repeat after the button press. When it has `password`, repeat with `password`. When it has `options`, the device has several outlets: continue with one of those ids. Use `save` with that id, platform, name, kind and optional room, parent, `purpose` (`appliance`, `car` or `solar`) and `switching`. Offers expire after ten minutes. Use the resulting device id for `edit` and `remove`. `remove` deletes local readings unless `keep_history` is true. `relink` with an option id and `target` gives an existing device new access or another plug and keeps its history. `restart_required` means EMS calculates with this plug and counts the new one after a restart. The API accepts no network address and never returns a credential. For platform `ha`, options list outlets first; `other` marks a sensor that is probably not an outlet and `detail` gives its room and model. `old` marks power that is not recent. `check` adds `since` when the power is an older reading. Each option carries the `ip` it answered on when known, to match it with a discovered device. Code `in_role` (409) means EMS calculates with the plug.
- `POST /api/settings/plugs/command` runs one `action` (`turn_on`, `turn_off`, `identify`) or changes one `setting` with a `value`, for one device `id`. Local administrator only, never through the relay. With `allow: true` a `turn_on` or `turn_off` also gives the permission to switch this plug from now on. In `/api/devices` a plug has a `guard` (`direct`, `ask` or `locked`) and each action has `ask`: whether a screen should ask first. Codes: `switching_off` (403, not allowed for this plug; also for the settings `power_on_state` and `switch_lock`), `confirm_required` (409, repeat with `confirm`), `access_denied` (409, link again), `unsupported`, `locked` and `device_refused` (422).

## Devices and roles

- `GET /api/devices` lists every device with its entities, parts, settings and actions, from readings EMS already holds. It never contacts a device and contains no address, serial number, Wi-Fi name or credential. An entity has key, name (nl, en), unit, `extra`, value, text, estimated, state (`fresh`, `stale`, `missing`) and at. A missing value is null, never zero. A charger with its own meter is one device with that meter in `parts`. Extra energy meters have kind `meter` and `measures` (empty, `pump`, `boiler`, `other`). `alerts` says which messages are on: `offline`, and `done` for a washer, dryer, washer-dryer or dishwasher. A plug adds `appliance`, `parent` and `platform`. `manage` says whether this session may use the endpoint below.
- `POST /api/settings/devices` changes one thing of one device and needs an administrator. Body `{id, action}` plus: `label` (`name`, `room`, not for plugs), `alert` (`alert`: `offline` or `done`, `on`), `measures`, `replace` (`ip` of the new energy meter) `guard` (`guard`: `direct`, `ask` or `locked`, plugs only) or `remove` (extra energy meters only). Names and rooms are written to the home layout. `404 missing`, `409 in_use` (the charger depends on this meter), `409 already_used`, `409 changed_elsewhere`, `422 unsupported`, `422 meter_unavailable`. It never writes to a device.
- `GET /api/roles` shows which devices answer for solar and car charging, and the evidence of the comparison between the current route and the device roles. `/api/diagnostics` has the same under `device_roles`.
- `POST /api/settings/roles` with `leading`, `solar`, `ev` and `confirm` needs an administrator signed in with a password at home. `not_proven` (409) until the comparison has passed. `restart_first` (409) when a device address was changed since the start. Another device needs `confirm` and puts EMS back in Watch only. A choice applies after a restart.
