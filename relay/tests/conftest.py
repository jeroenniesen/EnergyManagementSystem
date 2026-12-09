from __future__ import annotations

import asyncio
import os
import secrets
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from ems_relay import crypto
from ems_relay.config import RelayConfig
from ems_relay.nginx_map import MapWriter
from ems_relay.service import RelayService
from ems_relay.store.sqlite import SqliteStore

AZURITE = os.environ.get("RELAY_TEST_AZURITE")  # connection string, set in CI with Azurite


def run(coro):
    return asyncio.run(coro)


class MiniKey:
    """A fake Mini: its Ed25519 key and helpers to sign like the real one will."""

    def __init__(self) -> None:
        self.key = Ed25519PrivateKey.generate()
        self.public = crypto.b64url(
            self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        )

    def sign(self, purpose: str, mini_id: str, ts: int | None = None, nonce: str | None = None,
             digest: str = "-") -> tuple[int, str, str]:
        ts = int(time.time()) if ts is None else ts
        nonce = nonce or secrets.token_urlsafe(16)
        sig = self.key.sign(crypto.signing_message(purpose, mini_id, ts, nonce, digest))
        return ts, nonce, crypto.b64url(sig)

    def enroll_body(self, invite: str, **over) -> dict:
        ts, nonce, sig = self.sign("enroll", "-", digest=crypto.invite_hash(invite))
        body = {"invite": invite, "public_key": self.public, "ts": ts, "nonce": nonce,
                "signature": sig}
        body.update(over)
        return body

    def login(self, mini_id: str, run_id: str = "", **meta_over) -> dict:
        ts, nonce, sig = self.sign("frp-login", mini_id)
        metas = {"mini_id": mini_id, "ts": str(ts), "nonce": nonce, "sig": sig}
        metas.update(meta_over)
        return {"version": "0.61.0", "user": mini_id, "run_id": run_id, "metas": metas,
                "client_address": "203.0.113.7:51000", "privilege_key": "x", "timestamp": ts}


@pytest.fixture
def cfg(tmp_path) -> RelayConfig:
    return RelayConfig(
        relay_hostname="relay.example.test",
        mini_zone="home.example.test",
        store_url="sqlite::memory:",
        frp_token="t" * 40,
        nginx_map_path=tmp_path / "minis.map",
    )


@pytest.fixture
def store():
    s = SqliteStore(":memory:")
    run(s.open())
    yield s
    run(s.close())


@pytest.fixture
def service(cfg, store) -> RelayService:
    return RelayService(cfg, store, MapWriter(cfg.nginx_map_path))


@pytest.fixture
def mini_key() -> MiniKey:
    return MiniKey()
