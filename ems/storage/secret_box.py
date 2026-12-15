"""Encryption at rest for secret-typed settings (#231).

Secret settings (`type="secret"` in `ems.settings.SETTINGS_SCHEMA`: Tibber token, Solcast key,
web access token, …) are stored in the SQLite `settings` table as AES-256-GCM ciphertext. The key
is **host-held and never stored in the database**, so the daily `VACUUM INTO` backups in
`<db_dir>/backups/` (and any copy of the `.sqlite` file) only ever carry ciphertext.

Key source, in order:

1. ``EMS_SECRET_KEY`` env var — urlsafe-base64 of 32 random bytes (Docker / managed installs);
2. ``<db_dir>/secrets/settings.key`` — created on first use (dir 0700, file 0600), next to the
   other host secrets (`secrets/remote/`, `secrets/apns_key.p8`).

Stored form of an encrypted value (the JSON in the `value` column)::

    {"$ems_enc": "v1", "ct": "<urlsafe-b64(nonce || ciphertext+tag)>"}

The setting key is bound in as AES-GCM associated data, so a ciphertext cannot be moved to
another setting. Plain JSON strings in a secret row are legacy plaintext: they still decode (so
an upgrade never loses a token) and `SettingsStore.init()` re-encrypts them in place.

Fail safe: a value that cannot be decrypted (key lost/replaced, tampered row) is treated as
**unset** — the feature that needs it degrades exactly as if the token was never entered, and the
user re-enters it in Settings. It is never returned as garbage and never raises into callers.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_log = logging.getLogger(__name__)

ENV_KEY = "EMS_SECRET_KEY"
KEY_RELPATH = Path("secrets") / "settings.key"
MARKER = "$ems_enc"
VERSION = "v1"
_NONCE_LEN = 12

# Secrets that GUARD access must fail CLOSED: if the shared web token can't be decrypted, treating
# it as unset would silently open writes (no token ⇒ writes open). Instead it decodes to a random
# per-process value nobody knows, so the API stays locked until the key is restored or the row is
# reset (see docs/operator-runbook.md). Every other secret fails safe by reading as unset.
FAIL_CLOSED_KEYS: frozenset[str] = frozenset({"web.auth_token"})
_LOCKED_SENTINEL = base64.urlsafe_b64encode(os.urandom(48)).decode("ascii")

_cache: dict[str, bytes] = {}
_cache_lock = threading.Lock()


class SecretKeyError(RuntimeError):
    """The configured key is malformed (bad env value / corrupt key file)."""


def secret_keys() -> frozenset[str]:
    # Lazy import: ems.settings is the schema owner; keep storage importable without it at import.
    from ems.settings import SECRET_KEYS

    return SECRET_KEYS


def key_path_for(db_path: str) -> Path:
    return Path(os.path.dirname(os.path.abspath(db_path))) / KEY_RELPATH


def _decode_key(raw: str, source: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(raw.strip() + "=" * (-len(raw.strip()) % 4))
    except (binascii.Error, ValueError) as exc:
        raise SecretKeyError(f"{source}: not valid base64") from exc
    if len(key) != 32:
        raise SecretKeyError(f"{source}: expected 32 bytes, got {len(key)}")
    return key


def _encode_key(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).decode("ascii")


def _load_or_create_file_key(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    try:
        # O_EXCL: the EMS, the web-bind probe and the watchdog may race on first boot; exactly one
        # creates the key, the others read it.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _decode_key(path.read_text(encoding="ascii"), str(path))
    key = AESGCM.generate_key(bit_length=256)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(_encode_key(key) + "\n")
        f.flush()
        os.fsync(f.fileno())
    _log.info("secrets: created settings encryption key at %s", path)
    return key


def load_key(db_path: str) -> bytes:
    """The AES-256 key for `db_path`'s secret settings (env override, else the key file)."""
    env = os.environ.get(ENV_KEY, "").strip()
    if env:
        return _decode_key(env, ENV_KEY)
    path = key_path_for(db_path)
    cache_id = str(path)
    with _cache_lock:
        key = _cache.get(cache_id)
        if key is None:
            key = _load_or_create_file_key(path)
            _cache[cache_id] = key
        return key


def _clear_cache() -> None:
    """Tests only: forget cached keys (e.g. after deleting a key file)."""
    with _cache_lock:
        _cache.clear()


def is_encrypted(value: Any) -> bool:
    return isinstance(value, dict) and value.get(MARKER) == VERSION and isinstance(
        value.get("ct"), str)


