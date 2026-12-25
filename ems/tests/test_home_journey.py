from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from ems.tests.test_car_plan_api import _app
from ems.web.routes.home_journey import dashboard, progress_key

PATH = "/api/settings/house"
ART = {"action": "appearance", "revision": 0, "code": "2331"}
GUIDE = {"action": "journey", "revision": 0, "step": "find", "kinds": ["p1", "battery"]}


def test_shared_art_survives_restart_independent_of_control_and_draft(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        before = client.get(PATH).json()
        settings = client.get("/api/settings").json()["values"]
        assert client.post(PATH, json=ART).json()["revision"] == 1
        assert client.post(PATH, json=ART).status_code == 409
        assert client.post(PATH, json=GUIDE).json()["revision"] == 1
        assert client.post(PATH, json=GUIDE).status_code == 409
        assert client.get("/api/dashboard").json()["appearance"]["code"] == ART["code"]
        assert client.get("/api/settings").json()["values"] == settings
    with TestClient(_app(tmp_path)) as client:
        data = client.get(PATH).json()
        assert data["journey"]["kinds"] == GUIDE["kinds"]
        for field in ("revision", "active", "draft", "layout"):
            assert data[field] == before[field]
        assert client.get("/api/dashboard").json()["appearance"] == data["appearance"]
        assert client.post(PATH, json={**ART, "revision": 1, "code": "standard"}).status_code == 200
        assert (
            client.post(PATH, json={**GUIDE, "revision": 1, "step": "complete"}).status_code == 424
        )


def test_reject_unknown_fields_and_protect_writes(tmp_path):
    with TestClient(_app(tmp_path, token="house")) as client:
        for body in [ART, GUIDE]:
            assert client.post(PATH, json=body).status_code == 401
        client.headers.update({"Authorization": "Bearer house"})
        for body in [
            {**ART, "code": "0050"},
            {**ART, "revision": False},
            {**GUIDE, "token": "no"},
            {**GUIDE, "kinds": ["charger"]},
            {**GUIDE, "kinds": ["p1", "p1"]},
        ]:
            assert client.post(PATH, json=body).status_code == 422


def test_private_progress_and_site_calendar():
    def owner(uid):
        return SimpleNamespace(scope={"auth_principal": SimpleNamespace(user_id=uid)})

    assert progress_key(owner(1)) != progress_key(owner(2))
    t = datetime(2026, 12, 1, 22, 59, tzinfo=UTC)
    state = SimpleNamespace(house_week=t)
    zone = ZoneInfo("Europe/Amsterdam")
    assert dashboard(state, t, zone)["first_week_day"] == 1
    assert dashboard(state, t + timedelta(minutes=2), zone)["first_week_day"] == 2
    assert dashboard(state, t + timedelta(days=7), zone) == {}


def test_complete_requires_fresh_live_grid_and_keeps_original_week(tmp_path, monkeypatch):
    from ems.web.routes import house

    app = _app(tmp_path)
    with TestClient(app) as client:
        app.state.installation_live = True
        finish = {**GUIDE, "step": "complete"}
        assert client.post(PATH, json=finish).status_code == 424  # mock source
        app.state.live_grid_source = True
        for watts, age in [(None, 0), (200, 90), (200, -2)]:
            monkeypatch.setattr(
                house,
                "readings",
                lambda *args, watts=watts, age=age: (
                    {"grid": watts},
                    {},
                    datetime.now(UTC) - timedelta(seconds=age),
                ),
            )
            assert client.post(PATH, json=finish).status_code == 424
            assert app.state.house_week is None
        monkeypatch.setattr(house, "readings", lambda *args: ({"grid": 0}, {}, datetime.now(UTC)))
        assert client.post(PATH, json=finish).status_code == 200
        start = app.state.house_week
        assert client.get("/api/dashboard").json()["first_week_day"] == 1
        assert client.post(PATH, json={**finish, "revision": 1}).status_code == 200
        assert app.state.house_week == start
    with TestClient(_app(tmp_path)) as client:
        assert client.get("/api/dashboard").json()["first_week_day"] == 1
        assert client.get(PATH).json()["journey"]["step"] == "complete"


def test_remote_cannot_read_progress_or_change_appearance(tmp_path):
    app = _app(tmp_path)

    @app.middleware("http")
    async def remote(request, call_next):
        request.scope["ems_remote"] = True
        return await call_next(request)

    with TestClient(app) as client:
        assert "journey" not in client.get(PATH).json()
        for change in (GUIDE, ART):
            assert client.post(PATH, json=change).status_code == 403
