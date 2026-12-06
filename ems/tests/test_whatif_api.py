"""Router tests for GET /api/counterfactual (B-69) and POST /api/whatif (B-73) — both ride the
SAME read-only `ems.replay.replay_range` engine `test_replay.py` exercises directly. Seeding here
mirrors `test_replay.py`'s own seed() pattern (HistoryStore.record + upsert_price_slots over a
synthetic winter arbitrage day) rather than importing its underscore-prefixed helpers across test
modules.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import ems.web.routes.whatif as whatif_mod
from ems.domain import RawSample
from ems.load_model import reconstruct
from ems.sources.mock import MockSource
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

UTZ = ZoneInfo("UTC")
# Anchored to real "now" (NOT a fixed calendar date, unlike test_replay.py's DB-only tests): these
# tests boot a full app via create_app/TestClient, whose maintenance loop purges history older than
# `history_retention_days` (default 90) on EVERY boot. A fixed past date would eventually (and did,
# non-deterministically, the moment "now" drifted 90+ days past it) race that purge against our own
# seeding. Days-ago-from-now keeps the seeded window forever inside the retention default.
FIRST_DAY = (datetime.now(UTC) - timedelta(days=10)).replace(
    hour=0, minute=0, second=0, microsecond=0
)
# strategy.mode is still pinned to "winter" explicitly by every seeding helper below (regardless of
# the real calendar month `FIRST_DAY` lands in) so the resolved strategy stays deterministic.


def _winter_price(i: int) -> float:
    """Cheap night (0-5h) / cheap midday (6-16h) / 0.50 evening peak (17-20h) / cheap late (21-23h)
    — the same shape as test_replay.py's `_winter_price`, an arbitrage-friendly day."""
    h = i // 4
    if h < 6:
        return 0.10
    if 17 <= h < 21:
        return 0.50
    if h >= 21:
        return 0.15
    return 0.20


def _seed_winter_days(
    db: str,
    n_days: int,
    *,
    start: datetime = FIRST_DAY,
    with_forecast: bool = True,
) -> None:
    """`n_days` consecutive flat-1kW, zero-solar days under `_winter_price` — the planner should
    strictly beat both no_battery and auto_selfuse on every one of them (mirrors
    test_replay.py's test_planner_beats_auto_on_winter_arbitrage_day).

    By default also seeds a canonical zero solar forecast (the honest winter day-ahead
    commitment): range replay / Insights require forecast coverage (#132) and must not silently
    plan without the ledger the live app writes."""

    async def go() -> None:
        store = HistoryStore(db)
        await store.init()
        for day_i in range(n_days):
            day = start + timedelta(days=day_i)
            price_rows = []
            ledger_rows = []
            issued_at = (day - timedelta(days=1)).replace(hour=18).isoformat()
            for i in range(96):
                ts = (day + timedelta(minutes=15 * i)).isoformat()
                raw = RawSample(
                    grid_power_w=1000.0,
                    solar_power_w=0.0,
                    battery_power_w=0.0,
                    ev_power_w=0.0,
                    soc_pct=0.0,
                )
                await store.record(ts, raw, reconstruct(raw))
                price_rows.append((ts, _winter_price(i)))
                ledger_rows.append((issued_at, "solar", ts, 0.0, 0.0, 0.0, "test", None, None, 1))
            await store.upsert_price_slots(price_rows)
            if with_forecast:
                await store.ledger_append(ledger_rows)

    asyncio.run(go())


def _seed_settings(db: str, values: dict) -> None:
    async def go() -> None:
        s = SettingsStore(db)
        await s.init()
        await s.set_many(values)

    asyncio.run(go())


def _app(db: str, *, token: str | None = None, with_store: bool = True):
    return create_app(
        MockSource(),
        dry_run=True,
        dev_mode="mock",
        tz=UTZ,
        store=HistoryStore(db) if with_store else None,
        settings_store=SettingsStore(db),
        web_auth_token=token,
        # Defense in depth alongside the relative FIRST_DAY above: the maintenance loop's retention
        # purge / backup both run unawaited at boot (see _maintenance_loop in api.py) and would
        # otherwise race replay_range's read of the very data we just seeded.
        history_retention_days=0,
        history_backup_keep=0,
    )


