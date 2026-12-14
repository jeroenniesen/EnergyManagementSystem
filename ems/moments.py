"""Daily moments (dashboard redesign 2026-12-14): at most one small, true thing a day worth telling
someone about, shown on the dashboard. Pure, no I/O: the API passes in the current price and the
energy flows of last night and of yesterday (ems/energy_flow.EnergyFlows.to_dict()).

Only two moments, and only when the data clearly says so:

* ``negative_price``: the price right now is below zero, so using power earns money.
* ``slept_on_sun``: in the morning, the house ran last night on the battery, the battery was
  filled by yesterday's sun and not the grid, and the grid barely supplied the house overnight.

Clients write their own copy per ``kind`` (Dutch and English); the numbers are for that copy.
"""
from __future__ import annotations

from datetime import datetime

# Last night = 22:00 yesterday .. 06:00 today (local); the morning moment shows 06:00 .. 11:00,
# so the night window is complete before it is judged.
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 6
MORNING_FROM_HOUR = NIGHT_END_HOUR
MORNING_UNTIL_HOUR = 11

MIN_BATTERY_TO_HOME_KWH = 1.0  # a real night on the battery, not a trickle
MAX_GRID_TO_HOME_KWH = 0.25  # the grid barely helped overnight
MIN_SOLAR_TO_BATTERY_KWH = 1.0  # yesterday's sun really filled the battery
MAX_GRID_TO_BATTERY_KWH = 0.2  # ... and the grid did not, yesterday or overnight
MIN_COVERAGE = 0.9  # share of the window with samples: a gap must not read as "no grid"
NEGATIVE_BELOW_EUR = -0.005  # a price that rounds to €0,00 is not "getting paid"


def pick_moment(
    *,
    now_local: datetime,
    current_price_eur_per_kwh: float | None,
    night: dict | None,
    yesterday: dict | None,
) -> dict | None:
    """Today's moment, or None. Negative price wins: it is about now and asks for action."""
    if current_price_eur_per_kwh is not None and current_price_eur_per_kwh < NEGATIVE_BELOW_EUR:
        return {
            "kind": "negative_price",
            "price_eur_per_kwh": round(current_price_eur_per_kwh, 4),
        }
    if not (MORNING_FROM_HOUR <= now_local.hour < MORNING_UNTIL_HOUR):
        return None
    if not night or not yesterday or not night.get("has_data") or not yesterday.get("has_data"):
        return None
    # ``coverage`` (0..1) is added by the caller: how much of each window has samples.
    coverage = min(float(night.get("coverage") or 0.0), float(yesterday.get("coverage") or 0.0))
    if coverage < MIN_COVERAGE:
        return None
    battery_home = float(night.get("battery_to_home") or 0.0)
    grid_home = float(night.get("grid_to_home") or 0.0)
    solar_batt = float(yesterday.get("solar_to_battery") or 0.0)
    # Grid charging at night (winter arbitrage) would make "filled by the sun" untrue too.
    grid_batt = float(yesterday.get("grid_to_battery") or 0.0) + float(
        night.get("grid_to_battery") or 0.0)
    if (
        battery_home >= MIN_BATTERY_TO_HOME_KWH
        and grid_home <= MAX_GRID_TO_HOME_KWH
        and solar_batt >= MIN_SOLAR_TO_BATTERY_KWH
        and grid_batt <= MAX_GRID_TO_BATTERY_KWH
    ):
        return {"kind": "slept_on_sun", "battery_kwh": round(battery_home, 1)}
    return None
