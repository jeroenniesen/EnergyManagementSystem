"""What Tibber actually billed, per day (read-only, for Insights).

Tibber's `consumption` / `production` connections give per-day kWh with the cost (consumption ×
unit price, incl. VAT; excludes fixed fees) and the profit of feed-in. These are the supplier's
own numbers, so Insights can show them next to EMS's estimate. They arrive with a delay of about
a day, so today is never asked for.

Tibber asks clients to cache this data locally: a day older than `_FINAL_AFTER` is kept for a
year in the cache store; a recent or missing day is re-asked after `_RECENT_TTL`. A window is
fetched in runs of at most 30 days, asking one node more than the run so a run is complete
whether Tibber's `after` cursor counts its own day or not. The cache is keyed per Tibber account
(a hash of the token) and home, so a new token never shows another account's figures.

The token is shared with the price fetch that the planner needs, so this reader is kept cheap:
it never asks further back than `_MAX_HISTORY` and, after a failed fetch, does not ask Tibber
again for `_ERROR_COOLDOWN`. Network I/O and the clock are injectable.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import threading
import time as _time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ems.sources.tibber import ENDPOINT, GraphQLPost, _default_post

_log = logging.getLogger("ems.sources.tibber_usage")

_MAX_DAYS = 30  # per run; the request asks one node more, staying within 31 (DAILY cap)
_MAX_REQUESTS = 13  # a full year in one visit, at most
_MAX_HISTORY = timedelta(days=3 * 366)  # never ask Tibber further back than this
_ERROR_COOLDOWN = 300.0  # seconds without Tibber calls after a failed fetch
_FINAL_AFTER = timedelta(days=3)  # older days no longer change
_FINAL_TTL = timedelta(days=400)
_RECENT_TTL = timedelta(hours=6)
_EMPTY_OLD_TTL = timedelta(days=7)  # an old day without data (before the contract): ask weekly
_KEY = "tibber:usage:"

USAGE_QUERY = (
    "query($after: String!, $n: Int!){viewer{homes{"
    "consumption(resolution: DAILY, first: $n, after: $after){nodes{from consumption cost}}"
    "production(resolution: DAILY, first: $n, after: $after){nodes{from production profit}}"
    "}}}"
)


@dataclass(frozen=True)
class DayUsage:
    day: str  # local date, YYYY-MM-DD
    import_kwh: float | None
    cost_eur: float | None
    export_kwh: float | None
    profit_eur: float | None

    def __post_init__(self):
        # A registered zero flow has zero variable cost. Absent readings remain unknown.
        if self.export_kwh == 0 and self.profit_eur is None:
            object.__setattr__(self, "profit_eur", 0.0)
        if self.import_kwh == 0 and self.cost_eur is None:
            object.__setattr__(self, "cost_eur", 0.0)


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def cursor_for(day: date, tz: ZoneInfo) -> str:
    """Tibber's cursor: base64 of an ISO timestamp. Nodes AFTER it are returned, so the cursor
    for a window starting on `day` is the local midnight of the day before."""
    ts = datetime.combine(day - timedelta(days=1), time(0), tzinfo=tz).isoformat()
    return base64.b64encode(ts.encode()).decode()


def parse_usage(data: dict, home_index: int = 0) -> dict[str, DayUsage]:
    """GraphQL `data` → {day: DayUsage}. A day with neither kWh value is left out."""
    homes = (((data or {}).get("viewer") or {}).get("homes")) or []
    if not isinstance(homes, list) or not 0 <= home_index < len(homes):
        return {}
    home = homes[home_index] or {}
    rows: dict[str, dict[str, float | None]] = {}

    def nodes(conn: str) -> list:
        n = ((home.get(conn) or {}).get("nodes")) if isinstance(home, dict) else None
        return n if isinstance(n, list) else []

    for n in nodes("consumption"):
        if isinstance(n, dict) and isinstance(n.get("from"), str):
            r = rows.setdefault(n["from"][:10], {})
            r["import_kwh"], r["cost_eur"] = _num(n.get("consumption")), _num(n.get("cost"))
    for n in nodes("production"):
        if isinstance(n, dict) and isinstance(n.get("from"), str):
            r = rows.setdefault(n["from"][:10], {})
            r["export_kwh"], r["profit_eur"] = _num(n.get("production")), _num(n.get("profit"))
    out: dict[str, DayUsage] = {}
    for day, r in rows.items():
        if r.get("import_kwh") is None and r.get("export_kwh") is None:
            continue
        out[day] = DayUsage(day, r.get("import_kwh"), r.get("cost_eur"),
                            r.get("export_kwh"), r.get("profit_eur"))
    return out


def _chunks(days: list[date]) -> list[list[date]]:
    """Consecutive runs of missing days, each at most `_MAX_DAYS` long."""
    out: list[list[date]] = []
    for d in days:
        if out and d - out[-1][-1] == timedelta(days=1) and len(out[-1]) < _MAX_DAYS:
            out[-1].append(d)
        else:
            out.append([d])
    return out


class TibberUsageReader:
    def __init__(
        self,
        *,
        tz: ZoneInfo,
        cache_store: Any | None = None,
        endpoint: str = ENDPOINT,
        home_index: int = 0,
        http_post: GraphQLPost | None = None,
    ) -> None:
        self.tz = tz
        self._cache = cache_store
        self.endpoint = endpoint
        self.home_index = home_index
        self._post = http_post or _default_post
        self._lock = threading.Lock()
        self._memory: dict[str, str] = {}  # used when no cache store is wired (tests, mock)
        self._monotonic: Callable[[], float] = _time.monotonic
        self._failed_at: float | None = None

    def _key(self, token: str, day: date) -> str:
        account = hashlib.sha256(token.encode()).hexdigest()[:16]
        return f"{_KEY}{account}:{self.home_index}:{day.isoformat()}"

    def _get(self, token: str, day: date) -> tuple[bool, DayUsage | None]:
        key = self._key(token, day)
        raw = self._cache.get(key) if self._cache is not None else self._memory.get(key)
        if raw is None:
            return False, None
        try:
            obj = json.loads(raw)
        except ValueError:
            return False, None
        return True, (DayUsage(**obj) if obj else None)

    def _put(self, token: str, day: date, usage: DayUsage | None, today: date) -> None:
        key = self._key(token, day)
        raw = json.dumps(asdict(usage) if usage else None)
        old = today - day >= _FINAL_AFTER
        ttl = (_RECENT_TTL if not old else _FINAL_TTL if usage else _EMPTY_OLD_TTL).total_seconds()
        if self._cache is not None:
            try:
                self._cache.set(key, raw, ttl)
            except Exception:  # noqa: BLE001 - caching is best-effort
                _log.debug("tibber usage cache write failed", exc_info=True)
        else:
            self._memory[key] = raw

    def days(self, token: str, first: date, last: date, today: date) -> list[DayUsage]:
        """Billed days in [first, last], never today or later, never before `_MAX_HISTORY`.
        Raises on a failed fetch, and during `_ERROR_COOLDOWN` after one when a day is missing."""
        last = min(last, today - timedelta(days=1))
        first = max(first, today - _MAX_HISTORY)
        if not token or last < first:
            return []
        wanted = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        with self._lock:
            found: dict[date, DayUsage | None] = {}
            missing: list[date] = []
            for d in wanted:
                hit, usage = self._get(token, d)
                if hit:
                    found[d] = usage
                else:
                    missing.append(d)
            runs = _chunks(missing)[:_MAX_REQUESTS]
            if runs and self._failed_at is not None:
                if self._monotonic() - self._failed_at < _ERROR_COOLDOWN:
                    raise RuntimeError("Tibber usage: cooling down after a failed fetch")
                self._failed_at = None
            for run in runs:
                try:
                    data = self._post(self.endpoint, token, {
                        "query": USAGE_QUERY,
                        # One node more than the run: complete whether `after` is inclusive.
                        "variables": {"after": cursor_for(run[0], self.tz), "n": len(run) + 1},
                    })
                except Exception:
                    self._failed_at = self._monotonic()
                    raise
                got = parse_usage(data, self.home_index)
                for d in run:
                    usage = got.get(d.isoformat())
                    self._put(token, d, usage, today)
                    found[d] = usage
        return [u for d in wanted if (u := found.get(d)) is not None]


def summarize(days: list[DayUsage], days_in_window: int) -> dict[str, Any]:
    """Totals over billed days. A missing value leaves that total unknown."""
    def total(attr: str) -> float | None:
        vals = [v for d in days if (v := getattr(d, attr)) is not None]
        return round(sum(vals), 3) if vals and len(vals) == len(days) else None

    cost, profit = total("cost_eur"), total("profit_eur")
    net = None if cost is None or profit is None else round(cost - profit, 2)
    return {
        "days_in_window": days_in_window,
        "days_with_data": len(days),
        "through": days[-1].day if days else None,
        "import_kwh": total("import_kwh"),
        "cost_eur": None if cost is None else round(cost, 2),
        "export_kwh": total("export_kwh"),
        "profit_eur": None if profit is None else round(profit, 2),
        "net_eur": net,
        "days": [asdict(d) for d in days],
    }
