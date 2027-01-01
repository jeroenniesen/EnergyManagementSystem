"""Contract boundaries, split prices and supplier reconciliation, without a live account."""
import asyncio
import sqlite3
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.bill_check import check_bill
from ems.feed_in import HISTORY, KEYS, NL, TIBBER_MARKUP, FeedIn, on_day, remember
from ems.finance import day_finance, day_vs_auto
from ems.planner.trading import TradingConfig, _build_path_t
from ems.replay import ReplayConfig
from ems.saldering import run_transition
from ems.settings import effective_settings
from ems.sources.prices import PriceSlot
from ems.sources.tibber import _deserialize_slots, _serialize_slots, parse_price_info
from ems.sources.tibber_usage import DayUsage, summarize
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web.routes.tibber import build_router

START = datetime(2026, 12, 31, 23, tzinfo=UTC)
TERMS = {
    "prices.export_price_model": "net_metering",
    "prices.supplier": "tibber",
    "prices.supplier_markup_eur_per_kwh": .0248,
    "prices.energy_tax_eur_per_kwh": .1065,
    "grid_fees.export_fee_eur_per_kwh": .0248,
}


@pytest.mark.parametrize("price", [.061, 0, -.05])
def test_local_boundary_and_no_double_deduction(price):
    policy = FeedIn.from_settings(TERMS)
    assert policy.quote(.20511, START - timedelta(seconds=1), price)[1] == "net_metering"
    assert policy.quote(.20511, START, price) == (price, "market")
    estimated, source = policy.quote(.20511, START)
    assert estimated == pytest.approx(.061) and source == "estimate"
    fee = FeedIn.from_settings(TERMS | {"grid_fees.export_fee_eur_per_kwh": .0348})
    assert fee.quote(.20511, START, price)[0] == pytest.approx(price - .01)
    fixed = FeedIn.from_settings(TERMS | {"prices.fixed_feed_in_eur_per_kwh": .08}, "fixed")
    assert fixed.quote(.20511, START, price) == (.08, "fixed")


def test_no_trade_on_missing_market_component():
    slots = [PriceSlot(START, .20511)]
    config = TradingConfig(enabled=True, feed_in=FeedIn.from_settings(TERMS))
    plan, _, _, reason = _build_path_t(slots, START, config, soc_pct=80)
    assert plan is None and "beursprijs" in reason


def test_cache_roundtrip_preserves_import_if_split_invalid():
    entries = [dict(startsAt=(START + timedelta(minutes=15*i)).isoformat(),
                    total=.20511, energy=value, tax=.14411)
               for i, value in enumerate([.061, None, False, float("nan"), .099])]
    data = {"viewer": {"homes": [{"currentSubscription": {"priceInfo": {"today": entries}}}]}}
    slots = _deserialize_slots(_serialize_slots(parse_price_info(data)))
    assert [s.eur_per_kwh for s in slots] == [.20511] * 5
    assert [s.market_eur_per_kwh for s in slots] == [.061, None, None, None, None]


def test_upgrade_old_price_table_and_retain_matching_components(tmp_path):
    path = str(tmp_path / "ems.sqlite")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE price_slots (start_ts TEXT PRIMARY KEY, eur_per_kwh REAL)")
        db.execute("INSERT INTO price_slots VALUES (?, ?)", (START.isoformat(), .20511))

    async def verify():
        store = HistoryStore(path)
        await store.init()
        await store.init()
        stamp = START.isoformat()

        async def read():
            return (await store.prices_between(stamp, (START + timedelta(hours=1)).isoformat()))[0]

        assert (await read()).get("market_eur_per_kwh") is None
        await store.upsert_price_slots([(stamp, .20511, .061, .14411)])
        await store.upsert_price_slots([(stamp, .20511)])
        assert (await read())["market_eur_per_kwh"] == .061
        await store.upsert_price_slots([(stamp, .21)])
        assert (await read()).get("market_eur_per_kwh") is None
    asyncio.run(verify())