# --------------------------------------------------------------------------------------------------
# B-69 · GET /api/counterfactual
# --------------------------------------------------------------------------------------------------
def test_counterfactual_shape_and_delta_math_consistency(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 3)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        body = c.get("/api/counterfactual?days=3").json()

    assert body["days_used"] == 3
    assert body["days_skipped"] == 0
    assert body["days_missing_forecast"] == 0
    assert set(body["scenarios"].keys()) == {"no_battery", "auto_selfuse", "planner"}
    for name in ("no_battery", "auto_selfuse", "planner"):
        s = body["scenarios"][name]
        assert set(s.keys()) == {"cost_eur", "import_kwh", "export_kwh"}
        assert s["cost_eur"] is not None

    nb = body["scenarios"]["no_battery"]["cost_eur"]
    auto = body["scenarios"]["auto_selfuse"]["cost_eur"]
    planner = body["scenarios"]["planner"]["cost_eur"]
    # The planner genuinely arbitrages the cheap-night/expensive-evening spread.
    assert planner < auto <= nb + 1e-9

    deltas = body["deltas"]
    assert abs(deltas["planner_vs_no_battery"] - (nb - planner)) < 1e-6
    assert abs(deltas["planner_vs_auto"] - (auto - planner)) < 1e-6

    assert body["window"] is not None
    assert body["window"]["start"] <= body["window"]["end"]
    assert "€" in body["note"] and "3" in body["note"]


def test_counterfactual_without_forecast_is_honest_not_blank_sky(tmp_path):
    """Issue #132 AC4: history without a day-ahead solar forecast must not yield a silent
    planner-vs-auto € comparison that planned as if there was no sun."""
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2, with_forecast=False)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        body = c.get("/api/counterfactual?days=2").json()

    assert body["days_used"] == 0
    assert body["days_missing_forecast"] == 2
    assert body["deltas"]["planner_vs_no_battery"] is None
    assert body["deltas"]["planner_vs_auto"] is None
    assert "solar forecast" in body["note"].lower()


def test_counterfactual_without_a_store_is_graceful(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    with TestClient(_app(db, with_store=False)) as c:
        body = c.get("/api/counterfactual").json()
    assert body["days_used"] == 0
    assert body["days_missing_forecast"] == 0
    assert body["window"] is None
    assert body["deltas"] == {"planner_vs_no_battery": None, "planner_vs_auto": None}
    for s in body["scenarios"].values():
        assert s["cost_eur"] is None


def test_counterfactual_empty_history_is_graceful_not_fabricated(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    with TestClient(_app(db)) as c:  # store configured, but nothing recorded yet
        body = c.get("/api/counterfactual?days=5").json()
    assert body["days_used"] == 0
    assert body["scenarios"]["planner"]["cost_eur"] is None
    assert body["deltas"]["planner_vs_no_battery"] is None
    assert "not enough" in body["note"].lower() or "no " in body["note"].lower()


def test_counterfactual_is_cached_in_process_for_15_minutes(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})

    calls = {"n": 0}
    original = whatif_mod.replay_range

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "replay_range", counting)

    with TestClient(_app(db)) as c:
        first = c.get("/api/counterfactual?days=2").json()
        second = c.get("/api/counterfactual?days=2").json()

    assert calls["n"] == 1  # the second call hit the in-process cache, not a second replay
    assert first == second


def test_counterfactual_different_days_param_is_a_separate_cache_key(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 3)
    _seed_settings(db, {"strategy.mode": "winter"})

    calls = {"n": 0}
    original = whatif_mod.replay_range

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "replay_range", counting)

    with TestClient(_app(db)) as c:
        c.get("/api/counterfactual?days=2")
        c.get("/api/counterfactual?days=3")

    assert calls["n"] == 2


