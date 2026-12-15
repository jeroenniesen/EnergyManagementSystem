"""End of saldering on 1 Jan 2027 (homeowner review gap 1): notice, automatic switch, API guard,
2027 energy tax and the battery tax refund in trading."""
import asyncio
from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from ems import saldering
from ems.clock import FrozenClock
from ems.planner.trading import TradingConfig, score_t_plan, trading_config_from_settings
from ems.settings import effective_settings
from ems.sources.mock import MockSource
from ems.storage.settings import SettingsStore
from ems.web.api import create_app


class _Notifier:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send(self, key, title, body, *, dedupe_key=None, **_):
        if any(d == dedupe_key for _, d in self.sent):
            return None
        self.sent.append((key, dedupe_key))
        return len(self.sent)


class _Store:
    def __init__(self, data=None):
        self.data = dict(data or {})

    async def set_many(self, items):
        self.data.update(items)


class _Audit:
    def __init__(self):
        self.rows = []

    async def append(self, ts, category, message, detail):
        self.rows.append((category, detail))


def _run(today, model="net_metering"):
    cache = {"prices.export_price_model": model}
    store, state, notifier, audit = _Store(cache), _Store(), _Notifier(), _Audit()

    async def reload():
        cache.update(store.data)

    out = asyncio.run(saldering.run_transition(
        today=today, settings_cache=cache, settings_store=store, state_store=state,
        notifier=notifier, audit_store=audit, now=datetime(2027, 1, 1, 0, 5, tzinfo=UTC),
        on_settings_changed=reload,
    ))
    return out, cache, state, notifier, audit


def test_no_notice_more_than_two_weeks_before():
    out, cache, _, notifier, _ = _run(date(2026, 12, 13))
    assert out is None and notifier.sent == []
    assert cache["prices.export_price_model"] == "net_metering"


def test_notice_in_the_last_two_weeks_once():
    out, _, _, notifier, _ = _run(date(2026, 12, 20))
    assert out == "notice"
    assert notifier.sent == [("saldering_ending", "saldering_ending:2027")]


def test_switch_on_the_date_writes_stamp_audit_and_notification():
    out, cache, state, notifier, audit = _run(date(2027, 1, 1))
    assert out == "switched"
    assert cache["prices.export_price_model"] == "spot_minus_tax"
    assert cache["prices.export_model_confirmed"] is False  # the banner asks dynamic vs fixed
    assert state.data[saldering.SWITCHED_AT_KEY].startswith("2027-01-01")
    assert audit.rows[0][1]["event"] == "saldering_switch"
    assert notifier.sent[0][0] == "saldering_switched"


def test_dynamic_and_fixed_households_are_untouched():
    for model in ("spot_minus_tax", "fixed"):
        out, cache, _, notifier, _ = _run(date(2027, 1, 2), model=model)
        assert out is None and notifier.sent == []
        assert cache["prices.export_price_model"] == model


def test_export_change_phases():
    s = {"prices.export_price_model": "net_metering"}
    up = saldering.export_change(s, date(2026, 12, 20))
    assert up["phase"] == "upcoming" and up["will_switch"] is True and up["days_left"] == 12
    assert up["energy_tax_eur_per_kwh"] == 0.1065
    assert saldering.export_change({}, date(2026, 12, 20))["will_switch"] is False
    sw = saldering.export_change({"prices.export_price_model": "spot_minus_tax"}, date(2027, 1, 3),
                                 switched_at="2027-01-01T00:05:00+00:00")
    assert sw["phase"] == "switched" and sw["show_on_home"] is True
    assert saldering.export_change({}, date(2027, 1, 2))["phase"] == "ended"
    assert saldering.export_change({}, date(2027, 2, 1)) is None


def test_energy_tax_default_and_one_off_legacy_migration():
    assert effective_settings({})["prices.energy_tax_eur_per_kwh"] == 0.1065
    first = saldering.tax_migration_writes({"prices.energy_tax_eur_per_kwh": 0.13})
    assert first == {saldering.TAX_MIGRATED_KEY: True, "prices.energy_tax_eur_per_kwh": 0.1065}
    # A hand-typed value stays, and after the marker a later deliberate 0.13 is kept too.
    assert saldering.tax_migration_writes({"prices.energy_tax_eur_per_kwh": 0.12}) == {}
    assert saldering.tax_migration_writes({}) == {}
    assert saldering.tax_migration_writes(
        {saldering.TAX_MIGRATED_KEY: True, "prices.energy_tax_eur_per_kwh": 0.13}) == {}
    # The read path never rewrites (replay / what-if overrides keep their value).
    assert effective_settings({"prices.energy_tax_eur_per_kwh": 0.13})[
        "prices.energy_tax_eur_per_kwh"] == 0.13