def test_prior_contract_survives_settings_changes_and_restart():
    settings = effective_settings(TERMS)
    change = {"prices.export_price_model": "fixed"}
    journal = remember(settings, change, date(2026, 12, 31))
    updated = effective_settings(TERMS | change | {HISTORY: journal})
    assert on_day(updated, "2026-12-31")["prices.export_price_model"] == "net_metering"
    assert on_day(updated, "2027-01-01")["prices.export_price_model"] == "fixed"
    change2 = {"prices.fixed_feed_in_eur_per_kwh": .085}
    later = remember(updated, change2, date(2027, 2, 1))
    later["2027-01-10"] = {"control.operational": True}
    final = effective_settings(TERMS | change | change2 | {HISTORY: later})
    assert "2027-01-10" not in final[HISTORY]
    assert on_day(final, "2027-01-12")["prices.fixed_feed_in_eur_per_kwh"] != .085
    assert on_day(final, "2027-02-01")["prices.fixed_feed_in_eur_per_kwh"] == .085


def test_finance_and_provenance():
    raw = [{"ts": START.isoformat(), "grid_power_w": -4000, "battery_power_w": 0}]
    row = {"start_ts": START.isoformat(), "eur_per_kwh": .20511}
    args = dict(day="2027-01-01", feed_in=FeedIn.from_settings(TERMS))
    assert day_finance(raw, [row], **args).export_basis == "estimate"
    day = day_finance(raw, [row | {"market_eur_per_kwh": .061}], **args)
    assert day.export_basis == "market"
    assert day.export_credit_eur == pytest.approx(.061)


def test_partial_or_unconfirmed_never_counts_as_zero():
    days = [DayUsage(f"2027-01-0{i}", 10, 3, 1, None if i == 1 else .08) for i in range(1, 5)]
    finance = [dict(day=d.day, has_data=True, provisional=i == 2, sample_coverage=.99,
                    price_coverage=1, grid_import_kwh=10, grid_export_kwh=1,
                    import_cost_eur=3, export_credit_eur=.09, export_basis="estimate")
               for i, d in enumerate(days)]
    assert summarize(days, 4)["net_eur"] is None
    assert check_bill(days, finance, "2027-01-04") == {
        "matched": 0, "excluded": {"supplier": 1, "tariff": 1, "coverage": 1, "open": 1}}


def test_bill_route_matches_only_closed_days_with_both_readings():
    now = datetime(2027, 1, 3, 12, tzinfo=NL)
    app = FastAPI()
    ctx = SimpleNamespace(settings_cache={"prices.tibber_token": "test"}, site_tz=NL)
    usage = SimpleNamespace(days=lambda *_: [
        DayUsage("2027-01-01", 10, 3, 1, -.02), DayUsage("2027-01-02", 10, 3, 0, 0),
        DayUsage("2027-01-03", 2, .5, 0, 0)])

    async def local(start, stop, clock):
        assert start.date() == date(2027, 1, 1) and stop == now.replace(hour=0)
        return [dict(day="2027-01-01", has_data=True, provisional=False, sample_coverage=.98,
                     price_coverage=1, grid_import_kwh=10, grid_export_kwh=1, import_cost_eur=3,
                     export_credit_eur=-.01, export_basis="market")]

    app.include_router(build_router(
        ctx, usage_reader=usage, clock=lambda: now, finance_window=local))
    with TestClient(app) as client:
        check = client.get("/api/tibber/bill?period=month").json()["comparison"]
    assert check["matched"] == check["export_days"] == 1
    assert check["excluded"] == {"coverage": 1, "open": 1}
    assert check["tibber"]["net_eur"] == 3.02 and check["difference_eur"] == -.01


def test_zero_production_with_missing_profit_is_not_a_missing_meter():
    no_feed = DayUsage("2027-01-01", 20, 6, 0, None)
    assert summarize([no_feed], 1)["net_eur"] == 6
    unknown = DayUsage("2027-01-01", 20, 6, None, None)
    assert summarize([unknown], 1)["net_eur"] is None