# --------------------------------------------------------------------------------------------------
# B-73 · POST /api/whatif
# --------------------------------------------------------------------------------------------------
def test_whatif_rejects_unknown_override_key(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        r = c.post(
            "/api/whatif",
            json={
                "overrides": {"battery.usable_kwh": 20.0},
                "days": 2,
            },
        )
    assert r.status_code == 422
    assert "battery.usable_kwh" in r.json().get("errors", {})


def test_whatif_rejects_invalid_value_for_an_allowed_key(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        r = c.post(
            "/api/whatif",
            json={
                "overrides": {"battery.min_reserve_soc": 999.0},
                "days": 2,
            },
        )
    assert r.status_code == 422
    assert "battery.min_reserve_soc" in r.json().get("errors", {})


def test_whatif_huge_reserve_override_makes_the_variant_deterministically_dearer(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 3)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        r = c.post(
            "/api/whatif",
            json={
                "overrides": {"battery.min_reserve_soc": 50.0},
                "days": 3,
            },
        )
    assert r.status_code == 200
    body = r.json()
    assert body["simulation"] is True
    assert body["days_used"] == 3
    assert body["overrides"] == {"battery.min_reserve_soc": 50.0}
    # Each seeded day starts at SoC 0% (below a 50% reserve floor), so the planner must spend the
    # cheap night charging PAST the floor before it can discharge anything into the evening peak —
    # far less effective arbitrage than the 10%-reserve default -> strictly dearer baseline/variant.
    assert body["baseline"]["cost_eur"] is not None
    assert body["variant"]["cost_eur"] is not None
    assert body["variant"]["cost_eur"] > body["baseline"]["cost_eur"]
    assert body["delta_eur"] < 0  # + = variant cheaper; here the variant is dearer
    assert len(body["per_day"]) == 3
    for row in body["per_day"]:
        assert set(row.keys()) == {"date", "baseline_eur", "variant_eur", "delta_eur"}
    assert "€" in body["note"]


def test_whatif_without_forecast_is_honest_not_blank_sky(tmp_path):
    """Issue #132 AC4: POST /api/whatif must not return a € A/B comparison when the window has
    no day-ahead solar forecast — same honesty contract as GET /api/counterfactual."""
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2, with_forecast=False)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        r = c.post(
            "/api/whatif",
            json={
                "overrides": {"planner.solar_confidence": 60.0},
                "days": 2,
            },
        )
    assert r.status_code == 200
    body = r.json()
    assert body["simulation"] is True
    assert body["days_used"] == 0
    assert body["days_missing_forecast"] == 2
    assert body["delta_eur"] is None
    assert body["per_day"] == []
    assert "solar forecast" in body["note"].lower()


def test_whatif_never_writes_settings(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        before = c.get("/api/settings").json()
        r = c.post(
            "/api/whatif",
            json={
                "overrides": {"planner.negative_price_soak": True},
                "days": 2,
            },
        )
        assert r.status_code == 200
        after = c.get("/api/settings").json()
    assert before == after  # a simulation changes nothing


def test_whatif_without_a_store_returns_503(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    with TestClient(_app(db, with_store=False)) as c:
        r = c.post("/api/whatif", json={"overrides": {}, "days": 7})
    assert r.status_code == 503


def test_whatif_defaults_days_to_seven(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 7)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db)) as c:
        r = c.post("/api/whatif", json={"overrides": {"planner.solar_confidence": 60.0}})
    assert r.status_code == 200
    assert r.json()["days"] == 7


def test_whatif_live_apply_rejects_keys_outside_the_allow_list(tmp_path):
    """#337 / F-38: confirming 'Gebruik deze knoppen live' posts /api/settings with the what-if
    header. Anything outside WHATIF_ALLOWED_KEYS is 422, including arming floors. The simulation
    route itself still writes nothing."""
    from ems.web.routes.whatif import WHATIF_ALLOWED_KEYS, prepare_whatif_live_patch

    assert "control.dry_run" not in WHATIF_ALLOWED_KEYS
    assert "control.operational" not in WHATIF_ALLOWED_KEYS
    clean, errors = prepare_whatif_live_patch({"control.dry_run": False})
    assert clean == {}
    assert "control.dry_run" in errors
    clean, errors = prepare_whatif_live_patch({
        "planner.solar_confidence": 60, "control.operational": True,
    })
    assert clean == {}
    assert "control.operational" in errors

    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})
    with TestClient(_app(db)) as c:
        before = c.get("/api/settings").json()["values"]
        sim = c.post("/api/whatif", json={
            "overrides": {"planner.solar_confidence": 60.0}, "days": 2,
        })
        assert sim.status_code == 200
        assert c.get("/api/settings").json()["values"] == before
        rejected = c.post(
            "/api/settings",
            json={"battery.usable_kwh": 20.0},
            headers={"X-EMS-Whatif-Apply": "1"},
        )
        assert rejected.status_code == 422
        assert "battery.usable_kwh" in rejected.json()["errors"]
        assert c.get("/api/settings").json()["values"]["battery.usable_kwh"] == before[
            "battery.usable_kwh"
        ]
        applied = c.post(
            "/api/settings",
            json={"planner.solar_confidence": 60},
            headers={"X-EMS-Whatif-Apply": "1"},
        )
        assert applied.status_code == 200
        assert applied.json()["values"]["planner.solar_confidence"] == 60.0
        assert applied.json()["values"]["control.dry_run"] == before["control.dry_run"]
        assert applied.json()["values"]["control.operational"] == before["control.operational"]


