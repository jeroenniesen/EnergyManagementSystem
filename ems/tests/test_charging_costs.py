import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest

from ems.charging_costs import configured_report, estimate, reconcile, summarize
from ems.sources.joulo import Joulo, Transaction

START = datetime(2026, 12, 31, 22, 45, tzinfo=UTC)
END = START + timedelta(minutes=30)
CHARGER = str(UUID(int=20))
ENV = {"EMS_JOULO_TOKEN": "secret", "EMS_JOULO_CHARGER_ID": CHARGER}
RECORD = dict(start=START.isoformat(), end=END.isoformat(), charger_wh=2000, homewizard_wh=1990)
ROWS = [
    dict(ts=(START + timedelta(minutes=i * 5)).isoformat(), ev_power_w=4000, grid_power_w=2000)
    for i in range(6)
]
PRICES = {START: (0.3, 0.1), START + timedelta(minutes=15): (0.5, 0.1)}


def test_marginal_cost_import_export_and_missing_data():
    assert estimate(START, END, ROWS, PRICES, 2000) == 50
    assert estimate(START, END, ROWS, dict.fromkeys(PRICES, (-0.2, -0.3)), 2000) == -50
    assert estimate(START, END, ROWS, {}, 2000) is None
    assert estimate(START, END, ROWS[:2] + ROWS[3:], PRICES, 2000) is None
    assert estimate(START, END, ROWS, PRICES, 1000) is None


def test_split_excluded_pending_conflict_and_missing():
    half = START + timedelta(minutes=15)
    a = Transaction(START, half, 1000, True, 12)
    b = Transaction(half, END, 1000, False, 0)

    def match(items, r=RECORD):
        return reconcile([r], items, True)[0]

    assert match([a, b])["state"] == "mixed"
    assert match([a, b])["fee"] == 12
    assert match([a])["state"] == "mismatch"
    assert match([])["state"] == "missing"
    assert match([a, b], dict(RECORD, partial=True))["fee"] is None
    assert match([a, b], dict(RECORD, homewizard_wh=1200))["state"] == "mismatch"
    assert match([Transaction(START, END, 2000, False, 0)])["fee"] == 0
    assert match([Transaction(START, END, 2000, True, None)])["fee"] is None
    many = reconcile([RECORD, RECORD], [a], True)
    assert all(r["fee"] is None for r in many)
    assert many[-1]["state"] == "unmatched"
    assert summarize("2027-01", many)["net"] is None


def response(request):
    assert request.method == "GET" and not request.content
    assert (
        request.url.host == "api.joulo.nl" and request.headers["Authorization"] == "Bearer secret"
    )
    assert "secret" not in str(request.url)
    if request.url.path.endswith("/ere-position"):
        return httpx.Response(
            200,
            json={
                "compliance_year": 2027,
                **{k: {"net_eur": 1.5} for k in ("paid", "payable", "reserved")},
            },
        )
    assert request.url.path.endswith("/sessions")
    assert request.url.params["charger_id"] == CHARGER
    item = dict(
        id=str(UUID(int=42)),
        charger_id=CHARGER,
        started_at=START.isoformat(),
        ended_at=END.isoformat(),
        kwh=2,
        counts_for_ere=True,
        estimated_euro=0.21,
        status="completed",
        id_tag="private",
    )
    return httpx.Response(
        200, json={"sessions": [item] * (100 if request.url.params["offset"] == "0" else 1)}
    )


def test_adapter_cache_and_local_month():
    async def run():
        history = SimpleNamespace(
            prices_between=AsyncMock(
                return_value=[
                    dict(start_ts=t.isoformat(), eur_per_kwh=v[0]) for t, v in PRICES.items()
                ]
            ),
            raw_between=AsyncMock(return_value=ROWS),
        )
        m = SimpleNamespace(archive=[RECORD], history=history)
        args = (
            m,
            ZoneInfo("Europe/Amsterdam"),
            {
                "meters.car_ip": "local",
                "prices.export_price_model": "fixed",
                "prices.fixed_feed_in_eur_per_kwh": 0.1,
            },
            lambda day, current: current,
        )
        report = configured_report(*args, env=ENV)
        report.source = Joulo("secret", CHARGER, transport=httpx.MockTransport(response))
        await report.refresh(END)
        snap = report.snapshot(END)
        assert not any(word in str(snap) for word in ("secret", "private", CHARGER))
        assert snap["position"]["paid"] == 150
        month = snap["months"][0]
        assert month["month"] == "2027-01"
        assert month["net"] == 29 and month["cost"] == 50 and month["fee"] == 21
        assert report.snapshot(END + timedelta(hours=1))["months"] == []
        report.source = AsyncMock()
        report.source.sessions.side_effect = TimeoutError()
        await report.refresh(END)
        assert report.snapshot(END)["status"] == "offline"
        assert report.snapshot(END)["months"][0]["net"] is None
        assert history.raw_between.await_count == 1
        assert configured_report(None, *args[1:], env=ENV) is None

    asyncio.run(run())


def test_refuse_redirect():
    calls = []

    def redirect(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://example.org"})

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(
            Joulo("secret", CHARGER, transport=httpx.MockTransport(redirect)).sessions(START, END)
        )
    assert len(calls) == 1


def test_unmatched_receipt_is_visible_but_excluded_from_local_subtotal():
    a = Transaction(START, END, 2000, True, 21)
    b = Transaction(START - timedelta(days=1), END - timedelta(days=1), 2000, True, 33)
    rows = reconcile([RECORD], [a, b], True)
    rows[0]["cost"] = 55
    month = summarize("2027-01", rows)
    assert month["local_only"] and month["net"] == 34
    assert len(month["sessions"]) == 2 and month["wh"] == 2000


@pytest.mark.parametrize(("role", "visible"), [("user", True), ("reader", False)])
def test_costs_only_visible_with_operate_permission(tmp_path, role, visible):
    from fastapi.testclient import TestClient

    from ems.charger_monitor import Monitor
    from ems.tests.test_car_plan_api import _skip_today_auth_app

    app, username, password = _skip_today_auth_app(tmp_path, "test39", role)
    with TestClient(app) as client:
        app.state.charger = Monitor(None, None, None)
        app.state.charge_report = SimpleNamespace(
            snapshot=lambda now: {"months": [], "position": {"paid": 100}}
        )
        login = client.post("/api/auth/login", json={"username": username, "password": password})
        response = client.get(
            "/api/car/plan", headers={"Authorization": f"Bearer {login.json()['token']}"}
        )
        assert response.status_code == 200
        assert ("charging_costs" in response.json()) == visible