def encrypt_value(key: bytes, name: str, plaintext: str) -> dict:
    nonce = os.urandom(_NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), name.encode("utf-8"))
    return {MARKER: VERSION, "ct": base64.urlsafe_b64encode(nonce + ct).decode("ascii")}


def decrypt_value(key: bytes, name: str, stored: dict) -> str | None:
    """Plaintext, or None when the value cannot be decrypted (wrong key / tampered)."""
    try:
        blob = base64.urlsafe_b64decode(stored["ct"])
        pt = AESGCM(key).decrypt(blob[:_NONCE_LEN], blob[_NONCE_LEN:], name.encode("utf-8"))
        return pt.decode("utf-8")
    except (InvalidTag, binascii.Error, ValueError, KeyError, UnicodeDecodeError):
        return None


def needs_encryption(name: str, value: Any) -> bool:
    """A secret setting holding a non-empty plaintext string (legacy row or a fresh write)."""
    return name in secret_keys() and isinstance(value, str) and value != ""


def encode_for_store(db_path: str, name: str, value: Any) -> str:
    """JSON text for the `value` column: secrets encrypted, everything else as plain JSON."""
    if needs_encryption(name, value):
        return json.dumps(encrypt_value(load_key(db_path), name, value))
    return json.dumps(value)


_undecryptable_warned: set[tuple[str, str]] = set()


def decode_from_store(db_path: str, name: str, raw: str) -> tuple[bool, Any]:
    """(ok, value) for one stored row. ok=False ⇒ skip the row (corrupt JSON or undecryptable
    secret). Legacy plaintext secrets decode as-is."""
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return False, None
    if not is_encrypted(value):
        return True, value
    try:
        key = load_key(db_path)
    except (SecretKeyError, OSError) as exc:
        return _undecryptable(db_path, name, f"key unavailable ({exc})")
    pt = decrypt_value(key, name, value)
    if pt is None:
        return _undecryptable(db_path, name, "wrong key or tampered value")
    return True, pt


def _undecryptable(db_path: str, name: str, why: str) -> tuple[bool, Any]:
    _warn_once(db_path, name, why)
    if name in FAIL_CLOSED_KEYS:
        return True, _LOCKED_SENTINEL
    return False, None


def _warn_once(db_path: str, name: str, why: str) -> None:
    marker = (db_path, name)
    if marker in _undecryptable_warned:
        return
    _undecryptable_warned.add(marker)
    if name in FAIL_CLOSED_KEYS:
        _log.error("secrets: cannot decrypt stored %s (%s) — keeping the API LOCKED (fail-closed). "
                   "Restore secrets/settings.key (or EMS_SECRET_KEY), sign in with an admin "
                   "account to set a new token, or delete the row: see the operator runbook",
                   name, why)
        return
    _log.warning("secrets: cannot decrypt stored %s (%s) — treating it as unset; re-enter it in "
                 "Settings", name, why)


def scrub_backups(db_path: str) -> int:
    """#231 migration for snapshots taken before encryption at rest: re-encrypt plaintext secret
    rows inside every `<db_dir>/backups/ems-*.sqlite` (same key, so a restore just works).
    Synchronous, best-effort per file; returns the number of rows encrypted. A snapshot that is
    locked/corrupt is skipped and retried next boot."""
    import glob
    import sqlite3

    backups_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")
    names = sorted(secret_keys())
    if not names or not os.path.isdir(backups_dir):
        return 0
    marks = ",".join("?" for _ in names)
    total = 0
    for path in sorted(glob.glob(os.path.join(backups_dir, "ems-*.sqlite"))):
        try:
            con = sqlite3.connect(path, timeout=2.0)
        except sqlite3.Error:
            continue
        try:
            rows = con.execute(
                f"SELECT key, value FROM settings WHERE key IN ({marks})", names).fetchall()
            updates = []
            for name, raw in rows:
                try:
                    value = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if needs_encryption(name, value):
                    updates.append((encode_for_store(db_path, name, value), name))
            if updates:
                con.executemany("UPDATE settings SET value = ? WHERE key = ?", updates)
                con.commit()
                # Reclaim freed pages so the old plaintext doesn't linger in the file.
                con.execute("VACUUM")
                total += len(updates)
        except sqlite3.Error:
            _log.warning("secrets: could not scrub backup %s — retrying next boot", path,
                         exc_info=True)
        finally:
            con.close()
    if total:
        _log.info("secrets: encrypted %d plaintext secret row(s) in older backups", total)
    return total
