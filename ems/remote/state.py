"""Remote-access state on the Mini: keys and enrolment (#501).

Everything lives in ``<data dir>/secrets/remote/`` (directory 0700, files 0600) and is included
in EMS backups:

- ``relay_ed25519.key`` — signs enrolment and every tunnel login; the relay stores only the
  public half, so a leaked relay database lets nobody log in as this Mini;
- ``tls.key`` — the long-lived TLS key every certificate for this Mini is issued for (the app pins
  its SPKI); ``tls_backup.key`` — the backup pin, never used online;
- ``state.json`` — mini id, hostnames, whether remote access is on. No secrets.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

RELAY_KEY = "relay_ed25519.key"
TLS_KEY = "tls.key"
TLS_BACKUP_KEY = "tls_backup.key"
STATE = "state.json"


@dataclass
class Enrolment:
    mini_id: str
    hostname: str
    relay_hostname: str
    enrolled_at: str
    enabled: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def spki_sha256(private_key) -> str:
    """base64 SHA-256 of the SubjectPublicKeyInfo — the pin the app stores."""
    return spki_sha256_public(private_key.public_key())


def spki_sha256_public(public_key) -> str:
    der = public_key.public_bytes(serialization.Encoding.DER,
                                  serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(der).digest()).decode("ascii")


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


class RemoteState:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / "secrets" / "remote"

    # keys -----------------------------------------------------------------------------------

    def ensure_keys(self) -> None:
        """Create the three keys once; existing keys are never replaced."""
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        os.chmod(self.dir.parent, 0o700)
        if not (self.dir / RELAY_KEY).exists():
            _write_private(self.dir / RELAY_KEY, _pem(Ed25519PrivateKey.generate()))
        for name in (TLS_KEY, TLS_BACKUP_KEY):
            if not (self.dir / name).exists():
                _write_private(self.dir / name, _pem(ec.generate_private_key(ec.SECP256R1())))

    def _load(self, name: str):
        return serialization.load_pem_private_key((self.dir / name).read_bytes(), password=None)

    def relay_key(self) -> Ed25519PrivateKey:
        return self._load(RELAY_KEY)

    def relay_public_key(self) -> str:
        raw = self.relay_key().public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return b64url(raw)

    def tls_key_path(self) -> Path:
        return self.dir / TLS_KEY

    def pins(self) -> dict[str, str]:
        return {"primary": spki_sha256(self._load(TLS_KEY)),
                "backup": spki_sha256(self._load(TLS_BACKUP_KEY))}

    # enrolment ------------------------------------------------------------------------------

    def damaged(self) -> bool:
        """state.json exists but cannot be read: not the same as never enrolled."""
        return (self.dir / STATE).exists() and self.load() is None

    def load(self) -> Enrolment | None:
        try:
            data = json.loads((self.dir / STATE).read_text(encoding="utf-8"))
            known = {f.name for f in dataclasses.fields(Enrolment)}
            # Fields of older versions (the frp port and token) are ignored.
            return Enrolment(**{k: v for k, v in data.items() if k in known})
        except (OSError, ValueError, TypeError):
            return None

    def save(self, enrolment: Enrolment) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        _write_private(self.dir / STATE, json.dumps(asdict(enrolment), indent=1).encode())

    def forget(self) -> None:
        """Leave the relay: drop the enrolment and the relay key (a new enrolment gets a new id
        and key). The TLS keys stay, so re-enrolling keeps the app's pins valid."""
        for name in (STATE, RELAY_KEY):
            with contextlib.suppress(FileNotFoundError):
                (self.dir / name).unlink()

    def wipe(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)
