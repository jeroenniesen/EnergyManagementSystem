"""The full database check runs daily, not per request; request paths use a cheap probe."""
import asyncio
import sqlite3

from ems.storage.history import HistoryStore
from ems.web.api import _run_integrity_check


class _Notifier:
    def __init__(self):
        self.sent = []

    async def send(self, key, title, body, **kw):
        self.sent.append((key, kw.get("dedupe_key", "")))


def _store(tmp_path, *, damaged=False) -> HistoryStore:
    path = tmp_path / "ems.sqlite"
    store = HistoryStore(str(path))
    asyncio.run(store.init())
    asyncio.run(store.close())
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("CREATE TABLE filler (id INTEGER PRIMARY KEY, x TEXT)")
        db.executemany("INSERT INTO filler (x) VALUES (?)", [("a" * 500,)] * 500)
    db.close()
    if damaged:
        size = path.stat().st_size
        with open(path, "r+b") as f:
            f.seek(size - 40 * 4096)
            f.write(b"\xff" * 20 * 4096)
    return store


def test_probe_never_runs_the_full_check(tmp_path, monkeypatch):
    store = _store(tmp_path)
    statements = []
    real = sqlite3.connect

    def connect(*a, **kw):
        db = real(*a, **kw)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", connect)
    assert store.integrity_probe() is True
    assert statements and not any("integrity_check" in s for s in statements)


def test_healthy_database_passes_quietly(tmp_path):
    store, notifier = _store(tmp_path), _Notifier()
    assert asyncio.run(_run_integrity_check(store, notifier)) is True
    assert store.last_integrity_ok is True
    assert notifier.sent == []


def test_damage_notifies_and_marks_storage_unhealthy(tmp_path):
    store, notifier = _store(tmp_path, damaged=True), _Notifier()
    assert store.integrity_probe() is True  # the schema page itself still reads
    assert asyncio.run(_run_integrity_check(store, notifier)) is False
    assert [k for k, _ in notifier.sent] == ["store_unhealthy"]
    assert store.integrity_probe() is False


def test_missing_database_is_unhealthy(tmp_path):
    assert HistoryStore(str(tmp_path / "nope.sqlite")).integrity_probe() is False


def test_a_check_that_cannot_run_is_not_damage(tmp_path):
    store, notifier = HistoryStore(str(tmp_path / "nope.sqlite")), _Notifier()
    assert asyncio.run(_run_integrity_check(store, notifier)) is True
    assert store.last_integrity_ok is None
    assert notifier.sent == []
