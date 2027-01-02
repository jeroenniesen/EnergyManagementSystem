"""Approval stays local, one-use and tied to the exact reviewed release."""

import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.runtime import panel_mail
from ems.supervisor import panel, updates
from ems.supervisor.docker import Blocked
from ems.supervisor.releases import Release
from ems.web.routes import software

SEQ = 2**62 + 1
PATH = software.PATH


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_mail, "FOLDER", tmp_path / "mail")
    monkeypatch.setenv("EMS_CONTAINER_MANAGED", "1")
    monkeypatch.setenv("EMS_MINI_HANDOVER", "1")
    trusted = tmp_path / "updates"
    trusted.mkdir()
    (trusted / "trust.json").touch()
    (trusted / "app-approval").touch()
    db = sqlite3.connect(":memory:")
    updates.initialize(db)
    with db:
        db.execute("CREATE TABLE events(at INTEGER,phase TEXT)")
        db.execute("INSERT INTO events VALUES (unixepoch(), 'unexpected_exit')")
        db.execute(
            "UPDATE updates SET offered=?", (json.dumps(dict(sequence=SEQ, version="1.1.1")),)
        )
    panel_mail.deliver(json.dumps(panel.snapshot(db, tmp_path)).encode())
    yield db
    db.close()


@pytest.fixture
def api(journal, monkeypatch):
    actor = SimpleNamespace(role="admin", kind="session", remote=False, watch=True)
    monkeypatch.setattr(software, "mini_is_watching", lambda _: actor.watch)
    app = FastAPI()
    runtime = AsyncMock()

    @app.middleware("http")
    async def principal(request, call_next):
        request.scope["auth_principal"] = actor
        request.scope["ems_remote"] = actor.remote
        return await call_next(request)

    software.Software().register(
        app,
        runtime=runtime,
        store=SimpleNamespace(db_path="unused"),
        dry_run=True,
        settings={"strategy.nightly_full": True, "ev.tibber_smart_charging": True},
        audit=AsyncMock(),
        backup={"last_backup_ok": None, "last_backup_ts": None},
        zone=ZoneInfo("Europe/Amsterdam"),
    )
    with TestClient(app) as client:
        yield client, actor, runtime


def choice(action="schedule", **extra):
    return dict(action=action, revision=0, sequence=str(SEQ), at=0, confirmed=True) | extra


def test_receipt_schedule_replay_reschedule_cancel(journal, tmp_path, api):
    client, actor, _ = api
    view = client.get(PATH).json()
    assert view["tibber"] and view["nightly"] and view["can_manage"]
    assert view["sequence"] == str(SEQ) and view["events"][0]["code"] == "unexpected_exit"
    response = client.post(PATH + "/approval", json=choice())
    assert response.status_code == 202
    assert client.get(PATH).json()["pending"]
    assert not panel_mail.pending({"receipt": "corrupt"})
    assert client.post(PATH + "/approval", json=choice()).status_code == 409
    raw = panel_mail.deliver(json.dumps(view).encode())
    ack = panel.accept(journal, tmp_path, raw)
    assert ack == {"id": response.json()["ticket"], "accepted": True}
    assert not panel.accept(journal, tmp_path, raw)["accepted"]
    data = panel.snapshot(journal, tmp_path)
    assert data["receipt"] == ack
    assert not panel_mail.deliver(json.dumps(data).encode())
    assert client.get(PATH).json()["planned"]
    later = int(time.time()) + 3600
    updates.request(journal, "reschedule", SEQ, later, revision=1)
    assert updates.state(journal)["planned"] == later
    with pytest.raises(Blocked):
        updates.request(journal, "cancel", SEQ, revision=1)
    updates.request(journal, "cancel", SEQ, revision=2)
    assert updates.state(journal)["planned"] is None


def test_no_remote_or_background_approval(api):
    client, actor, runtime = api
    actor.remote = True
    assert not client.get(PATH).json()["can_manage"]
    assert client.post(PATH + "/approval", json=choice()).status_code == 403
    actor.remote = False
    actor.kind = "token"
    assert client.post(PATH + "/approval", json=choice()).status_code == 403
    actor.kind = "session"
    actor.watch = False
    assert client.post(PATH + "/approval", json=choice()).status_code == 409
    actor.watch = True
    assert client.post(PATH + "/approval", json=choice(confirmed=False)).status_code == 403
    assert client.post(PATH + "/approval", json=choice(revision=1)).status_code == 409
    assert client.post(PATH + "/approval", json=choice(at=1)).status_code == 409
    assert client.post(PATH + "/approval", json=choice(url="invalid")).status_code == 422
    assert client.post(PATH + "/approval", json=choice("alerts")).status_code == 200
    runtime.set_many.assert_awaited_once_with({software.ALERTS: True})
    assert not panel_mail.read("pending")


def test_stale_host_or_revoked_approval(journal, tmp_path, api):
    client, _, _ = api
    data = panel.snapshot(journal, tmp_path)
    data["observed"] -= 60
    panel_mail.deliver(json.dumps(data).encode())
    assert client.get(PATH).json()["health"] == "clock_skew"
    panel_mail._write("state", json.dumps(data | {"received": time.monotonic() - 60}).encode())
    assert not client.get(PATH).json()["fresh"]
    assert client.post(PATH + "/approval", json=choice()).status_code == 409
    proposal = dict(
        id="1" * 32, action="schedule", at=0, revision=0, sent=int(time.time()), sequence=SEQ
    )
    for diff in ({"sequence": SEQ - 1}, {"sent": 1}, {"at": True}, {"extra": "never"}):
        assert not panel.accept(journal, tmp_path, json.dumps(proposal | diff).encode())["accepted"]
    (tmp_path / "updates/app-approval").unlink()
    assert not panel.accept(journal, tmp_path, json.dumps(proposal).encode())["accepted"]
    assert updates.state(journal)["phase"] == "idle"


def test_release_notes_are_bounded_plain_text():
    fields = (1, "1.1.1", "arm64", *("sha256:" + x * 64 for x in "abc"), 1)
    assert Release(*fields).notes == ""
    for text in ("a" * 601, "test\x00"):
        with pytest.raises(Blocked):
            Release(*fields, notes=text)


def test_distinguish_measurement_gaps_from_restarts(tmp_path):
    path = tmp_path / "measurements.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE raw_samples (ts TEXT)")
        db.executemany(
            "INSERT INTO raw_samples VALUES (?)",
            [(f"1970-01-01T00:{minute}:00+00:00",) for minute in ("00", "05", "25", "30")],
        )
    db.close()
    assert software.measurements(path, 300) == {"sample": 1800, "gap": [300, 1500]}


def test_persistent_offer_does_not_hide_recovery(journal, tmp_path):
    data = panel.snapshot(journal, tmp_path)
    assert [category for category, _, _ in software.notices(data)] == ["offer", "recovery"]
    data["health"] = "degraded"
    assert [category for category, _, _ in software.notices(data)] == ["offer"]
    panel_mail._write("pending", b"{")
    assert panel_mail.pending(data) == {}
