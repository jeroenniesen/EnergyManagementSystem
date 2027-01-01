"""Local read-only audit. No network, runtime mutations, identifiers or raw readings."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from math import isfinite
from pathlib import Path

from ems.cars import by_id
from ems.ev_limits import charging_limits
from ems.ev_schedule import parse_schedule
from ems.house_layout import KEY as HOUSE_KEY
from ems.house_layout import Layout
from ems.settings import effective_settings
from ems.tibber_trial import ACTIVE_KEY, KEY, Checkpoint
from ems.trial_learning import HISTORY_KEY, CaptureHistory, installation_issue


def reserve_summary(rows, floor):
    """Compare with today's configured minimum. A point is not an interval or a cause."""
    count = below = episodes = discharging = previous_discharge = gaps = 0
    lowest = previous = None
    for row in rows:
        try:
            t = datetime.fromisoformat(row["ts"])
            soc, power = float(row["soc_pct"]), float(row["battery_power_w"])
            if not t.tzinfo or not 0 <= soc <= 100 or not isfinite(power):
                continue
        except (TypeError, ValueError, KeyError):
            continue
        if previous and t <= previous[0]:
            continue
        continuous = previous and t - previous[0] <= timedelta(minutes=10)
        if previous and not continuous:
            gaps += 1
        count += 1
        lowest = min(soc, lowest) if lowest is not None else soc
        if soc < floor:
            below += 1
            discharging += power > 0
            if not continuous or previous[1] >= floor:
                episodes += 1
                if continuous and previous[2] > 0:
                    previous_discharge += 1
        previous = t, soc, power
    return dict(
        samples=count,
        below=below,
        episodes=episodes,
        gaps=gaps,
        minimum_pct=round(lowest, 2) if count else None,
        reference_pct=floor,
        discharging_below=discharging,
        discharge_before_entry=previous_discharge,
    )


def audit(path, now):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        keys = (
            "control.grid_limit_w",
            "control.grid_fuse",
            "ev.circuit_a",
            "ev.charger_kw",
            "ev.advice_enabled",
            "ev.tibber_smart_charging",
            "ev.car_id",
            "ev.schedule",
            "battery.min_reserve_soc",
            "strategy.nightly_full",
            HOUSE_KEY,
        )
        marks = ",".join("?" for _ in keys)
        raw = {
            k: json.loads(v)
            for k, v in db.execute(f"SELECT key,value FROM settings WHERE key IN ({marks})", keys)
        }
        settings = effective_settings(raw)
        layout = (raw.get(HOUSE_KEY) or {}).get("active")
        layout = Layout.model_validate(layout) if layout else None
        issue = installation_issue(settings, layout)
        limits = charging_limits(settings, by_id(settings["ev.car_id"]), layout)
        schedule = parse_schedule(settings["ev.schedule"])
        stored = {
            k: json.loads(v)
            for k, v in db.execute(
                "SELECT key,value FROM runtime_state WHERE key IN (?,?,?)",
                (HISTORY_KEY, ACTIVE_KEY, KEY),
            )
        }
        history = CaptureHistory(stored.get(HISTORY_KEY))
        active = "none"
        if stored.get(ACTIVE_KEY):
            try:
                run = Checkpoint.model_validate(stored[ACTIVE_KEY]).resume()
                active = "both" if run.get("candidate") else "single"
            except (ValueError, OverflowError):
                active = "invalid"
        rows = db.execute(
            "SELECT ts,soc_pct,battery_power_w FROM raw_samples "
            "WHERE ts >= ? AND ts < ? AND soc_pct BETWEEN 0 AND 100 ORDER BY ts,soc_pct",
            ((now - timedelta(days=14)).isoformat(), now.isoformat()),
        )
        return dict(
            nightly=settings["strategy.nightly_full"],
            advice=settings["ev.advice_enabled"],
            tibber_declared=settings["ev.tibber_smart_charging"],
            wiring_issue=issue,
            configuration=dict(
                fuse_key_present="control.grid_fuse" in raw,
                watts_key_present="control.grid_limit_w" in raw,
                effective_fuse=settings["control.grid_fuse"],
                effective_grid_limit_w=settings["control.grid_limit_w"],
                active_charger_count=sum(n.kind == "charger" for n in layout.nodes)
                if layout
                else 0,
                advice_phases=limits.phases,
                circuit_key_present="ev.circuit_a" in raw,
                circuit_a=settings["ev.circuit_a"],
                ac_limit_kw=limits.kw,
                scheduled_days=sum(day["enabled"] for day in schedule.values()),
            ),
            stored_checkpoint=active,
            stored_departures=len(stored.get(KEY, [])),
            missed_28d=dict(Counter(history.recent(now))),
            reserve_14d=reserve_summary(rows, settings["battery.min_reserve_soc"]),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    try:
        report = audit(parser.parse_args().database, datetime.now(UTC))
    except (sqlite3.Error, OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError):
        raise SystemExit("Geen geldige lokale meting beschikbaar.") from None
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
