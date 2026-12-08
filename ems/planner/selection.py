"""Which planner adapter ACTS, given the one the resident selected (#481, epic #482).

Switching planners is a new control strategy, so it starts with a trial: for `TRIAL` after the
selection changes, the control loop keeps acting on `rule_based` while the selected adapter runs
in shadow (`/api/advisor/optimizer` compares both on the same inputs). Only after the trial does
the selected adapter's plan get applied — and then still through the §8.11 validator, the
dry-run / watch-only floors and the write guardrails.

The selection start is kept in the cache store (`planner:selected`). No store ⇒ the trial never
ends (fail-safe: rule_based keeps acting). Pure apart from that one key; never raises.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

_log = logging.getLogger(__name__)

KEY = "planner:selected"
TRIAL = timedelta(hours=72)
DEFAULT = "rule_based"
_KEEP_SECONDS = 10 * 365 * 24 * 3600.0


def _read(cache_store: Any) -> dict | None:
    try:
        raw = cache_store.get(KEY)
        if not raw:
            return None
        rec = json.loads(raw)
        since = datetime.fromisoformat(str(rec["since"]))
        if since.tzinfo is None:
            return None
        return {"mode": str(rec["mode"]), "since": since}
    except Exception:
        _log.debug("planner selection record unreadable (treated as none)", exc_info=True)
        return None


def planner_selection(cache_store: Any, selected: str | None, now: datetime,
                      registered: Iterable[str]) -> dict:
    """``{"selected", "acting", "trial_until", "reason"}`` — `acting` is what the loop applies."""
    sel = (selected or DEFAULT).strip().lower() or DEFAULT
    if sel == DEFAULT:
        if cache_store is not None and _read(cache_store) is not None:
            try:
                cache_store.set(KEY, "", 0.0)
            except Exception:
                _log.debug("planner selection reset failed", exc_info=True)
        return {"selected": sel, "acting": DEFAULT, "trial_until": None, "reason": "default"}
    if sel not in set(registered):
        return {"selected": sel, "acting": DEFAULT, "trial_until": None,
                "reason": "not_available"}
    if cache_store is None:
        return {"selected": sel, "acting": DEFAULT, "trial_until": None, "reason": "no_store"}
    rec = _read(cache_store)
    if rec is None or rec["mode"] != sel:
        rec = {"mode": sel, "since": now.astimezone(UTC)}
        try:
            cache_store.set(KEY, json.dumps({"mode": sel, "since": rec["since"].isoformat()}),
                            _KEEP_SECONDS)
        except Exception:
            _log.warning("planner selection could not be stored — staying on rule_based")
            return {"selected": sel, "acting": DEFAULT, "trial_until": None,
                    "reason": "no_store"}
    until = rec["since"] + TRIAL
    if now < until:
        return {"selected": sel, "acting": DEFAULT, "trial_until": until.isoformat(),
                "reason": "trial"}
    return {"selected": sel, "acting": sel, "trial_until": None, "reason": "live"}


__all__ = ["KEY", "TRIAL", "planner_selection"]