def test_days_before_the_switch_keep_saldering():
    f = saldering.model_for_day
    assert f("spot_minus_tax", "2026-12-31", switched_from="net_metering") == "net_metering"
    assert f("spot_minus_tax", "2027-01-01", switched_from="net_metering") == "spot_minus_tax"
    assert f("spot_minus_tax", "2026-12-31", switched_from=None) == "spot_minus_tax"
    assert f("fixed", date(2026, 6, 1), switched_from="net_metering") == "net_metering"


def test_after_the_date_a_pending_switch_never_says_nothing_changes():
    c = saldering.export_change({"prices.export_price_model": "net_metering"}, date(2027, 1, 1))
    assert c["phase"] == "upcoming" and c["will_switch"] is True and c["days_left"] == 0


def test_schema_disables_net_metering_after_the_date():
    schema = [{"key": "prices.export_price_model", "disabled_options": []}, {"key": "x"}]
    assert saldering.net_metering_disabled(schema, date(2026, 12, 31)) is schema
    after = saldering.net_metering_disabled(schema, date(2027, 1, 1))
    assert after[0]["disabled_options"] == ["net_metering"]
    assert schema[0]["disabled_options"] == []  # input not mutated


def test_battery_tax_refund_adds_tax_back_on_bought_kwh_only():
    t0 = datetime(2027, 1, 5, 3, tzinfo=UTC)
    t1 = datetime(2027, 1, 5, 18, tzinfo=UTC)
    spot, imp = {t1: 0.40}, {t0: 0.15, t1: 0.40}
    base = TradingConfig(enabled=True, export_price_model="spot_minus_tax")
    refund = TradingConfig(enabled=True, export_price_model="spot_minus_tax",
                           battery_tax_refund=True)
    kw = dict(export_ac_kwh=1.0, charge_dc_kwh=1.2)
    no = score_t_plan({t0}, {t1}, spot, imp, base, **kw)
    yes = score_t_plan({t0}, {t1}, spot, imp, refund, **kw)
    assert round(yes - no, 4) == round(base.energy_tax_eur_per_kwh * 1.0, 4)
    # Energy that was already stored (no purchase) gets no refund.
    only_stored = (score_t_plan(set(), {t1}, spot, imp, refund, export_ac_kwh=1.0,
                                charge_dc_kwh=0.0)
                   - score_t_plan(set(), {t1}, spot, imp, base, export_ac_kwh=1.0,
                                  charge_dc_kwh=0.0))
    assert abs(only_stored) < 1e-9
    assert trading_config_from_settings({"prices.battery_tax_refund": True}).battery_tax_refund


def test_refund_lets_trading_pick_a_slot_that_only_pays_without_double_tax():
    from ems.planner.trading import _build_path_t
    from ems.sources.prices import PriceSlot

    day = datetime(2027, 1, 5, tzinfo=UTC)
    prices = [PriceSlot(day.replace(hour=h, minute=m), 0.20 if h < 6 else (0.39 if h == 18 else
              0.30)) for h in range(24) for m in (0, 15, 30, 45)]
    kw = dict(enabled=True, export_price_model="spot_minus_tax", daily_min_savings_eur=0.0,
              min_export_kwh=0.5, charge_slots=8, discharge_slots=4)
    now = day.replace(hour=0, minute=1)
    plan, _, _, why = _build_path_t(prices, now, TradingConfig(**kw), soc_pct=10.0)
    assert plan is None and "break-even" in why
    plan2, t_eur, _, _ = _build_path_t(
        prices, now, TradingConfig(**kw, battery_tax_refund=True), soc_pct=10.0)
    assert plan2 is not None and t_eur > 0


def _app(tmp_path, when):
    return create_app(MockSource(), dry_run=True, dev_mode="mock",
                      settings_store=SettingsStore(str(tmp_path / "ems.sqlite")),
                      clock=FrozenClock(when))


def test_api_refuses_net_metering_after_the_date(tmp_path):
    with TestClient(_app(tmp_path, datetime(2027, 1, 2, 12, tzinfo=UTC))) as c:
        r = c.post("/api/settings", json={"prices.export_price_model": "net_metering"})
        assert r.status_code == 422 and r.json()["detail"] == "saldering_ended"
        ok = c.post("/api/settings", json={"prices.export_price_model": "fixed"})
        assert ok.status_code == 200


def test_dashboard_carries_export_change_in_window_only(tmp_path):
    with TestClient(_app(tmp_path, datetime(2026, 12, 20, 12, tzinfo=UTC))) as c:
        body = c.get("/api/dashboard").json()
        assert body["export_change"]["phase"] == "upcoming"
    with TestClient(_app(tmp_path, datetime(2027, 3, 1, 12, tzinfo=UTC))) as c:
        assert "export_change" not in c.get("/api/dashboard").json()
