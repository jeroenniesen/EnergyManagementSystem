"""Private, networkless handover worker. Never open a live host database in Core."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from typing import BinaryIO

from ems import roles
from ems.config import load_config
from ems.remote.push import COUNTER_FILE
from ems.remote.state import RemoteState
from ems.runtime.supervisor_probe import check_copy
from ems.runtime.trial_boot import full_boot
from ems.sources.vehicle_tibber import TibberVehicle

FAILURES = {
    31: "transfer_integrity",
    36: "transfer_permission_denied",
    37: "transfer_source_mismatch",
    38: "transfer_version_mismatch",
    39: "transfer_insufficient_space",
    32: "configuration_identity_or_keys",
    33: "observation_mode_setup",
    34: "offline_startup_check",
    35: "return_requires_manual_reconciliation",
}
DB = "ems.sqlite"
PUSH_COUNTER = f"secrets/remote/{COUNTER_FILE}"
FILES = (
    DB,
    "config.yaml",
    "secrets/settings.key",
    "secrets/apns_key.p8",
    "secrets/tibber-vehicle.json",
    "secrets/remote/relay_ed25519.key",
    "secrets/remote/tls.key",
    "secrets/remote/tls_backup.key",
    "secrets/remote/state.json",
    PUSH_COUNTER,
)
BLOCK = 1024**2


class TransferInputError(ValueError):
    """A fixed code that can be shown without disclosing any filenames or values."""


def _verify_counter(path: Path) -> None:
    # RelayPush writes decimal digits. The phone must still accept the next UInt64.
    with path.open("rb") as stream:
        raw = stream.read(21)
    if not raw.isdigit() or len(raw) > 20 or int(raw) >= 2**64 - 1:
        raise TransferInputError("source_invalid_push_counter")


def _storage_entry(folder: Path, path: Path) -> str | None:
    name = path.relative_to(folder).as_posix()
    if path.is_symlink() or not (path.is_dir() or path.is_file()):
        raise TransferInputError("source_unsafe_entry")
    if path.is_dir() or path.name == ".DS_Store" or name in (DB + "-shm", DB + "-wal"):
        return None
    if name not in FILES:
        raise TransferInputError("source_unexpected_file")
    size = path.stat().st_size
    if not size or (name != DB and size > BLOCK):
        raise TransferInputError("source_invalid_file_size")
    if name == PUSH_COUNTER:
        _verify_counter(path)
    return name


def check_secrets(data: Path) -> None:
    """Catch incompatible entries before taking a backup or provisioning Docker."""
    secrets = data / "secrets"
    if secrets.is_symlink() or (secrets.exists() and not secrets.is_dir()):
        raise TransferInputError("source_unsafe_entry")
    for path in secrets.rglob("*"):
        _storage_entry(data, path)


def manifest(folder: Path) -> dict:
    entries = {}
    for path in folder.rglob("*"):
        name = _storage_entry(folder, path)
        if name is None:
            continue
        with path.open("rb") as src:
            entries[name] = [path.stat().st_size, hashlib.file_digest(src, "sha256").hexdigest()]
    return entries


def runtime_id() -> str:
    """Check actual Core sources and locked dependencies, independent of image labels."""
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    paths = [root / "pyproject.toml", root / "uv.lock"]
    for folder, dirs, names in os.walk(root / "ems", onerror=raise_error):
        dirs[:] = [
            d
            for d in dirs
            if d not in {"__pycache__", "data", "tests", "node_modules", "frontend", "dist"}
        ]
        paths.extend(Path(folder) / n for n in names if n.endswith(".py"))
    for path in sorted(paths):
        if path.is_symlink() or not path.is_file():
            raise TransferInputError("source_unsafe_code")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        with path.open("rb") as file:
            digest.update(hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()


def raise_error(error: OSError) -> None:
    raise error


def send_copy(folder: Path, stream: BinaryIO, release: str) -> None:
    entries = manifest(folder)
    stream.write(json.dumps([release, runtime_id(), entries]).encode() + b"\n")
    for name in FILES:
        if name in entries:
            with (folder / name).open("rb") as src:
                shutil.copyfileobj(src, stream, BLOCK)


def receive_copy(stream: BinaryIO, target: Path, release: str) -> None:
    if any(target.iterdir()):
        raise ValueError("nonempty volume")
    source_version, source_id, files = json.loads(stream.readline(4096))
    if source_id != runtime_id():
        raise ValueError("revision_mismatch")
    if source_version != release:
        raise ValueError("version_mismatch")
    if not {DB, "config.yaml"} <= files.keys() <= set(FILES):
        raise ValueError("incompatible transfer")
    if shutil.disk_usage(target).free < files[DB][0] * 3 + 128 * BLOCK:
        raise ValueError("space")
    for name in FILES:
        if name not in files:
            continue
        length, expected = files[name]
        if type(length) is not int or length <= 0 or (name != DB and length > BLOCK):
            raise ValueError("size")
        path = target / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with path.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            while length:
                chunk = stream.read(min(BLOCK, length))
                if not chunk:
                    raise ValueError("incomplete")
                out.write(chunk)
                digest.update(chunk)
                length -= len(chunk)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != expected:
            raise ValueError("content mismatch")
        if name == PUSH_COUNTER:
            _verify_counter(path)
    if stream.read(1):
        raise ValueError("trailing data")


def validate(folder: Path, starter: Path) -> None:
    config = load_config(folder / "config.yaml")
    default = load_config(starter)
    if (
        config.dry_run
        or default.dry_run
        or config.dev_mode != "live"
        or default.yaml_dry_run is not None
        or replace(config, yaml_dry_run=None) != default
    ):
        raise ValueError("custom host configuration")
    check_copy(folder, starter)
    db_path = folder / DB
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM users WHERE role='admin' AND disabled=0").fetchone():
            raise ValueError("no active administrator")
        prefs = dict(db.execute("SELECT key,value FROM settings"))
        if json.loads(prefs.get("notify.apns_key_path", '""')):
            raise ValueError("external push key")
        if (
            json.loads(prefs.get("notify.apns_key_id", '""'))
            and not (folder / "secrets/apns_key.p8").is_file()
        ):
            raise ValueError("missing push key")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("integrity")
    remote = RemoteState(folder)
    if remote.damaged():
        raise ValueError("remote state")
    if remote.load():
        remote.relay_public_key()
        remote.pins()
    grant = folder / "secrets/tibber-vehicle.json"
    if grant.exists():
        if not (folder / "secrets/settings.key").is_file():
            raise ValueError("missing vehicle key")
        TibberVehicle(grant, db_path=str(db_path))._load()


def watch_only(db_path: Path, *, returning: bool = False) -> None:
    # Preserve the pairing identity and consent, never carry control or cached instructions.
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in ("remote_pairing_codes", "overrides", "control_state", "push_deferred"):
            if name == "control_state" and returning:
                # Keep the confirmed AUTO evidence so an interrupted return can be retried.
                continue
            if name in tables:
                db.execute(f"DELETE FROM {name}")
        db.execute("DELETE FROM auth_tokens WHERE kind='session'")
        if "runtime_state" in tables:
            db.execute(
                "DELETE FROM runtime_state WHERE key LIKE 'override.%' OR key IN "
                "('control.go_live_at','control.live_watch_since','charge_goal.progress')"
            )
            roles.reset_after_restore(db)
        elif "plug_details" in tables:
            db.execute("UPDATE plug_details SET switching=0")
        db.executemany(
            "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
            [("control.dry_run", "true"), ("control.operational", "false")],
        )


def confirmed_auto(db: sqlite3.Connection, *, allow_empty: bool = False) -> bool:
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='control_state'"
    ).fetchone():
        # Empty after import is expected. Losing the table itself is not.
        return False
    row = db.execute("SELECT value FROM control_state WHERE key='controller'").fetchone()
    if not row:
        return allow_empty
    status = json.loads(row[0])
    return (
        isinstance(status, dict)
        and status.get("last_confirmed_action") == "auto"
        and status.get("last_command_unconfirmed") is False
    )


def return_guard(data: Path, *, frozen: bool = False) -> bytes:
    """Compare durable privileges without exporting any user, token or key to the host."""
    db_path = data / DB
    uri = db_path.as_uri() + "?mode=ro"
    if frozen:
        # A stopped read-only volume cannot create SHM. Never ignore uncheckpointed data.
        for suffix in ("-wal", "-journal", ".restore"):
            path = data / (DB + suffix)
            if path.exists() and (path.stat().st_size or suffix == ".restore"):
                raise ValueError("unsettled volume")
        uri += "&immutable=1"
    digest = hashlib.sha256()
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if frozen:
            # Import removes old commands. No action is expected on a watch-only boot.
            if (
                not confirmed_auto(db, allow_empty=True)
                or not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runtime_state'"
                ).fetchone()
                or db.execute(
                    "SELECT 1 FROM runtime_state WHERE key='control.go_live_at'"
                ).fetchone()
            ):
                raise ValueError("control history requires review")
        prefs = dict(db.execute("SELECT key,value FROM settings"))
        if prefs.get("control.operational") != "false" or prefs.get("control.dry_run") != "true":
            raise ValueError("active or unknown control")
        for table, clause in (
            ("users", ""),
            ("auth_tokens", "WHERE kind='access'"),
            ("remote_devices", ""),
            ("settings", "WHERE key LIKE 'web.%' OR key LIKE 'remote.%'"),
        ):
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone():
                if table == "remote_devices":
                    continue
                raise ValueError("missing access store")
            rows = db.execute(f"SELECT * FROM {table} {clause} ORDER BY 1")
            columns = [c[0] for c in rows.description]
            for row in rows:
                values = [
                    (k, v)
                    for k, v in zip(columns, row, strict=True)
                    if k not in ("last_used_at", "last_login_at")
                ]
                digest.update(repr((table, values)).encode())
    for name in FILES:
        # Sending a notification advances the counter but changes no access rights.
        if name != PUSH_COUNTER and name.startswith("secrets/") and (data / name).exists():
            digest.update(name.encode())
            with (data / name).open("rb") as file:
                digest.update(hashlib.file_digest(file, "sha256").digest())
    return digest.digest()


def main() -> None:
    os.umask(0o077)
    data = Path("/var/lib/ems")
    # Report only the step. Never forward a traceback containing personal data.
    stage = 31
    try:
        if sys.argv[1:] == ["verify-return"]:
            stage = 35
            if sys.stdin.buffer.read(33) != return_guard(data, frozen=True):
                raise ValueError("permissions or keys changed")
            return
        receive_copy(sys.stdin.buffer, data, version("ems"))
        stage = 32
        validate(data, Path("/app/config.yaml"))
        stage = 33
        (data / "config.yaml").unlink()
        watch_only(data / DB)
        stage = 34
        full_boot(data)
    except Exception as exc:
        if stage == 31:
            if isinstance(exc, PermissionError):
                stage = 36
            elif isinstance(exc, ValueError):
                stage = {"revision_mismatch": 37, "version_mismatch": 38, "space": 39}.get(
                    str(exc), stage
                )
            elif isinstance(exc, OSError) and exc.errno == 28:
                stage = 39
        raise SystemExit(stage) from None


if __name__ == "__main__":
    main()