def test_auto_transition_saves_previous_contract_for_replay(tmp_path):
    async def verify():
        store = SettingsStore(str(tmp_path / "ems.sqlite"))
        await store.init()
        await store.set_many(TERMS | {"grid_fees.import_fee_eur_per_kwh": .02})
        previous = effective_settings(await store.all())
        result = await run_transition(today=date(2027, 1, 2), settings_cache=previous,
                                      settings_store=store, state_store=None, notifier=None)
        assert result == "switched"
        settings = await store.all()
        assert set(settings[HISTORY]) == {"2027-01-01"}
        cfg = ReplayConfig.from_settings(settings)
        assert cfg.for_day("2026-12-31").feed_in.model == "net_metering"
        assert cfg.for_day("2026-12-31").extra_import == .02
        assert cfg.for_day("2027-01-01").feed_in.model == "spot_minus_tax"
    asyncio.run(verify())


def test_settings_api_saves_prior_contract_without_control_or_credentials(tmp_path):
    from ems.clock import FrozenClock
    from ems.sources.mock import MockSource
    from ems.web.api import create_app

    store = SettingsStore(str(tmp_path / "ems.sqlite"))
    now = datetime(2027, 2, 1, 0, 5, tzinfo=NL)
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", settings_store=store,
                     clock=FrozenClock(now), tz=NL)
    with TestClient(app) as client:
        for value in (.08, .10):
            response = client.post("/api/settings", json={
                "prices.export_price_model": "fixed", "prices.fixed_feed_in_eur_per_kwh": value})
            assert response.status_code == 200
            assert HISTORY not in response.json()["values"]
    stored = asyncio.run(store.all())
    assert set(stored[HISTORY]) == {"2027-02-01"}
    previous = stored[HISTORY]["2027-02-01"]
    assert previous["prices.export_price_model"] == "spot_minus_tax"
    assert "prices.tibber_token" not in previous and "control.operational" not in previous
    assert stored["prices.fixed_feed_in_eur_per_kwh"] == .10


def test_feed_in_weights_each_quarter_by_directional_energy_across_dst_fold():
    # 02:00 occurs twice in Amsterdam. Keep the two physical quarters separate.
    first = datetime(2027, 10, 31, 0, tzinfo=UTC)
    stamps = [(first + timedelta(minutes=15 * i)).isoformat() for i in range(5)]
    raw = [{"ts": t, "grid_power_w": power, "battery_power_w": 0}
           for t, power in zip(stamps, [-4000, 0, 0, 0, -1000], strict=True)]
    prices = [{"start_ts": t, "eur_per_kwh": .25, "market_eur_per_kwh": spot}
              for t, spot in zip(stamps, [.10, .20, .20, .20, -.04], strict=True)]
    actual = day_finance(raw, prices, day="2027-10-31", feed_in=FeedIn.from_settings(TERMS))
    assert actual.grid_export_kwh == pytest.approx(1.25)
    assert actual.export_credit_eur == pytest.approx(.09)


def test_second_edit_before_new_year_preserves_earlier_months():
    today = date(2026, 12, 31)
    settings = effective_settings(TERMS)
    switch = {"prices.export_price_model": "spot_minus_tax"}
    journal = remember(settings, switch, today)
    updated = effective_settings(TERMS | switch | {HISTORY: journal})
    change = {"grid_fees.export_fee_eur_per_kwh": .04}
    updated[HISTORY] = remember(updated, change, today)
    updated.update(change)
    restored = effective_settings(updated)
    for day in ("2026-06-01", "2026-12-31"):
        prior = on_day(restored, day)
        assert prior["prices.export_price_model"] == "net_metering"
        assert prior["grid_fees.export_fee_eur_per_kwh"] == .0248
        assert ReplayConfig.from_settings(restored).for_day(day).feed_in.model == "net_metering"
    assert on_day(restored, "2027-01-01")["grid_fees.export_fee_eur_per_kwh"] == .04


