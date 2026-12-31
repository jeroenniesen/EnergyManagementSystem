import csv
import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ems.remote.gate import REMOTE_READ_PATHS
from ems.tests.test_car_plan_api import _app
from ems.tests.test_tibber_trial import T, at, example, rows
from ems.tibber_trial import ParallelTrial, freeze, score
from ems.trial_export import build_trial_zip, snapshot
from ems.web.authz import Tier, required_tier

PATH = "/api/car/trial-export"
SITE = "a" * 64


def test_trial_export_scope_costs_and_missing_details():
    run = freeze(*example(), T, 0, ())
    run.update(installation=SITE, level_at=at(28), level_pct=82)
    row = score(run, rows(), 1000)
    below = dict(row, departure=at(31).isoformat(), level_pct=79, quarters=None)
    other = dict(row, installation="b" * 64, departure=at(32).isoformat())
    old = dict(row, departure=(at(35) - timedelta(days=28)).isoformat())
    trial = ParallelTrial([row, below, other, old])
    plug = dict(start=T.isoformat(), end=at(31).isoformat(), charger_wh=1000,
                homewizard_wh=990, private="no-token")
    monitor = SimpleNamespace(archive=[plug, dict(plug, partial=True)])
    output = snapshot(trial, monitor, SITE, at(35), "Europe/Amsterdam")
    with zipfile.ZipFile(io.BytesIO(build_trial_zip(output))) as bundle:
        assert set(bundle.namelist()) == {
            "LEESMIJ.txt", "vertrekken.csv", "laadsessies.csv", "kwartieren.csv", "validatie.json"
        }
        def read(name):
            text = bundle.read(name).decode("utf-8-sig")
            assert "no-token" not in text and SITE not in text
            return list(csv.DictReader(io.StringIO(text), delimiter=";"))
        first, second = read("vertrekken.csv")
        assert first["difference_eur"] == "0,23"
        assert second["measured_eur"] == second["difference_eur"] == ""
        assert second["departure_status"] == "below" and second["quarter_count"] == "0"
        assert len(read("kwartieren.csv")) == 2
        assert len(read("laadsessies.csv")) == 1
        data = bundle.read("validatie.json").decode()
        assert SITE not in data and "no-token" not in data
        assert json.loads(data)["profile"]["evaluation"]["measured_cents"] == 48
    assert trial.recent[1]["measured_eur"] == 0.48
    assert not snapshot(trial, monitor, None, at(35), "UTC")["departures"]
    trial.recent[0]["quarters"][0]["private"] = "no-token"
    monitor.archive = [dict(end=at(31).isoformat(), charger_wh=50, start="bad",
                            homewizard_wh=float("nan"))]
    snapshot2 = snapshot(trial, monitor, SITE, at(35), "UTC")
    assert snapshot2["sessions"][0]["start"] is None
    assert snapshot2["sessions"][0]["homewizard_wh"] is None
    assert "private" not in snapshot2["departures"][0]["quarters"][0]
    assert "private" not in output["departures"][0]["quarters"][0]
    assert build_trial_zip(snapshot2)


def test_export_requires_operator_and_matches_card(tmp_path, monkeypatch):
    assert required_tier(PATH, "GET") == Tier.OPERATE
    assert PATH not in REMOTE_READ_PATHS
    monkeypatch.setattr("ems.web.routes.car.installation", lambda *_: SITE)
    monkeypatch.setattr("ems.tibber_trial.installation", lambda *_: SITE)
    app = _app(tmp_path, token="only-test")
    with TestClient(app) as client:
        assert client.get(PATH).status_code == 401
        client.headers.update({"Authorization": "Bearer only-test"})
        assert client.get(PATH).status_code == 409
        assert client.post("/api/settings", json={"ev.tibber_smart_charging": True}).is_success
        deadline = datetime.now(UTC) - timedelta(minutes=5)
        record = dict(installation=SITE, departure=deadline.isoformat(), target=80,
                      start=(deadline - timedelta(hours=2)).isoformat(),
                      level_pct=81, level_at=deadline.isoformat(),
                      measured_eur=-1.52, planned_eur=-1.10)
        app.state.ev_comparison = ParallelTrial([record])
        card = client.get("/api/car/plan").json()["parallel"]
        assert card["export_available"]
        response = client.get(PATH)
        assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
        assert response.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            assert json.loads(bundle.read("validatie.json"))["profile"] == card["profile"]
            assert "prognoses.csv" in bundle.namelist()
            assert b"base_solar" in bundle.read("prognoses.csv")

        # An inconsistent archive must not offer a download or return a partial ZIP.
        def unavailable(_parallel):
            raise ValueError("Incomplete trial archive")

        monkeypatch.setattr("ems.charging_review.evaluate", unavailable)
        monkeypatch.setattr("ems.trial_export.evaluate", unavailable)
        card = client.get("/api/car/plan").json()["parallel"]
        assert not card["export_available"]
        assert "evaluation" not in card["profile"]
        assert client.get(PATH).status_code == 409
