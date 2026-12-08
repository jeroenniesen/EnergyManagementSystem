"""Adopt tonight's night-reserve advice with one tap (#130, epic #482).

The resident adopts the advised overnight carry SoC (`/api/advisor/reserve`) for THIS night only.
It lives in the persistent cache store with a TTL until tomorrow's sunrise, so it expires by itself
and the configured setting applies again; nothing in the settings store changes. Revert = expire
it now. The adopted value is never below `battery.min_reserve_soc` (B-60 pattern) and never above
100 %. The summer planner reads it via `ControlService.summer_cfg`; every plan still passes the
§8.11 validator, and the dry-run / watch-only floors are unchanged (this is a planner input, not a
battery write path).
"""
from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime
from typing import Any

_log = logging.getLogger(__name__)

KEY = "reserve:tonight"


def _as_utc(ts: datetime) -> datetime:
    return ts.astimezone(UTC) if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def tonight_override(cache_store: Any, now: datetime) -> dict | None:
    """The active adoption ``{"soc_pct", "until", "set_at"}`` or None (absent, expired, corrupt,
    or no cache store). Never raises."""
    if cache_store is None:
        return None
    try:
        raw = cache_store.get(KEY)
        if not raw:
            return None
        data = json.loads(raw)
        soc = float(data["soc_pct"])
        until = datetime.fromisoformat(str(data["until"]))
        if not math.isfinite(soc) or until.tzinfo is None or _as_utc(now) >= until:
            return None
        return {"soc_pct": soc, "until": until.isoformat(), "set_at": data.get("set_at")}
    except Exception:
        _log.debug("reserve-tonight read failed (treated as none)", exc_info=True)
        return None


def clamp_soc(soc_pct: float, min_reserve_soc: float) -> float:
    """Never below the hard floor (B-60), never above 100 %."""
    floor = max(0.0, min(100.0, float(min_reserve_soc)))
    return round(min(100.0, max(floor, float(soc_pct))), 1)


def adopt(cache_store: Any, *, soc_pct: float, min_reserve_soc: float, now: datetime,
          until: datetime) -> dict:
    """Store the adoption until `until` (tomorrow's sunrise). Raises ValueError on bad input."""
    if not math.isfinite(float(soc_pct)):
        raise ValueError("soc_pct must be a finite number")
    now_u, until_u = _as_utc(now), _as_utc(until)
    if until_u <= now_u:
        raise ValueError("until must be in the future")
    value = {"soc_pct": clamp_soc(soc_pct, min_reserve_soc), "until": until_u.isoformat(),
             "set_at": now_u.isoformat()}
    cache_store.set(KEY, json.dumps(value), (until_u - now_u).total_seconds())
    return value


def revert(cache_store: Any) -> None:
    """Expire the adoption now; the configured reserve applies again."""
    cache_store.set(KEY, "", 0.0)


def effective_night_target(base_pct: float, override: dict | None, min_reserve_soc: float) -> float:
    """The overnight carry target the summer planner should use tonight."""
    if override is None:
        return base_pct
    return clamp_soc(override["soc_pct"], min_reserve_soc)