@pytest.mark.parametrize("supplier", ["", "tibber"])
@pytest.mark.parametrize("spot", [.061, 0, -.05])
def test_tibber_estimate_takes_the_purchase_fee_out(supplier, spot):
    # An install upgraded in January has earlier days without a split. The stored preset markup
    # may still be the outdated 0.018.
    settings = effective_settings({
        "prices.supplier": supplier, "prices.supplier_markup_eur_per_kwh": .018,
        "grid_fees.export_fee_eur_per_kwh": .018 if supplier else 0.0})
    total = 1.21 * spot + TIBBER_MARKUP + .1065
    value, source = FeedIn.from_settings(settings).quote(total, START)
    assert value == pytest.approx(spot) and source == "estimate"


def test_other_suppliers_keep_their_own_markup_in_the_estimate():
    settings = effective_settings({
        "prices.supplier": "other", "prices.supplier_markup_eur_per_kwh": .03,
        "grid_fees.export_fee_eur_per_kwh": .03})
    total = 1.21 * .061 + .03 + .1065
    assert FeedIn.from_settings(settings).quote(total, START)[0] == pytest.approx(.061)


def test_published_dutch_tibber_split_is_the_bare_market_price():
    # Two real Dutch quarters (community.home-assistant.io/t/485842, 15 March 2024). The total rises
    # 1.21 times as fast as `energy`, and what remains is the 2024 energy tax plus Tibber's fee. So
    # `energy` excludes VAT and the fee.
    low, high = (.0461, .2092), (.0479, .2114)
    assert (high[1] - low[1]) / (high[0] - low[0]) == pytest.approx(1.21, abs=.07)
    assert low[1] - 1.21 * low[0] - 1.21 * .1088 == pytest.approx(.0218, abs=.0002)


# --- energy-tax refund on grid power that was stored and fed back (from 2027) ---------------------

REFUND = TERMS | {"prices.export_price_model": "spot_minus_tax", "prices.battery_tax_refund": True}


def _refund_day(steps, start=START, terms=REFUND, soc=10):
    """One hour per step: (grid_w, battery_w, solar_w), priced at 20 ct with a 6.1 ct market."""
    slots = [start + timedelta(minutes=15 * i) for i in range(4 * len(steps))]
    raw = [{"ts": t.isoformat(), "grid_power_w": g, "battery_power_w": b, "solar_power_w": s,
            "soc_pct": soc} for t, (g, b, s) in zip(
                slots, [x for x in steps for _ in range(4)], strict=True)]
    prices = [{"start_ts": t.isoformat(), "eur_per_kwh": .20, "market_eur_per_kwh": .061}
              for t in slots]
    args = dict(day="2027-01-01", feed_in=FeedIn.from_settings(terms))
    return day_finance(raw, prices, **args), day_vs_auto(raw, prices, **args)


@pytest.mark.parametrize("steps,kwh", [
    ([(3000, -3000, 0), (-2000, 2000, 0)], 2.0),     # bought, stored, all fed back
    ([(3000, -3000, 0), (-500, 2000, 0)], 0.5),      # 1.5 kWh went to the home
    ([(3000, -3000, 0), (-3000, 3000, 0)], 2.7),     # never more than came out after loss
    ([(0, -3000, 3000), (-2000, 2000, 0)], 0.0),     # own solar was never taxed
    ([(0, 0, 0), (-2000, 2000, 0)], 0.0),            # origin unknown (charged before midnight)
    ([(1000, -3000, 2000), (-2700, 2700, 0)], 0.9),  # one third of the charge was bought
    ([(3000, -3000, 0), (-4000, 2000, 2000)], 2.0),  # solar exported alongside earns nothing
    ([(-2000, 2000, 0), (3000, -3000, 0)], 0.0),     # exported before it was bought
])
def test_refund_covers_only_bought_power_that_was_fed_back(steps, kwh):
    day, auto = _refund_day(steps)
    plain, plain_auto = _refund_day(steps, terms=REFUND | {"prices.battery_tax_refund": False})
    eur = kwh * .1065
    assert day.tax_refund_eur == pytest.approx(eur)
    assert plain.tax_refund_eur is None and "tax_refund_eur" not in plain.to_dict()
    assert plain.grid_cost_eur - day.grid_cost_eur == pytest.approx(eur)
    assert day.saved_eur - plain.saved_eur == pytest.approx(eur)
    assert day.baseline_cost_eur == plain.baseline_cost_eur
    assert day.grid_cost_eur == pytest.approx(
        day.import_cost_eur - day.export_credit_eur - day.tax_refund_eur)
    assert day.saved_eur == pytest.approx(
        day.solar_self_use_eur + day.avoided_expensive_eur + day.battery_contribution_eur)
    # Only the measured side earns it; the simulated default never buys to store.
    assert plain_auto.actual_cost_eur - auto.actual_cost_eur == pytest.approx(eur)
    assert auto.auto_cost_eur == plain_auto.auto_cost_eur


