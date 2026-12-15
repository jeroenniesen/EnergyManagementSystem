"""SQLite 3.55 (newer Python builds) regression: a PRAGMA whose row was never read kept its
statement open, and the store's next DDL failed with "database schema has changed" once a
sibling store had created a table in the same file — exactly what start-up does."""
from __future__ import annotations

import asyncio
import sqlite3

from ems.storage.settings import SettingsStore


def test_store_init_survives_a_sibling_schema_change(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    store = SettingsStore(db)
    asyncio.run(store.init())
    sibling = sqlite3.connect(db)
    sibling.execute("CREATE TABLE sibling_store (x)")
    sibling.commit()
    sibling.close()
    asyncio.run(store.init())  # raised OperationalError on SQLite 3.55 before run_pragma
    asyncio.run(store.close())
