# Configuration reference

> Companion to `../SPEC.md` §9. The spec shows a *sample* `config.yaml`; this is the **per-key reference** (type, range, default, effect). `config.yaml` holds read-only **defaults**; UI-editable keys are overlaid from the runtime settings store in `/data` (**effective = defaults + runtime**). Secrets typed in the Settings UI are **stored in that SQLite settings store, encrypted at rest** (#231 — key in `<db dir>/secrets/settings.key` or the `EMS_SECRET_KEY` env var, never in the DB or its backups; API responses mask them). First-boot bootstrap is env vars (e.g. `TIBBER_TOKEN`, `EMS_WEB_TOKEN`) or a plain-string `web.auth_token` in yaml — there is **no** `!secret` yaml tag. Never commit secrets or log them in plaintext. For **yaml vs store-key vs apply (hot / restart / boot-only)** on control/planner keys, see `operator-runbook.md` → **Config authority** (#178).

Legend: **UI** = also editable from the web UI (overlays the file). **CONFIRM** = needs M0/M1 hardware validation.

## `site`
| Key | Type | Default | Effect |
|---|---|---|---|
| `latitude` / `longitude` | float | 52.1 / 5.1 | forecast location + sunrise/sunset. **UI** (map pin) |
| `timezone` | IANA tz | Europe/Amsterdam | slot alignment, DST. **UI** (or `timezonefinder`) |

## `battery`
| Key | Type | Range/Default | Effect |
|---|---|---|---|
| `model` | str | `solidflex_2000` | informational |
| `usable_kwh` | float | 9.7 · **CONFIRM** | energy budget for planning |
| `max_charge_w` / `max_discharge_w` | int W | 2,400 per tower (4,000 legacy two-tower default) | charge-time sizing; discharge cap |
| `min_reserve_soc` | % | 10 | never discharge below; settings floor **5%** (= Indevolt `min_target_soc`, #245) |
| `round_trip_efficiency` | 0–1 | 0.90 | arbitrage economics + SoC projection |
| `min_mode_dwell_seconds` | int | 600 | min time in a mode (anti-flap) |
| `allow_export_discharge` | bool | false | **Master arming for `EXPORT_FOR_PROFIT` only** (§7.1/§8.3a). When false, never force-discharge for trading/export. Does **not** change `DISCHARGE_FOR_LOAD` → `AUTO`. Live writes still need yaml/`dev.mode` dry-run floor + Watch only OFF + operational ON. **UI** (Trading page confirm-to-arm; omitted from Manage → Control advanced) |
| `manual_override_policy` | enum | `respect`\|`reassert` = respect | how to treat out-of-EMS changes |
| `manual_override_respect_minutes` | int | 120 | how long to respect a manual change |
| `takeover_policy` | enum | `stand_down`\|`override` = stand_down | if battery already in a vendor schedule |
| `startup_grace_seconds` | int | 120 | observe-only after boot until HA entities settle |
| `soc_max_jump_pct_per_5min` | % | 20 | plausibility: reject larger SoC jumps |

## `solar`
| Key | Type | Default | Effect |
|---|---|---|---|
| `kwp` | float | 3.0 | forecast scaling |
| `tilt` / `azimuth` | deg | 35 / 0 (0=south) · **CONFIRM** | forecast geometry. **UI** |
| `forecast_provider` | enum | `forecast_solar` (registry also lists `solcast`, `mock`; `mock` live-gated #242) | primary forecast |
| `forecast_fallback` | enum | forecast_solar | used when primary stale/down (rate-limited ~12/hr) |
| `forecast_refresh_owner` | enum | `ems`\|`ha` = ems | single owner of the Solcast budget |
| `solcast_daily_call_budget` | int | 10 | hard ledger cap/day |
| `solcast_refresh_times` | list[HH:MM] | 7 daylight slots | when EMS refreshes (within budget) |
| `forecast_correction_bounds` | [lo,hi] | [0.7, 1.3] | clamp rolling forecast/actual factor |
| `use_percentiles` | map | {expected: p50, *_commit: p10} | P50 expected, P10 for commitments |

## `prices`
| Key | Type | Default | Effect |
|---|---|---|---|
| `provider` | enum | `tibber`\|`energyzero` = tibber | price source |
| `tibber_token` | secret | (Settings / `TIBBER_TOKEN`) | GraphQL auth — Settings store or env bootstrap |
| `resolution` | enum | quarter_hourly | planner granularity (auto-expands hourly→4×15min) |
| `cache_immutable_slots` | bool | true | never re-fetch past slots |
| `tomorrow_required_by` | HH:MM | 15:00 | after this, missing tomorrow ⇒ stale |
| `grid_fees.price_includes_all_fees` | bool | false · **CONFIRM** | provider total already includes import fees (legacy alias: `grid_fees.tibber_total_includes_all`, one release) |
| `grid_fees.import_fee_eur_per_kwh` | €/kWh | 0.0 | added to import price when the provider total excludes it |
| `grid_fees.export_fee_eur_per_kwh` | €/kWh | 0.0 | deducted from export value in reporting/planning diagnostics |
| `export_price_model` | enum | `spot_minus_tax`\|`net_metering`\|`fixed` = **spot_minus_tax** | how each exported kWh is valued (`economics.export_value`, §8.3/§8.3a): `spot_minus_tax`=default 2027-ready (may go negative, unclamped); `net_metering`=full price (today's saldering); `fixed`=flat feed-in. **UI** |
| `export_model_confirmed` | bool | false | true after the household confirms saldering vs 2027-ready export via the banner or export-model save (#341 / F-11). **UI** (banner only; not a Manage field) |
| `energy_tax_eur_per_kwh` | €/kWh | 0.13 | subtracted from spot when export = `spot_minus_tax`. **UI** |
| `fixed_feed_in_eur_per_kwh` | €/kWh | 0.01 | flat export value when export = `fixed`. **UI** |
| `export_tariff_eur_per_kwh` | €/kWh | 0.0 | (legacy) flat export value; superseded by `export_price_model` |

## `arbitrage`
| Key | Type | Default | Effect |
|---|---|---|---|
| `degradation_cost_eur_per_kwh` | €/kWh | 0.05 | wear allowance in profitability test |
| `risk_margin_eur_per_kwh` | €/kWh | 0.02 | safety margin in profitability test |
| `arbitrage_min_spread_eur` | €/kWh | 0.12 | coarse floor (not the only test) |
| `daily_min_savings_eur` | € | 0.20 | below ⇒ drop uneconomic load-arb grid charge; trading skips path T and **keeps seasonal Z** (no whole-day AUTO wipe) |
| `max_cycles_per_day` | float | 1.5 | equivalent full cycles — **shared** by load-arbitrage + trading |
| `max_cycles_per_month` | float | 30 | monthly cycle budget |
| `min_grid_charge_kwh` | kWh | 0.5 | don't schedule tiny grid charges |
| `max_daily_grid_charge_kwh` | kWh | 12 | hard cap on grid energy bought/day. **Enforced** by runtime `planner.max_daily_grid_charge_kwh` (Settings → Strategy, slider 1–40, not Advanced). See `planner` below (#317) |

## `consumption`
| Key | Type | Default | Effect |
|---|---|---|---|
| `source` | enum | `learned`\|`fixed` = learned | baseline source |
| `learning_window_days` | int | 14 | rolling average window |
| `cold_start_w` | int W | 500 | per-hour load until enough history |
| `exclude_ev_from_baseline` | bool | true | subtract car meter only while charging |
| `ev_charging_threshold_w` | int W | 200 | above ⇒ "car is charging" |

## `ev` (v1: charging **advice** only — visual/advisory, see `SPEC.md §16` + `docs/v2-ev-control.md`)
| Key | Type | Default | Effect |
|---|---|---|---|
| `advice_enabled` | bool | false | master switch for the Car card/panel (web + iOS) and the Settings "Car" group. **UI** |
| `car_id` | str (slug) | "" | picked car (`ems/cars.py`); "" = custom, user enters capacity/charger power directly. **UI** |
| `battery_kwh` | kWh | 57.5 | usable car battery capacity; autofilled by the car picker, overridable. **UI** |
| `charge_efficiency` | 0–1 | 0.90 | AC→battery charging efficiency `η_c`, used by the SoC estimate and the planner. **UI** (advanced) |
| `charger_kw` | kW | 11.0 | home wallbox power; effective charge rate is `min(charger_kw, car.max_ac_kw)`. **UI** |
| `schedule` | JSON (per-day) | all days off, 80%/07:30 | the weekly minimum-charge schedule (`enabled`/`min_pct`/`ready_by` per day-of-week), edited via the schedule editor; parsed tolerantly by `ems/ev_schedule.parse_schedule`. **UI** |
| `charge_kwh` | kWh | 20.0 | **legacy** for the deprecated quick-advice endpoint (`GET /api/advisor/ev-charge`). Also the typical size used by winter EV-exogenous **advisory** reasons (#181 / W-B1) when `day_hint` or today's schedule day is on. Not read by `GET /api/car/plan`. |
| `departure_time` | HH:MM | 07:30 | **legacy** (B-85 / [`legacy-retirement.md`](./legacy-retirement.md)) — a single daily departure time. Superseded by `schedule`'s per-day `ready_by`; used by the deprecated quick-advice endpoint only (`GET /api/advisor/ev-charge`). Not read by `GET /api/car/plan`. |
| `day_hint` | bool | false | Manual "EV day" for winter **UI / slot reasons** (#181 / W-B1). When on, surfaces ~`charge_kwh` as `EV load expected ~X kWh` — does **not** raise house-battery `n_charge` / `target_soc`. **Advice only — no charger writes.** Does not unblock B-17 / #105. **UI** |
| `expected_day_kwh` | kWh | 0 | Optional manual override for today's expected car import. When > 0, wins over day hint / schedule / history for winter EV advisory (#181 / W-B1). 0 = auto. Advanced. **UI** |

The car's SoC itself is **not** a config key — it's a runtime-store anchor (%, timestamp) set via `POST /api/car/soc` and estimated forward from measured charging (`ems/ev_session.py`); see `SPEC.md §16`.

**#181 / W-B1 note:** winter EV exogenous is a UI/reason bridge toward B-17 — historical same-weekday `daily_energy.ev_kwh` (only when the schedule is default all-off), schedule day-type (configured schedule owns off-days), or the hints above. It never commands a charger and never inflates house-battery buy sizing.

## `strategy`
| Key | Type | Default | Effect |
|---|---|---|---|
| `mode` | enum | auto | auto/summer/winter (seasonal). Trading is a separate opt-in overlay (`planner.trading_enabled`, §7.3/§8.3a) — **not** a fourth `strategy.mode` value in v1. **UI** |
| `summer_months` | list[int] | [4..9] | calendar coarse override |
| `summer_solar_threshold_kwh` | kWh | 12 · **CALIBRATE** | rolling forecast to count as summer |
| `strategy_switch_hysteresis_days` | int | 3 | consecutive days the signal must lean the other way before `auto` switches season (0 = instant); runtime key `strategy.hysteresis_days`. Damps shoulder-month flip-flop (§8.4/B-15); fresh state = today's instantaneous pick; KV-persisted, restart-safe. **UI** |
| `strategy_switch_band_kwh` | kWh | 2.0 | hysteresis band around threshold |
| `night_reserve_kwh` | kWh | 2.0 | extra reserve on overnight need. **UI** |
| `avoid_precharge_before_solar` | bool | true | skip pre-dawn grid charge before strong solar |
| `negative_price_soak` | bool | false | negative-price policy (replaces `midday_negative_price_action`); runtime key `planner.negative_price_soak`, see `planner` below |
| `target_soc_ceiling` | map | {summer: 95, winter: 90} | don't charge above unless needed (cell life) |
| `hold_reserve_blocks_solar_charge` | bool | false | HOLD_RESERVE: false = solar may still charge |
| `borderline_day_policy` | enum | `solar_first`\|`price_first` = solar_first | wait for solar vs buy cheap on borderline days |
| `reserve_policy` | enum | `economy`\|`comfort` = economy | bias toward cost vs more morning battery |

## `control`
| Key | Type | Default | Effect |
|---|---|---|---|
| `cycle_seconds` | int | 300 | sense→decide loop period |
| `max_mode_switches_per_day` | int | 10 | routine planner mode writes/day (persisted `switches_today`, per local date) |
| `max_commitment_switches_per_day` | int | 6 | committed `GRID_CHARGE_TO_TARGET` writes/day (persisted `commitment_switches_today`, separate budget — #309 / F-01). Bounds 2–12. Default 6 is a buffer beside peak-hold anti-flap + commitment re-entry confirmation (EMS-38 / #443). Runtime key `control.max_commitment_switches_per_day`. **UI** (Control & safety, live) |
| `commitment_reserve` | int | 3 | **deprecated** — no behaviour (#309); kept for old settings load, hidden from Manage. Use `max_commitment_switches_per_day`. Runtime key `control.commitment_reserve`. |
| `intent_persistence_cycles` | int | 2 | a routine (non-AUTO) mode change must persist this many consecutive cycles before it commands the battery (first observes, rest confirm) so a transient flap wastes no switch; first daily grid-charge, manual overrides, the car-charging safety hold and return-to-AUTO are never delayed; later catch-up CHARGE re-entries use the same confirmation (EMS-38). A stalled open commitment (SoC below target and power-register magnitude at or below 100 W, so the pack has stopped) is not that flap: one resume `CHARGE` goes out, still under min dwell and the commitment cap. A static state with a larger register magnitude is still charging (signed power reads 0 W) and is not resumed. Unknown power does not resume. Also the sustained no-peak release window for peak-hold anti-flap. 1 = legacy (switch immediately). Runtime key `control.intent_persistence_cycles`. **UI** (advanced). Complementary **floor anti-flap (#165)** + **peak-hold anti-flap (EMS-38)**: at/below `min_reserve_soc`, `HOLD_RESERVE`↔`ALLOW_SELF_CONSUMPTION` latches to one safe mode; above the floor, planner HOLD with a later peak arms a latch that remaps ALLOW flaps back to HOLD (fresh ALLOW / fail-safe never remapped) — see `docs/control-model.md` §2. |
| `replan_times` | list[HH:MM] | [13:15, 06:00] | scheduled replans |
| `dry_run` | bool | *(absent)* | **Optional host lock.** Explicit `true` = log decisions, no writes, and **always wins** over Settings `control.dry_run` / `control.operational` (#136). Also forced on when `dev.mode` is `mock`/`replay`. Absent (the starter) or `false` = no host lock. **Runtime twin:** Settings → Watch only (`control.dry_run`, default true, `applies: restart`; seeded on first boot only when this key is present) (#171). Missing store ⇒ watch-only. Turning Watch only off / control on is gated server-side: admin password session + go-live checks (`ems/control/go_live.py`, `GET /api/control/go-live`). |
| `min_replan_interval_seconds` | int | 600 | cap replan churn |
| `soc_deviation_replan_pct` | % | 10 | planned-vs-actual SoC gap that triggers a replan |
| `grid_limit_w` | W | 5750 | main fuse / netlimiet ceiling. A grid-charge plan whose charge power + expected house load exceeds this is rejected `unsafe` (§8.11 / #133). NL sizes @ 230 V: 1×25 A ≈ 5750, 1×35 A ≈ 8050, 3×25 A ≈ 17250, 3×35 A ≈ 24150. `0` disables. Runtime key `control.grid_limit_w`. **UI** (shown when fuse = custom; presets set this automatically) |
| `grid_fuse` | enum | `unset` | User-confirmed main fuse (#197): `unset` \| `1x25` \| `1x35` \| `3x25` \| `3x35` \| `custom`. Default `unset` keeps the conservative 5750 W ceiling without pretending the connection is known — System diagnostics CHECK until chosen. Runtime key `control.grid_fuse`. **UI** |
| `hold_battery_when_car_charging` | bool | true | **reworded master switch** (feat/car-charge-modes) — the on/off for ALL special battery behaviour while the car charges. Off: the planner runs exactly as it would with no car — untouched. On: the battery follows `car_charging_battery_mode` below. **UI** (Car tab, moved out of Settings) |
| `car_charging_battery_mode` | enum | `hold` | `hold` (default, today's guard: idles so it can't feed the car) \| `only_charge` (hold except during planned grid-buy / catch-up windows; never discharges; solar self-consumption charge stays blocked) \| `static_discharge` (fixed `car_discharge_w`; any part above the actual house load deliberately feeds the car) \| `match_home_load` (discharges only the predicted non-EV house load, so the grid — not the battery — keeps feeding the car). Only takes effect while `hold_battery_when_car_charging` is on; see `SPEC.md §4.5`. **UI** (Car tab) |
| `car_discharge_w` | W | 800 | fixed discharge power for `car_charging_battery_mode: static_discharge`, clamped to `[100, max_discharge_w]`; ignored by `hold`, `only_charge`, and `match_home_load`. **UI** (Car tab) |

## `homeassistant` — planned, not yet implemented ([B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107))
| Key | Type | Default | Effect |
|---|---|---|---|
| `base_url` | url | http://homeassistant.local:8123 | HA endpoint |
| `token` | secret | (Settings / `HA_TOKEN`) | long-lived token — planned path; env bootstrap exists today |
| `entity_map` | map | — | role→entity id (pin; validated at startup) |

> None of these keys are read by the shipped control path. `ems/sources/ha.py` is a **read-only skeleton** (not wired into config / `sense` / startup validation). The real `config.yaml` has no `homeassistant:` block. Devices are read/written **directly** (`SPEC §5.2`). Current production: Mac Mini LaunchAgent, no required HA.

## `mqtt` — planned, not yet implemented ([B-18 / #107](https://github.com/jeroenniesen/EnergyManagementSystem/issues/107))
| Key | Type | Default | Effect |
|---|---|---|---|
| `host` | str | localhost | broker (use host IP on compose) |
| `topic_prefix` | str | ems | topic namespace |
| `publish_discovery` | bool | true | expose HA entities; false = UI only |
| `retain_config` | bool | true | retain discovery configs |

> `paho-mqtt` is not a project dependency and there is no `ems/publish/` module — MQTT discovery is **planned, not implemented** (`SPEC §9.2`).

## `notify` — implemented (BACKLOG B-20), missing from this reference until now
| Key | Type | Default | Effect |
|---|---|---|---|
| `ntfy_url` | str | "" (empty = disabled) | ntfy.sh or self-hosted base URL for phone pushes. Private/LAN hosts need `notify.allow_lan_url` (#232). |
| `allow_lan_url` | bool | false | Opt-in: allow private/LAN `ntfy_url` (self-hosted). Link-local/metadata (and DNS→those) stay blocked (#232). |
| `ntfy_topic` | str | "" | the ntfy topic to POST to; subscribe to it in the ntfy app. Rejects `/`, `?`, `#` (#232). |

> Backs the notification outbox (`ems/notify.py`) and header bell (`GET /api/notifications`, `SPEC §9.3`). In-app storage works with no `notify.*` set; the ntfy push is the optional extra.

## `web`
| Key | Type | Default | Effect |
|---|---|---|---|
| `enabled` | bool | true | serve the UI |
| `bind` / `port` | str/int | 0.0.0.0 / 8080 | listen address after onboarding (**LAN only; never expose to internet**). Fresh installs with no admin and no shared token bind **127.0.0.1** until the first admin exists (restart to open LAN). Shared token = `EMS_WEB_TOKEN`, `web.auth_token` here, or UI-set `web.auth_token` in settings. Override bind with `EMS_WEB_BIND` (logs a warning when it would expose onboarding). Docker: `docker-compose.dev.yml` publishes `127.0.0.1:8080` and mints `EMS_WEB_TOKEN` at start (entrypoint); never commit a bootstrap secret. |
| `auth` | enum | `bearer`\|`basic` = bearer | auth scheme |
| `auth_token` | secret | (plain string / `EMS_WEB_TOKEN`) | bootstrap shared token (counts for bind posture and onboarding anti-seizure; migrated to the first admin's access token on onboard). Literal yaml string or env — **not** a `!secret` tag |
| `guest_readonly` | bool | true | optional read-only dashboard |
| `theme` | enum | `auto`\|`light`\|`dark` = auto | UI theme |

> The frontend is **React + Vite**, built at image-build time and served by FastAPI (SPA fallback); all deps bundled, **no runtime CDN** (`SPEC §9.1`). There is no `chart_lib` key any more — charts are an npm dependency.

## `planner`
| Key | Type | Default | Effect |
|---|---|---|---|
| `mode` | enum | `rule_based`\|`ml`\|`advisory` = rule_based | which planner produces the executed `Plan` (`SPEC §8`). **UI-editable.** `ml`/`advisory` require the ML layer |
| `trading_enabled` | bool | false | **Opt-in trading / export-arbitrage** (§8.3a / E-11). Off = summer/winter only; no `EXPORT_FOR_PROFIT`. On = day T-vs-Z (year-round); emit export only if T beats Z by ≥ `trading_min_extra_eur`. **UI** (Trading) |
| `trading_min_extra_eur` | € | 0.50 | Minimum extra projected €/day (T − Z) before trading actions. **UI** (Trading) |
| `max_export_kwh_per_day` | kWh | 0 | Hard cap on export AC kWh/day. **0 = no hard cap** (empty to SoC reserve). **UI** (Trading) |
| `min_export_kwh` | kWh | 0.5 | Skip export when surplus below this (no tiny dumps). **UI** (Trading, advanced) |
| `export_mode` | enum | `peak_slice`\|`full_dump` = peak_slice | How export slots are chosen: `peak_slice` = planner picks discharge windows like charge slots; `full_dump` = empty available surplus to SoC reserve across the peak. Mode-switching only. **UI** (Trading) |
| `max_cycles_per_day` | float | 1.5 | **Canonical** runtime cycle budget (overlays SPEC-sample `arbitrage.max_cycles_per_day` when both exist). Shared EFC for load + trading. **UI** (advanced) |
| `daily_min_savings_eur` | € | 0.20 | **Canonical** runtime twin of `arbitrage.daily_min_savings_eur` (this key wins). Load-arb: drop uneconomic grid charge. Trading: skip path T, keep seasonal Z. **UI** (advanced) |
| `negative_price_soak` | bool | false | opt-in: charge on sub-zero-priced slots (you're PAID to consume), up to headroom — even outside a normal cheap window and with summer grid top-up off. Off = today's behaviour (§8.2 step 5). Applies to the winter, adaptive and summer planners. Those slots **count toward** `max_daily_grid_charge_kwh`. **UI** |
| `max_daily_grid_charge_kwh` | kWh | 12 | Hard cap on **AC grid energy** bought for the battery per **local** day (site tz, midnight reset, DST-correct, from history — not an in-memory counter; not DC stored energy). Min 1, max 40. Clamped after winter/summer/adaptive plan build and recovery catch-up; slots past the cap stop buying → `HOLD_RESERVE` when a later peak discharge/export remains, else `ALLOW_SELF_CONSUMPTION` (`Dagplafond X kWh bereikt`) and `buy_pool.state=cap` when a buy-pool is present. A measurement gap during a grid-charge slot counts as a full slot at the planned power; a gap elsewhere counts as 0. The running slot is counted pro rata so measurements and the plan do not both take the full quarter-hour. Unknown counter (`None`): today's cap is treated as reached — no further grid charging, reason `Dagteller onbekend: niet laden van het net`. Validator `daily_grid_charge_cap` is `unsafe` → AUTO if a plan still exceeds the cap. Only lowers buying. **UI** (Strategy, slider, not advanced) |
| `max_buy_eur_per_kwh` | €/kWh | 0 | Resident **purchase-price ceiling** (#324 / audit F-15). **0 = automatic** (EMS uses `max_buy_for_peak` from peak, RTE, wear and risk). When &gt; 0, effective buy ceiling is `min(auto, cap)` in winter, adaptive and recovery catch-up; only removes grid-charge slots. Min 0, max 1. **UI** (Strategy, not advanced) |
| `validate_projection` | bool | true | pre-apply projected-SoC gate (§8.5/§8.11/B-22 / #162): flag a grid-charge plan whose forward projection can't reach its `target_soc` by its `deadline` (>5 pp short) as **`warn`** (not `unsafe`→AUTO); honest partial then sizes the **buy setpoint** from the GRID_CHARGE window peak (≥ measured), not SoC-at-deadline after drain (#437). Projection below reserve and unsafe data-quality still fail safe to `AUTO`. Default on; skipped when data-quality ≠ `complete`. **UI** |
| `stale_reserve_buffer_pp` | pp | 5 | When the EV or grid meter is stale (after 2-cycle hysteresis), add this many percentage points to the **discharge floor** only — no extra grid charge, no new export/aggressive discharge; plan reason `Voorzichtig: meter verouderd`. **UI** (advanced) |
| `recovery_enabled` | bool | true | missed-window recovery (§8.12/B-16): if a committed cheap charge window is missed (outage, held decisions, price spike) and the deadline is still ahead, top up in the cheapest REMAINING slots toward the SAME target (honest partial when too few hours remain; buy-window-peak re-lower when still short — #162 / #437). Default on — catch-up ADDS charging; honest-partial may lower the buy setpoint / skip noop CHARGE when measured already meets buy-window peak. Same §8.11 validator + control caps (bypasses nothing); prevents the costly "woke up short before the morning peak"; audited + calmly notified, one recovery per window per day. Off = a missed window is left as-is. **UI** |

## `ml` (optional forecaster/optimizer layer — off on a plain Pi; full schema in `ml-layer.md`)
| Key | Type | Default | Effect |
|---|---|---|---|
| `enabled` | bool | false | master switch; auto-true when a supported accelerator is detected |
| `require_accelerator` | bool | true | ML models load only on CUDA (Jetson) / Metal·CoreML·MLX (Apple Silicon); else statistical baseline (never refuses to start) |
| `inference_timeout_seconds` | int | 5 | slower inference ⇒ fall back to baseline |
| `load_forecast.runtime` / `.model_path` / `.confidence_min` | enum/path/float | auto / … / 0.6 | ML load forecaster; `auto`→onnxruntime(cuda\|coreml)\|torch(mps)\|tensorrt; below confidence ⇒ baseline |
| `optimizer.runtime` / `.model_path` | enum/path | auto / … | the `MlPlanner` (still passes the §8.11 validator) |
| `training.schedule` / `.history_source` / `.min_history_days` | HH:MM/enum/int | 03:00 / sqlite / 30 | on-device nightly retrain on the SQLite history |

## `explainer` (how the "why" text is phrased — **independent** of the `ml` layer)
| Key | Type | Default | Effect |
|---|---|---|---|
| `mode` | enum | `template`\|`local_llm`\|`external_llm` = template | `template`=offline strings (any device); `local_llm`=on-device, needs an accelerator; `external_llm`=cloud API, works on a Pi |
| `local.runtime` / `.model_path` / `.timeout_seconds` / `.max_tokens` | enum/path/int/int | auto / … / 8 / 200 | on-device LLM (`auto`→llama_cpp·metal\|ollama\|mlx) |
| `external.provider` / `.base_url` / `.model` | str/url/str | minimax / … | example: any OpenAI-compatible chat endpoint |
| `external.api_key` | secret | Settings UI only | stored in SQLite settings store; masked in API; never logged plaintext (§12). No yaml/env bootstrap today |
| `external.timeout_seconds` / `.max_tokens` | int/int | 8 / 200 | per-call limits; on failure ⇒ `template` |
| `external.share` | enum | `reason_and_facts` | **minimal redacted payload** — the deterministic reason + the few numbers it cites; never raw history/secrets (privacy, §12) |

## `history`
| Key | Type | Default | Effect |
|---|---|---|---|
| `db_path` | path | /data/ems.sqlite | SQLite location |
| `sample_seconds` | int | 60 | sampling cadence |
| `retention_days` | int | 365 | purge older samples |
| `vacuum_on_start` | bool | true | reclaim space on boot |
| `backup_keep` | int | 7 | daily VACUUM INTO snapshots kept in `<db_dir>/backups` (0 = disabled) |

## `health`
| Key | Type | Default | Effect |
|---|---|---|---|
| `ntp_check` | bool | true | alert on clock drift (time-critical windows) |

## `dev` (local development / testing — `SPEC §11.6`)
| Key | Type | Default | Effect |
|---|---|---|---|
| `mode` | enum | `live`\|`mock`\|`replay` = live | `mock`/`replay` need no HA/battery/GPU and **force `dry_run`** (via `load_config`) — for running on a Mac etc. Absent = `live` (no host lock); the shipped starter leaves it out. `mock`/`replay` lock the machine in watch-only (#136). |
| `fixtures_dir` | path | /data/fixtures | canned Tibber/Solcast/HomeWizard/HA payloads for `replay` (§14) |