def test_no_refund_before_net_metering_ended():
    steps = [(3000, -3000, 0), (-2000, 2000, 0)]
    assert _refund_day(steps, start=START - timedelta(days=1))[0].tax_refund_eur == 0


def test_switching_the_refund_on_leaves_earlier_days_alone():
    before = effective_settings(REFUND | {"prices.battery_tax_refund": False})
    change = {"prices.battery_tax_refund": True}
    after = before | change | {HISTORY: remember(before, change, date(2027, 2, 1))}
    assert on_day(after, "2027-01-31")["prices.battery_tax_refund"] is False
    assert on_day(after, "2027-02-01")["prices.battery_tax_refund"] is True
    off = after | {"prices.battery_tax_refund": False}
    off[HISTORY] = remember(after, {"prices.battery_tax_refund": False}, date(2027, 3, 1))
    assert on_day(effective_settings(off), "2027-02-15")["prices.battery_tax_refund"] is True


def test_charge_of_unknown_origin_leaves_the_battery_first():
    # 2 kWh above the reserve at midnight, 3 kWh bought, 3 kWh fed back.
    day, auto = _refund_day([(3000, -3000, 0), (-3000, 3000, 0)], soc=10 + 200 / 10.8)
    assert day.tax_refund_eur == pytest.approx((3 - 2 * .9 ** .5) * .1065)
    assert day.tax_refund_eur > 0 and auto.has_sim
    # Without a usable reading the battery may have been full.
    assert _refund_day([(3000, -3000, 0), (-3000, 3000, 0)], soc=0)[0].tax_refund_eur == 0


def test_contract_history_of_0_47_survives_the_new_term(tmp_path):
    """0.47.0 stored snapshots without the refund term and drops any that have an unknown one."""
    path = str(tmp_path / "ems.sqlite")
    now = effective_settings({"prices.export_price_model": "fixed",
                              "prices.fixed_feed_in_eur_per_kwh": .05})
    old = {k: now[k] for k in KEYS if k != "prices.battery_tax_refund"}
    store = SettingsStore(path)
    asyncio.run(store.init())
    asyncio.run(store.set_many({"prices.export_price_model": "fixed",
                                "prices.fixed_feed_in_eur_per_kwh": .12,
                                HISTORY: {"2026-12-25": old}}))
    loaded = effective_settings(asyncio.run(store.all()))
    assert on_day(loaded, "2026-12-20")["prices.fixed_feed_in_eur_per_kwh"] == .05
    assert ReplayConfig.from_settings(loaded).for_day("2026-12-20").feed_in.fixed == .05

    from ems.sources.mock import MockSource
    from ems.web.api import create_app

    app = create_app(MockSource(), dry_run=True, dev_mode="mock", settings_store=store)
    with TestClient(app) as client:
        assert client.post("/api/settings", json={
            "prices.fixed_feed_in_eur_per_kwh": .13}).status_code == 200
    journal = asyncio.run(store.all())[HISTORY]
    assert journal["2026-12-25"] == old and len(journal) == 2
    assert all(set(snapshot) == set(old) for snapshot in journal.values())
