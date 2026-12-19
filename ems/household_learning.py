"""Pure household-learning evaluation (day review phases 33-34).

Two stdlib-only, side-effect-free building blocks:

* :class:`Profile` / :func:`personal_w` — a *personal* non-EV load estimate for one 15-minute
  slot, learned from the household's own completed observation rows (the output shape of
  ``ems.storage.history.aggregate_observations``). The estimate only uses intervals that were
  complete before ``cutoff``, never the target's own local day, and only the comparable local
  quarter on the same day class (weekday vs weekend) within the previous 42 days.
* :func:`evaluate_day` — scores a local day's planned load/solar (and, once learned, the personal
  estimate) against what was actually observed, without hindsight.

Contract notes (SPEC §4.3/§4.5/§4.7):

* ``mean_non_ev_load_w`` already excludes separately measured EV charging (EV exclusion happens
  once at ingest), so nothing here subtracts EV again.
* Learning quarantine: rows that are flagged, under 80% coverage, non-finite, materially negative
  (< -50 W) or implausibly large (> 30 kW) are ignored. Small negative meter noise (>= -50 W) is
  clamped to zero, matching the ingest rule.
* A UTC slot that appears more than once in the input is ambiguous and every copy is rejected.
  The *local* duplicate created by the autumn DST change (two distinct UTC quarters sharing one
  local wall time) is legitimate: :class:`Profile` averages them into one value for that date, so
  the date is never double counted.
* No currency, no control logic, no I/O. Timestamps must be timezone-aware; naive input is either
  rejected (rows) or raises ``ValueError`` (arguments).
"""

from __future__ import annotations

import json
import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

SLOT = timedelta(minutes=15)
SLOT_HOURS = 0.25
MIN_COVERAGE = 0.8
MIN_DATES = 4
LOOKBACK_DAYS = 42
NOISE_FLOOR_W = 50.0
MAX_PLAUSIBLE_W = 30_000.0
MAD_K = 3.0
_MAD_TO_SIGMA = 1.4826

__all__ = ["Profile", "personal_w", "evaluate_day", "clean_observations"]


# ---------------------------------------------------------------------------------------------
# small pure helpers
# ---------------------------------------------------------------------------------------------


def _zone(zone: tzinfo | str) -> tzinfo:
    """Accept a ``tzinfo`` or an IANA key such as ``"Europe/Amsterdam"``."""
    if isinstance(zone, str):
        return ZoneInfo(zone)
    if isinstance(zone, tzinfo):
        return zone
    raise TypeError("zone must be a tzinfo or an IANA zone name")


def _require_aware(value: object, name: str) -> datetime:
    """Return ``value`` if it is an aware datetime, else raise ``ValueError``."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value


def _parse_ts(value: object) -> datetime | None:
    """Parse an aware ISO string or datetime to UTC; naive or unparsable input gives ``None``."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(UTC)


def _is_aligned(dt: datetime) -> bool:
    """True when ``dt`` sits exactly on a 15-minute boundary."""
    return dt.second == 0 and dt.microsecond == 0 and dt.minute % 15 == 0


def _floor_slot(dt: datetime) -> datetime:
    """Floor a UTC datetime to the start of its 15-minute slot."""
    return dt.replace(minute=dt.minute - dt.minute % 15, second=0, microsecond=0)