def test_whatif_is_not_gated_by_write_auth(tmp_path):
    # Deliberately outside _WRITE_API_PATHS (see api.py + the whatif.py module docstring): a
    # simulation changes nothing, so it stays reachable without a token even when one is set.
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 2)
    _seed_settings(db, {"strategy.mode": "winter"})

    with TestClient(_app(db, token="s3cret")) as c:
        r = c.post("/api/whatif", json={"overrides": {}, "days": 2})
    assert r.status_code != 401


# --------------------------------------------------------------------------------------------------
# UX review PR 5 · GET /api/opportunities
# --------------------------------------------------------------------------------------------------
def test_opportunities_without_a_store_is_graceful(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    with TestClient(_app(db, with_store=False)) as c:
        body = c.get("/api/opportunities").json()
    assert body["items"] == [] and body["note"] == "no_history"


def test_opportunities_replay_is_read_only_cached_and_reports_what_was_tried(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 4)
    _seed_settings(db, {"strategy.mode": "winter", "prices.export_model_confirmed": True})

    calls = {"n": 0}
    original = whatif_mod.replay_range

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "replay_range", counting)

    with TestClient(_app(db)) as c:
        before = c.get("/api/settings").json()
        first = c.get("/api/opportunities").json()
        replays = calls["n"]
        second = c.get("/api/opportunities").json()
        after = c.get("/api/settings").json()

    assert before == after  # opportunities never write settings
    assert replays >= 1 and calls["n"] == replays  # second call served from the cache
    assert first == second
    assert first["simulation"] is True and first["window_days"] == 14
    tried = {t["id"] for t in first["tried"]}
    assert {"solar_confidence_up", "solar_confidence_down", "negative_price_soak"} <= tried
    for item in first["items"]:
        assert item["kind"] in {"check", "setting"}
        if item["kind"] == "setting":
            assert item["delta_eur"] > 0 and item["simulation"] is True
            assert not any(
                k.startswith(("control.", "battery.min_reserve")) for k in item["overrides"]
            )


def test_opportunities_flags_an_unconfirmed_export_model_first(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_settings(db, {"strategy.mode": "winter"})
    with TestClient(_app(db)) as c:
        body = c.get("/api/opportunities").json()
    assert body["items"][0]["id"] == "export_model_unconfirmed"


def test_opportunities_does_not_cache_a_failed_replay(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 4)
    _seed_settings(db, {"strategy.mode": "winter", "prices.export_model_confirmed": True})
    state = {"fail": True, "n": 0}
    original = whatif_mod.replay_range

    def flaky(*args, **kwargs):
        state["n"] += 1
        if state["fail"]:
            raise RuntimeError("database is locked")
        return original(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "replay_range", flaky)
    with TestClient(_app(db)) as c:
        first = c.get("/api/opportunities").json()
        assert first["note"] == "replay_failed"
        state["fail"] = False
        second = c.get("/api/opportunities").json()
    assert second.get("note") != "replay_failed"  # retried, not served from a pinned failure


def test_opportunities_cache_invalidates_on_any_replay_setting(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed_winter_days(db, 4)
    _seed_settings(db, {"strategy.mode": "winter", "prices.export_model_confirmed": True})
    calls = {"n": 0}
    original = whatif_mod.replay_range

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "replay_range", counting)
    with TestClient(_app(db)) as c:
        c.get("/api/opportunities")
        first = calls["n"]
        # A tariff knob outside the what-if allow-list still changes every replay result.
        r = c.post("/api/settings", json={"planner.degradation_eur_per_kwh": 0.07})
        assert r.status_code == 200, r.text
        c.get("/api/opportunities")
    assert calls["n"] > first
