"""Ranked savings opportunities (UX review "Van inzicht naar lagere rekening", PR 5).

`GET /api/opportunities` answers the resident's next question after "what did I save?":
"what could I still change to pay less?". It never invents money: every € figure comes from the
SAME read-only A/B replay engine the What-if panel uses (`ems.replay`, B-73). A candidate setting
is replayed against the current settings over the last `WINDOW_DAYS` recorded days; only
candidates that would have saved money are offered, ranked by an annualised figure that is
labelled as an extrapolation ("if these days are representative").

Safety: candidates are economic knobs only. Safety floors (`battery.min_reserve_soc`) are never
suggested lower, and arming floors (`control.*`) are never touched. Nothing here writes settings;
applying a candidate goes through the existing What-if live-apply confirm (#337 / F-38).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

WINDOW_DAYS = 14
# Below this the replay window is too thin to offer anything as an opportunity.
MIN_DAYS_USED = 3
# Window delta (€) below which a candidate counts as "no real difference".
MIN_WINDOW_GAIN_EUR = 0.05
# Fewer measured days than this ⇒ the item carries confidence "low".
CONFIDENT_DAYS = 7


@dataclass(frozen=True)
class Candidate:
    id: str
    overrides: dict[str, Any]
    current: dict[str, Any]
    # Plain-language trade-off code the UI explains (None = no trade-off worth naming).
    trade_off: str | None = None


def candidates(settings: Mapping[str, Any]) -> list[Candidate]:
    """Economic what-ifs worth replaying under the current settings (never safety floors)."""
    out: list[Candidate] = []
    conf = settings.get("planner.solar_confidence")
    if isinstance(conf, (int, float)) and not isinstance(conf, bool):
        cur = float(conf)
        up = min(100.0, cur + 10.0)
        down = max(30.0, cur - 10.0)
        if up != cur:
            out.append(Candidate(
                "solar_confidence_up", {"planner.solar_confidence": up},
                {"planner.solar_confidence": cur}, trade_off="forecast_risk",
            ))
        if down != cur:
            out.append(Candidate(
                "solar_confidence_down", {"planner.solar_confidence": down},
                {"planner.solar_confidence": cur}, trade_off="buys_more",
            ))
    if settings.get("planner.negative_price_soak") is False:
        out.append(Candidate(
            "negative_price_soak", {"planner.negative_price_soak": True},
            {"planner.negative_price_soak": False},
        ))
    return out


def annualise_raw(delta_eur: float, days_used: int) -> float:
    """Linear per-year extrapolation (unrounded — used for ranking)."""
    return delta_eur / days_used * 365.0


def annualise(delta_eur: float, days_used: int) -> float:
    """Per-year extrapolation rounded to €5 so it never reads as more precise than it is.
    0 means "too small to extrapolate honestly" — the UI then shows only the window figure."""
    return float(round(annualise_raw(delta_eur, days_used) / 5.0) * 5)


def build_opportunities(
    settings: Mapping[str, Any],
    run_whatif: Callable[[dict[str, Any]], Mapping[str, Any]],
) -> dict[str, Any]:
    """Assemble the ranked list. `run_whatif(overrides)` returns a `/api/whatif`-shaped payload
    (`delta_eur`, `days_used`); injected so the ranking is unit-testable without a history DB."""
    items: list[dict[str, Any]] = []
    tried: list[dict[str, Any]] = []
    errors = 0
    compared = 0  # candidates with enough replayed days to be a real comparison

    if settings.get("prices.export_model_confirmed") is not True:
        # Every € figure depends on how export is paid — confirming it comes first.
        items.append({
            "id": "export_model_unconfirmed",
            "kind": "check",
            "annual_eur": None,
            "action": "settings:prices",
        })

    for cand in candidates(settings):
        try:
            result = run_whatif(cand.overrides)
        except Exception:  # a failed replay must not take the whole list down
            errors += 1
            tried.append({"id": cand.id, "delta_eur": None, "days_used": 0, "error": True,
                          "reason": "error"})
            continue
        delta = result.get("delta_eur")
        days_used = int(result.get("days_used") or 0)
        entry: dict[str, Any] = {"id": cand.id, "delta_eur": delta, "days_used": days_used}
        tried.append(entry)
        if not isinstance(delta, (int, float)) or days_used < MIN_DAYS_USED:
            entry["reason"] = "too_few_days"
            continue
        compared += 1
        if delta < MIN_WINDOW_GAIN_EUR:
            entry["reason"] = "loss" if delta <= -MIN_WINDOW_GAIN_EUR else "no_difference"
            continue
        entry["reason"] = "offered"
        items.append({
            "id": cand.id,
            "kind": "setting",
            "overrides": cand.overrides,
            "current": cand.current,
            "window_days": WINDOW_DAYS,
            "days_used": days_used,
            "delta_eur": round(float(delta), 2),
            "annual_eur": annualise(float(delta), days_used),
            "_rank": annualise_raw(float(delta), days_used),
            "confidence": "ok" if days_used >= CONFIDENT_DAYS else "low",
            "trade_off": cand.trade_off,
            "simulation": True,
        })

    # Checks first (they change how every € is computed), then by annual € descending.
    items.sort(key=lambda it: (it["kind"] != "check", -(it.get("_rank") or 0.0)))
    # Of two opposite moves on the same knob, keep only the better one (never "raise AND lower").
    seen_knobs: set[str] = set()
    ranked: list[dict[str, Any]] = []
    for it in items:
        knob = next(iter(it.get("overrides") or {}), None)
        if knob is not None:
            if knob in seen_knobs:
                for t in tried:
                    if t["id"] == it["id"]:
                        t["reason"] = "superseded"  # a gain, but the opposite move gained more
                continue
            seen_knobs.add(knob)
        it.pop("_rank", None)
        ranked.append(it)

    # Why the list may be empty — so the UI never claims "already best" without a comparison.
    note: str | None = None
    if not any(it["kind"] == "setting" for it in ranked):
        if errors and compared == 0:
            note = "replay_failed"
        elif compared == 0:
            note = "insufficient_history"
        else:
            note = "no_gain"

    out: dict[str, Any] = {
        "window_days": WINDOW_DAYS,
        "items": ranked,
        "tried": tried,
        "simulation": True,
        "errors": errors,
    }
    if note:
        out["note"] = note
    return out
