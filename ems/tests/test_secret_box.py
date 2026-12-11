"""#231: secret settings are encrypted at rest; backups carry ciphertext only."""
import asyncio
import json
import os
import sqlite3
import stat

import pytest

from ems.connection import _read_store, _seed_store
from ems.storage import secret_box
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore

TOKEN = "tibber-very-secret-token-123"


@pytest.fixture(autouse=True)
def _fresh_keys(monkeypatch):
    monkeypatch.delenv(secret_box.ENV_KEY, raising=False)
    secret_box._clear_cache()
    secret_box._undecryptable_warned.clear()
    yield
    secret_box._clear_cache()


def _raw_rows(db: str) -> dict[str, str]:
    con = sqlite3.connect(db)
    try:
        return dict(con.execute("SELECT key, value FROM settings").fetchall())
    finally:
        con.close()


def _roundtrip(db: str, items: dict) -> dict:
    async def run():
        store = SettingsStore(db)
        try:
            await store.init()
            await store.set_many(items)
            return await store.all()
        finally:
            await store.close()

    return asyncio.run(run())


def _all(db: str) -> dict:
    async def run():
        store = SettingsStore(db)
        try:
            await store.init()
            return await store.all()
        finally:
            await store.close()

    return asyncio.run(run())


def test_secret_is_ciphertext_on_disk_and_plaintext_via_store(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    out = _roundtrip(db, {"prices.tibber_token": TOKEN, "ui.theme": "dark"})
    assert out == {"prices.tibber_token": TOKEN, "ui.theme": "dark"}
    raw = _raw_rows(db)
    assert TOKEN not in raw["prices.tibber_token"]
    assert secret_box.is_encrypted(json.loads(raw["prices.tibber_token"]))
    assert json.loads(raw["ui.theme"]) == "dark"  # non-secrets stay plain JSON
    assert TOKEN.encode() not in open(db, "rb").read()


def test_key_file_is_private_and_outside_db(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _roundtrip(db, {"web.auth_token": "abc"})
    key_file = secret_box.key_path_for(db)
    assert key_file == tmp_path / "secrets" / "settings.key"
    assert stat.S_IMODE(os.stat(key_file).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(key_file.parent).st_mode) == 0o700


def test_empty_secret_is_not_encrypted(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    assert _roundtrip(db, {"solar.solcast_api_key": ""}) == {"solar.solcast_api_key": ""}
    assert json.loads(_raw_rows(db)["solar.solcast_api_key"]) == ""


def test_legacy_plaintext_is_migrated_on_init(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO settings VALUES (?, ?)", ("prices.tibber_token", json.dumps(TOKEN)))
    con.execute("INSERT INTO settings VALUES (?, ?)", ("ui.theme", json.dumps("dark")))
    con.commit()
    con.close()
    assert _read_store(db)["prices.tibber_token"] == TOKEN  # legacy row still readable pre-init
    assert _all(db) == {"prices.tibber_token": TOKEN, "ui.theme": "dark"}
    raw = _raw_rows(db)
    assert secret_box.is_encrypted(json.loads(raw["prices.tibber_token"]))
    assert json.loads(raw["ui.theme"]) == "dark"
    before = raw["prices.tibber_token"]
    _all(db)  # idempotent: an already-encrypted row is not rewritten
    assert _raw_rows(db)["prices.tibber_token"] == before


def test_backup_carries_ciphertext_only(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _roundtrip(db, {"prices.tibber_token": TOKEN})
    dest = str(tmp_path / "backups" / "ems-20261211.sqlite")

    async def run():
        hist = HistoryStore(db)
        try:
            await hist.init()
            await hist.backup_to(dest)
        finally:
            await hist.close()

    asyncio.run(run())
    assert TOKEN.encode() not in open(dest, "rb").read()
    raw = json.loads(_raw_rows(dest)["prices.tibber_token"])
    assert secret_box.is_encrypted(raw)


def test_lost_key_reads_as_unset_not_garbage(tmp_path, caplog):
    db = str(tmp_path / "ems.sqlite")
    _roundtrip(db, {"prices.tibber_token": TOKEN, "ui.theme": "dark"})
    secret_box.key_path_for(db).unlink()
    secret_box._clear_cache()
    assert _all(db) == {"ui.theme": "dark"}
    assert "cannot decrypt stored prices.tibber_token" in caplog.text
    # Re-entering the token in Settings works with the new key.
    assert _roundtrip(db, {"prices.tibber_token": "new"})["prices.tibber_token"] == "new"


def test_ciphertext_is_bound_to_its_setting(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _roundtrip(db, {"prices.tibber_token": TOKEN})
    raw = _raw_rows(db)["prices.tibber_token"]
    con = sqlite3.connect(db)
    con.execute("INSERT INTO settings VALUES (?, ?)", ("solar.solcast_api_key", raw))
    con.commit()
    con.close()
    out = _all(db)
    assert out["prices.tibber_token"] == TOKEN
    assert "solar.solcast_api_key" not in out  # moved ciphertext fails authentication


def test_env_key_overrides_file(tmp_path, monkeypatch):
    import base64

    monkeypatch.setenv(secret_box.ENV_KEY, base64.urlsafe_b64encode(b"k" * 32).decode())
    db = str(tmp_path / "ems.sqlite")
    assert _roundtrip(db, {"web.auth_token": "abc"})["web.auth_token"] == "abc"
    assert not secret_box.key_path_for(db).exists()


def test_bad_env_key_fails_the_write_loudly(tmp_path, monkeypatch):
    monkeypatch.setenv(secret_box.ENV_KEY, "too-short")
    db = str(tmp_path / "ems.sqlite")
    with pytest.raises(secret_box.SecretKeyError):
        _roundtrip(db, {"web.auth_token": "abc"})


def test_env_seed_is_encrypted(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_store(db, {"prices.tibber_token": TOKEN, "solar.solcast_resource_id": "rid"})
    raw = _raw_rows(db)
    assert secret_box.is_encrypted(json.loads(raw["prices.tibber_token"]))
    assert json.loads(raw["solar.solcast_resource_id"]) == "rid"
    assert _read_store(db) == {"prices.tibber_token": TOKEN, "solar.solcast_resource_id": "rid"}


def test_older_plaintext_backups_are_scrubbed_on_init(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    os.makedirs(tmp_path / "backups")
    old = str(tmp_path / "backups" / "ems-20261201.sqlite")
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO settings VALUES (?, ?)", ("prices.tibber_token", json.dumps(TOKEN)))
    con.commit()
    con.close()
    _all(db)
    assert TOKEN.encode() not in open(old, "rb").read()
    raw = json.loads(_raw_rows(old)["prices.tibber_token"])
    key = secret_box.load_key(db)
    assert secret_box.decrypt_value(key, "prices.tibber_token", raw) == TOKEN


def test_lost_key_keeps_web_token_locked_not_open(tmp_path, caplog):
    """Fail closed: an undecryptable shared web token must never read as "no token" (= open)."""
    db = str(tmp_path / "ems.sqlite")
    _roundtrip(db, {"web.auth_token": "the-real-token"})
    secret_box.key_path_for(db).unlink()
    secret_box._clear_cache()
    for out in (_all(db), _read_store(db)):
        tok = out.get("web.auth_token")
        assert tok and tok != "the-real-token"  # still "set", and matches nothing anyone has
    assert "keeping the API LOCKED" in caplog.text