def _number(value: object) -> float | None:
    """A finite int/float as ``float``; bools, strings, None, NaN and inf give ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _power(value: object) -> float | None:
    """A plausible power in W (noise clamped to 0), or ``None`` when quarantined."""
    f = _number(value)
    if f is None or f < -NOISE_FLOOR_W or f > MAX_PLAUSIBLE_W:
        return None
    return max(0.0, f)


def _flags_ok(raw: object) -> bool:
    """True only for an absent or empty flag list (JSON string or list)."""
    if raw is None:
        return True
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False
    if isinstance(raw, (list, tuple)):
        return len(raw) == 0
    return False


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    m = n // 2
    return s[m] if n % 2 else (s[m - 1] + s[m]) / 2.0


def _robust_center(values: list[float]) -> float:
    """Median after dropping values more than 3 scaled MADs from the median.

    Never empty: when MAD is 0 at least half the values equal the median and survive."""
    med = _median(values)
    mad = _median([abs(v - med) for v in values])
    limit = MAD_K * _MAD_TO_SIGMA * mad
    return _median([v for v in values if abs(v - med) <= limit])


def _r(value: float, digits: int) -> float:
    return round(value, digits) + 0.0  # +0.0 collapses -0.0


def clean_observations(
    rows: Iterable[Mapping] | None, *, need_solar: bool
) -> dict[datetime, tuple[float, float | None]]:
    """Validate observation rows; return ``{utc_slot: (non_ev_load_w, solar_w)}``.

    Rejects: unparsable/naive/misaligned ``slot_start``, any UTC slot present more than once,
    non-empty or malformed ``flags``, coverage under 80%, ``samples`` < 1, and quarantined powers.
    With ``need_solar`` the solar value must also be valid (one shared mask for every metric)."""
    counts: dict[datetime, int] = defaultdict(int)
    parsed: list[tuple[datetime, Mapping]] = []
    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        slot = _parse_ts(row.get("slot_start"))
        if slot is None:
            continue
        counts[slot] += 1
        parsed.append((slot, row))
    out: dict[datetime, tuple[float, float | None]] = {}
    for slot, row in parsed:
        if counts[slot] != 1 or not _is_aligned(slot):
            continue
        if not _flags_ok(row.get("flags")):
            continue
        coverage = _number(row.get("coverage"))
        if coverage is None or not MIN_COVERAGE <= coverage <= 1:
            continue
        samples = _number(row.get("samples"))
        if samples is None or samples < 1:
            continue
        load = _power(row.get("mean_non_ev_load_w"))
        if load is None:
            continue
        solar = _power(row.get("mean_solar_w"))
        if need_solar and solar is None:
            continue
        out[slot] = (load, solar)
    return out


def _slot_key(local: datetime) -> tuple[bool, int]:
    """(is_weekend, local minute-of-day) — the comparability key for a local quarter."""
    return local.weekday() >= 5, local.hour * 60 + local.minute


# ---------------------------------------------------------------------------------------------
# personal estimate
# ---------------------------------------------------------------------------------------------


class Profile:
    """Index observation rows once, then predict many slots cheaply.

    Args:
        rows: observation dicts (``slot_start`` aware UTC ISO, ``mean_non_ev_load_w``,
            ``mean_solar_w``, ``samples``, ``coverage``, ``flags``).
        zone: household time zone (``tzinfo`` or IANA name) defining local days and quarters.
        cutoff: aware datetime; only intervals that *ended* at or before it are learned from.

    Each usable row is keyed by (weekday/weekend, local minute-of-day) and local date. Autumn
    DST duplicates of one local quarter on one date are averaged into a single per-date value.
    """

    def __init__(self, rows: Iterable[Mapping] | None, zone: tzinfo | str, *, cutoff: datetime):
        self._zone = _zone(zone)
        self._cutoff = _require_aware(cutoff, "cutoff").astimezone(UTC)
        per_date: dict[tuple[tuple[bool, int], int], list[float]] = defaultdict(list)
        for slot, (load, _solar) in clean_observations(rows, need_solar=False).items():
            if slot + SLOT > self._cutoff:
                continue  # incomplete or future interval: not known at cutoff
            local = slot.astimezone(self._zone)
            per_date[(_slot_key(local), local.date().toordinal())].append(load)
        grouped: dict[tuple[bool, int], list[tuple[int, float]]] = defaultdict(list)
        for (key, ordinal), values in per_date.items():
            grouped[key].append((ordinal, sum(values) / len(values)))
        self._index: dict[tuple[bool, int], tuple[list[int], list[float]]] = {}
        for key, items in grouped.items():
            items.sort()
            self._index[key] = ([o for o, _ in items], [v for _, v in items])

    @property
    def cutoff(self) -> datetime:
        """The UTC cutoff this profile was built with."""
        return self._cutoff

    def predict(self, target: datetime) -> float | None:
        """Personal non-EV load estimate in W for the slot containing ``target``.

        Uses one value per distinct local date strictly before the target's local date and no
        more than 42 days earlier, on the same day class and local quarter. Returns ``None`` with
        fewer than 4 such dates; otherwise the MAD-filtered median, rounded to 0.1 W."""
        _require_aware(target, "target")
        local = _floor_slot(target.astimezone(UTC)).astimezone(self._zone)
        entry = self._index.get(_slot_key(local))
        if entry is None:
            return None
        ordinals, values = entry
        day = local.date().toordinal()
        lo = bisect_left(ordinals, day - LOOKBACK_DAYS)
        hi = bisect_left(ordinals, day)  # strictly before the target day: no same-day leakage
        window = values[lo:hi]
        if len(window) < MIN_DATES:
            return None
        return _r(_robust_center(window), 1)


def personal_w(
    rows: Iterable[Mapping] | None, target: datetime, zone: tzinfo | str, *, cutoff: datetime
) -> float | None:
    """One-shot convenience wrapper: ``Profile(rows, zone, cutoff=cutoff).predict(target)``.

    For many targets build a :class:`Profile` once instead."""
    return Profile(rows, zone, cutoff=cutoff).predict(target)


# ---------------------------------------------------------------------------------------------
# day evaluation
# ---------------------------------------------------------------------------------------------


def _empty_result(slots: int) -> dict:
    return {
        "slots": slots,
        "matched": 0,
        "load_kwh": None,
        "expected_load_kwh": None,
        "solar_kwh": None,
        "expected_solar_kwh": None,
        "load_mae_w": None,
        "solar_mae_w": None,
        "personal_matched": 0,
        "personal_mae_w": None,
        "baseline_mae_w": None,
        "peak_time": None,
        "peak_delta_w": None,
    }


def evaluate_day(
    planned: Iterable[Mapping] | None,
    observed: Iterable[Mapping] | None,
    start: datetime,
    end: datetime,
    zone: tzinfo | str,
) -> dict:
    """Score one local day's forecasts against observations, without hindsight.

    Args:
        planned: dicts with ``issued_at`` and ``target_start`` (aware UTC ISO), ``load_w``,
            ``solar_w`` and optional ``personal_w`` (``None`` until learned).
        observed: observation dicts as for :class:`Profile`.
        start, end: aware local-day boundaries; ``[start, end)`` is evaluated.
        zone: household time zone, used for ``peak_time``.

    Rules:
        * A plan row counts only if issued strictly before its target, with a 15-minute aligned
          target and valid ``load_w``/``solar_w``. For duplicate targets the earliest valid issue
          wins (ties: first in input order); its ``personal_w`` is used as-is.
        * Observations go through the shared quarantine mask (duplicates, flags, coverage < 80%,
          invalid load *or* solar rejected), and must lie fully inside ``[start, end)``.
        * Only quarters with both a plan and an observation are scored.
        * ``personal_mae_w`` and ``baseline_mae_w`` use the identical subset of matched quarters
          whose plan carries a valid ``personal_w``.
        * ``peak_time`` is the local ``HH:MM`` of the largest absolute load miss (earliest on
          ties); ``peak_delta_w`` is actual minus baseline (planned ``load_w``).

    ``slots`` is the number of possible quarters in the span (92/96/100 across DST). Without any
    matched quarter every value is ``None`` and every count other than ``slots`` is 0.
    """
    tz = _zone(zone)
    s_utc = _require_aware(start, "start").astimezone(UTC)
    e_utc = _require_aware(end, "end").astimezone(UTC)
    if e_utc <= s_utc:
        raise ValueError("end must be after start")
    slots = int((e_utc - s_utc) // SLOT)

    obs = {
        slot: vals
        for slot, vals in clean_observations(observed, need_solar=True).items()
        if s_utc <= slot and slot + SLOT <= e_utc
    }

    chosen: dict[datetime, tuple[datetime, int, float, float, float | None]] = {}
    for idx, row in enumerate(planned or ()):
        if not isinstance(row, Mapping):
            continue
        target = _parse_ts(row.get("target_start"))
        issued = _parse_ts(row.get("issued_at"))
        if target is None or issued is None or not _is_aligned(target) or issued >= target:
            continue
        load = _power(row.get("load_w"))
        solar = _power(row.get("solar_w"))
        if load is None or solar is None:
            continue
        current = chosen.get(target)
        if current is None or (issued, idx) < (current[0], current[1]):
            chosen[target] = (issued, idx, load, solar, _power(row.get("personal_w")))

    matched = sorted(t for t in chosen if t in obs)
    if not matched:
        return _empty_result(slots)

    act_load = act_solar = exp_load = exp_solar = 0.0
    load_err: list[float] = []
    solar_err: list[float] = []
    personal_err: list[float] = []
    baseline_err: list[float] = []
    peak_slot: datetime | None = None
    peak_abs = -1.0
    peak_delta = 0.0
    for slot in matched:
        _issued, _idx, plan_load, plan_solar, plan_personal = chosen[slot]
        obs_load, obs_solar = obs[slot]
        obs_solar = obs_solar if obs_solar is not None else 0.0  # need_solar guarantees a value
        act_load += obs_load
        act_solar += obs_solar
        exp_load += plan_load
        exp_solar += plan_solar
        delta = obs_load - plan_load
        load_err.append(abs(delta))
        solar_err.append(abs(obs_solar - plan_solar))
        if plan_personal is not None:
            personal_err.append(abs(obs_load - plan_personal))
            baseline_err.append(abs(delta))
        if abs(delta) > peak_abs:
            peak_abs, peak_delta, peak_slot = abs(delta), delta, slot

    kwh = SLOT_HOURS / 1000.0
    result = _empty_result(slots)
    result.update(
        {
            "matched": len(matched),
            "load_kwh": _r(act_load * kwh, 3),
            "expected_load_kwh": _r(exp_load * kwh, 3),
            "solar_kwh": _r(act_solar * kwh, 3),
            "expected_solar_kwh": _r(exp_solar * kwh, 3),
            "load_mae_w": _r(sum(load_err) / len(load_err), 1),
            "solar_mae_w": _r(sum(solar_err) / len(solar_err), 1),
            "personal_matched": len(personal_err),
            "personal_mae_w": _r(sum(personal_err) / len(personal_err), 1)
            if personal_err
            else None,
            "baseline_mae_w": _r(sum(baseline_err) / len(baseline_err), 1)
            if baseline_err
            else None,
            "peak_time": peak_slot.astimezone(tz).strftime("%H:%M") if peak_slot else None,
            "peak_delta_w": _r(peak_delta, 1) if peak_slot else None,
        }
    )
    return result
