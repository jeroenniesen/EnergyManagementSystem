from ems.opportunities import annualise, build_opportunities, candidates

BASE = {
    "planner.solar_confidence": 80.0,
    "planner.negative_price_soak": False,
    "prices.export_model_confirmed": True,
    "battery.min_reserve_soc": 10.0,
}


def _runner(deltas: dict[str, tuple[float | None, int]]):
    calls: list[dict] = []

    def run(overrides: dict) -> dict:
        calls.append(overrides)
        key, value = next(iter(overrides.items()))
        delta, days = deltas.get(f"{key}={value}", (0.0, 14))
        return {"delta_eur": delta, "days_used": days}

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_candidates_never_lower_safety_floors_or_touch_arming():
    keys = {k for c in candidates(BASE) for k in c.overrides}
    assert "battery.min_reserve_soc" not in keys
    assert not any(k.startswith("control.") for k in keys)
    assert keys <= {"planner.solar_confidence", "planner.negative_price_soak"}


def test_candidates_respect_bounds_and_current_values():
    ids = {c.id for c in candidates({**BASE, "planner.solar_confidence": 100.0,
                                      "planner.negative_price_soak": True})}
    assert ids == {"solar_confidence_down"}
    ids = {c.id for c in candidates({**BASE, "planner.solar_confidence": 30.0})}
    assert "solar_confidence_down" not in ids


def test_only_gains_are_offered_ranked_by_annual_and_labelled_as_simulation():
    run = _runner({
        "planner.solar_confidence=90.0": (1.40, 14),
        "planner.solar_confidence=70.0": (-0.60, 14),
        "planner.negative_price_soak=True": (0.70, 14),
    })
    out = build_opportunities(BASE, run)
    assert [it["id"] for it in out["items"]] == ["solar_confidence_up", "negative_price_soak"]
    top = out["items"][0]
    assert top["delta_eur"] == 1.4
    assert top["annual_eur"] == annualise(1.4, 14) == 35.0
    assert top["simulation"] is True and top["confidence"] == "ok"
    assert top["trade_off"] == "forecast_risk"
    # Everything that was tried is reported (explainability), including the losing move.
    assert {t["id"] for t in out["tried"]} == {
        "solar_confidence_up", "solar_confidence_down", "negative_price_soak"}


def test_thin_windows_and_tiny_gains_are_not_opportunities():
    run = _runner({
        "planner.solar_confidence=90.0": (2.0, 2),     # too few days
        "planner.solar_confidence=70.0": (0.01, 14),   # no real difference
        "planner.negative_price_soak=True": (0.30, 5),  # offered, but low confidence
    })
    out = build_opportunities(BASE, run)
    assert [it["id"] for it in out["items"]] == ["negative_price_soak"]
    assert out["items"][0]["confidence"] == "low"


def test_opposite_moves_on_one_knob_keep_only_the_better():
    run = _runner({
        "planner.solar_confidence=90.0": (0.40, 14),
        "planner.solar_confidence=70.0": (0.90, 14),
    })
    ids = [it["id"] for it in build_opportunities(BASE, run)["items"]]
    assert ids == ["solar_confidence_down"]


def test_unconfirmed_export_model_comes_first_and_failures_do_not_break_the_list():
    def run(overrides: dict) -> dict:
        if "planner.negative_price_soak" in overrides:
            raise RuntimeError("replay failed")
        return {"delta_eur": 3.0, "days_used": 14}

    out = build_opportunities({**BASE, "prices.export_model_confirmed": False}, run)
    assert out["items"][0]["id"] == "export_model_unconfirmed"
    assert out["items"][0]["annual_eur"] is None
    assert any(t.get("error") for t in out["tried"])


def test_note_explains_an_empty_list_truthfully():
    # No comparison possible (too few days) is NOT "already best".
    out = build_opportunities(BASE, _runner({k: (1.0, 2) for k in (
        "planner.solar_confidence=90.0", "planner.solar_confidence=70.0",
        "planner.negative_price_soak=True")}))
    assert out["items"] == [] and out["note"] == "insufficient_history"
    assert {t["reason"] for t in out["tried"]} == {"too_few_days"}

    def boom(overrides):
        raise RuntimeError("db locked")

    out = build_opportunities(BASE, boom)
    assert out["note"] == "replay_failed" and out["errors"] == 3

    out = build_opportunities(BASE, _runner({}))  # every candidate compared, all ≈ €0
    assert out["note"] == "no_gain"
    assert {t["reason"] for t in out["tried"]} == {"no_difference"}


def test_tried_reasons_mark_losses_and_superseded_gains():
    run = _runner({
        "planner.solar_confidence=90.0": (0.40, 14),
        "planner.solar_confidence=70.0": (0.90, 14),
        "planner.negative_price_soak=True": (-0.30, 14),
    })
    reasons = {t["id"]: t["reason"] for t in build_opportunities(BASE, run)["tried"]}
    assert reasons == {
        "solar_confidence_down": "offered",
        "solar_confidence_up": "superseded",
        "negative_price_soak": "loss",
    }


def test_ranking_uses_the_unrounded_yearly_figure():
    # Both round to €5/yr; the larger raw gain must still rank first.
    run = _runner({
        "planner.solar_confidence=90.0": (0.15, 14),   # ≈ 3.9 → 5
        "planner.solar_confidence=70.0": (-1.0, 14),
        "planner.negative_price_soak=True": (0.25, 14),  # ≈ 6.5 → 5
    })
    ids = [it["id"] for it in build_opportunities(BASE, run)["items"]]
    assert ids == ["negative_price_soak", "solar_confidence_up"]
