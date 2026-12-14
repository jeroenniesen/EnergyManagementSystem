"""One-off local departure times for the advisory EV planner only."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ems.ev_schedule import materialize_deadlines


def local_departure(day: date, clock: str, tz: ZoneInfo) -> datetime:
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("invalid clock")
    wall = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=tz)
    # A missing or ambiguous local minute cannot be selected unambiguously by HH:MM.
    if wall.utcoffset() != wall.replace(fold=1).utcoffset():
        raise ValueError("ambiguous or nonexistent local time")
    return wall


def after_departure(schedule: dict, now: datetime, tz: ZoneInfo) -> list[dict]:
    """Start the seven-day horizon tomorrow after today's one-time trip has passed."""
    tomorrow = now.astimezone(tz).date() + timedelta(days=1)
    return materialize_deadlines(schedule, datetime.combine(tomorrow, datetime.min.time(), tz), tz)


def preview_id(option: dict, clock: str | None, goal: dict | None) -> str:
    # Bind confirmation to the date, prior revision and the displayed result.
    # The theoretical deficit changes every second. Bind to the visible,
    # slot-based estimate and feasibility, not the sub-minute countdown.
    result = {k: v for k, v in goal.items() if k != "shortfall_kwh"} if goal else None
    body = json.dumps([option, clock, result], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()
