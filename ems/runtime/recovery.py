"""Portable, authenticated recovery for a stopped Core. Runs networkless, never on the host."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from typing import BinaryIO

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ems.roles import CONFIG_KEY, reset_after_restore
from ems.runtime.supervisor_probe import check_copy
from ems.runtime.trial_boot import full_boot
from ems.runtime.update_trial import migrate
from ems.storage.history import LATEST_SCHEMA_VERSION

MAGIC = b"EMS-RECOVERY-1\n"
LIMIT = 8 * 1024**3
CHUNK = 1024**2
DB = "ems.sqlite"
KEY = "secrets/settings.key"
CONFIG = Path("/app/scripts/pilot.yaml")
CLEAR = (
    "auth_tokens",
    "invites",
    "remote_devices",
    "remote_pairing_codes",
    "push_devices",
    "push_preferences",
    "push_deferred",
    "audit_log",
    "overrides",
    "control_state",
    "cache",
    "car_soc_anchor",
    "car_next_trip",
    "car_trip_revision",
)


def scrub(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA secure_delete=ON")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    with db:
        for table in CLEAR:
            if table in tables:
                db.execute(f"DELETE FROM {table}")
        if "runtime_state" in tables:
            # Source choices are installation data. Never restore proof or live authority.
            db.execute("DELETE FROM runtime_state WHERE key NOT IN "
                       "('car.tibber.comparisons.v1', ?)", (CONFIG_KEY,))
            reset_after_restore(db)
        elif "plug_details" in tables:
            db.execute("UPDATE plug_details SET switching=0")
        db.execute("""DELETE FROM settings WHERE key='web.auth_token' OR key LIKE 'remote.%'
                   OR key LIKE 'notify.apns_%' OR key LIKE 'notify.ntfy_%'""")
        db.executemany(
            "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
            [
                ("control.dry_run", "true"),
                ("control.operational", "false"),
                ("connection.use_live_devices", "false"),
                ("connection.use_live_prices", "false"),
            ],
        )
    db.execute("VACUUM")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("integrity")


def counts(db: sqlite3.Connection) -> dict:
    return {
        "schema": db.execute("PRAGMA user_version").fetchone()[0],
        "samples": db.execute("SELECT count(*) FROM raw_samples").fetchone()[0],
        "settings": db.execute("SELECT count(*) FROM settings").fetchone()[0],
    }


def snapshot(source: Path, work: Path) -> dict:
    source_db = source / DB
    if (
        not source_db.is_file()
        or source_db.is_symlink()
        or (source / "ems.sqlite.restore").exists()
    ):
        raise ValueError("no consistent source")
    # Recover the *stopped* WAL on the scratch volume. The original stays read-only.
    size = sum(
        (source / name).stat().st_size
        for name in (DB, DB + "-wal", DB + "-journal")
        if (source / name).is_file()
    )
    if size > LIMIT or shutil.disk_usage(work).free < size * 4 + 64 * CHUNK:
        raise ValueError("insufficient space")
    raw = work / "source"
    raw.mkdir()
    for name in (DB, DB + "-wal", DB + "-journal", KEY):
        path = source / name
        if path.exists():
            if path.resolve() != path or not path.is_file() or path.stat().st_size > LIMIT:
                raise ValueError("unexpected file")
            dest = (work if name == KEY else raw) / name
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            shutil.copyfile(path, dest)
    with closing(sqlite3.connect(raw / DB)) as src, closing(sqlite3.connect(work / DB)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        scrub(dst)
        info = counts(dst)
    check_copy(work, CONFIG)
    return dict(info, version=version("ems"), created=int(time.time()))


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def seal(work: Path, info: dict, key: bytes, stream: BinaryIO) -> None:
    # Each export gets an independent random 256-bit recovery key, provided via stdin.
    nonce = os.urandom(12)
    header = MAGIC + nonce
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(header)
    files = [DB] + ([KEY] if (work / KEY).is_file() else [])
    meta = {n: ((work / n).stat().st_size, digest(work / n)) for n in files}
    manifest = json.dumps({"info": info, "files": meta}, separators=(",", ":")).encode()
    if sum(meta[n][0] for n in files) > LIMIT or len(manifest) > 4096:
        raise ValueError("too large")
    stream.write(header)
    stream.write(cipher.update(len(manifest).to_bytes(4, "big") + manifest))
    for name in files:
        with (work / name).open("rb") as src:
            while chunk := src.read(CHUNK):
                stream.write(cipher.update(chunk))
    stream.write(cipher.finalize() + cipher.tag)


def unseal(stream: BinaryIO, key: bytes, work: Path) -> dict:
    header = stream.read(len(MAGIC) + 12)
    if not header.startswith(MAGIC) or len(header) != len(MAGIC) + 12:
        raise ValueError("format")
    cipher = Cipher(algorithms.AES(key), modes.GCM(header[-12:])).decryptor()
    cipher.authenticate_additional_data(header)
    # No parsing, file names or SQLite access until final authentication succeeds.
    with tempfile.TemporaryFile(dir=work) as plain:
        tail = b""
        while chunk := stream.read(CHUNK):
            data = tail + chunk
            tail = data[-16:]
            plain.write(cipher.update(data[:-16]))
            if plain.tell() > LIMIT + 4100:
                raise ValueError("too large")
        plain.write(cipher.finalize_with_tag(tail))
        plain.seek(0)
        size = int.from_bytes(plain.read(4), "big")
        if not 0 < size <= 4096:
            raise ValueError("manifest")
        manifest = json.loads(plain.read(size))
        files = manifest["files"]
        if list(files) not in ([DB], [DB, KEY]):
            raise ValueError("files")
        for name, (length, expected) in files.items():
            dest = work / name
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            if type(length) is not int or not 0 < length <= (4096 if name == KEY else LIMIT):
                raise ValueError("length")
            with dest.open("xb") as out:
                while length:
                    block = plain.read(min(length, CHUNK))
                    if not block:
                        raise ValueError("truncated")
                    out.write(block)
                    length -= len(block)
                out.flush()
                os.fsync(out.fileno())
            if digest(dest) != expected:
                raise ValueError("content mismatch")
        if plain.read(1):
            raise ValueError("trailing bytes")
    return manifest["info"]


def restore(stream: BinaryIO, key: bytes, work: Path) -> dict:
    if any(work.iterdir()):
        raise ValueError("empty destination required")
    info = unseal(stream, key, work)
    if shutil.disk_usage(work).free < 2 * (work / DB).stat().st_size + 64 * CHUNK:
        raise ValueError("insufficient space")
    with closing(sqlite3.connect(work / DB)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if info["schema"] > LATEST_SCHEMA_VERSION or not counts(db).items() <= info.items():
            raise ValueError("incompatible generation")
        scrub(db)
    asyncio.run(migrate(work / DB))
    check_copy(work, CONFIG)
    return info


def main():
    os.umask(0o077)
    os.environ.pop("EMS_DB_PATH", None)
    key = sys.stdin.buffer.read(32)
    if len(key) != 32:
        raise ValueError("missing key")
    work = Path("/var/lib/ems")
    if sys.argv[1] == "export":
        info = snapshot(Path("/source"), work)
        seal(work, info, key, sys.stdout.buffer)
    elif sys.argv[1] == "restore":
        info = restore(sys.stdin.buffer, key, work)
        full_boot(work)
        print(json.dumps(info))
    else:
        raise ValueError("operation")


if __name__ == "__main__":
    main()
