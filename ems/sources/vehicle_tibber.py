"""Tibber Data API. Vehicle-only OAuth grant, separate from the price API token."""

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import secrets
import stat
import tempfile
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import httpx

from ems.sources.tibber_inventory import inventory
from ems.sources.vehicle import VehicleLevel, read_client
from ems.storage import secret_box

_log = logging.getLogger(__name__)
API = "https://data-api.tibber.com/v1"
TOKEN = "https://thewall.tibber.com/connect/token"
SCOPE = "data-api-vehicles-read"


SCOPES = f"openid profile email offline_access data-api-user-read data-api-homes-read {SCOPE}"
try:
    _version = version("ems")
except PackageNotFoundError:
    _version = "dev"
USER_AGENT = f"EMS/{_version} httpx/{httpx.__version__}"


async def vehicle_get(client, suffix: str, access_token: str):
    """Retry safe reads only. Never replay a code or a rotating refresh token."""
    headers = {"Authorization": "Bearer " + access_token, "User-Agent": USER_AGENT}
    for attempt in range(3):
        response = await client.get(API + suffix, headers=headers, follow_redirects=False)
        if response.status_code not in (500, 502, 503, 504) or attempt == 2:
            break
        if "retry-after" in response.headers:
            # A server-requested pause may exceed the interactive request budget.
            break
        await asyncio.sleep(secrets.randbelow(400 * 2**attempt) / 1000)
    return response


class GrantUnreadable(ValueError):
    """The stored authorization cannot be opened or is incomplete."""


def check_scope(payload):
    granted = payload.get("scope")
    if granted is not None and SCOPE not in granted.split():
        raise ValueError("Vehicle permission missing")


def save_grant(path: Path, grant: dict):
    # Rotate before using the new token. Never write secrets to a web setting/export.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            json.dump(grant, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


class TibberVehicle:
    def __init__(self, path: Path, *, db_path: str | None = None):
        self.trial_identity = None
        self.inventory = None
        self.db_path = db_path
        self.path = path
        self._pending: tuple[dict, dict] | None = None
        if not path.is_absolute():
            raise ValueError("Expected absolute path to the Tibber grant")

    def _load(self):
        try:
            grant = self._read_grant()
            self.trial_identity = hashlib.sha256(
                json.dumps([grant["home_id"], grant["device_id"]]).encode()
            ).hexdigest()
            return grant
        except (ValueError, KeyError, TypeError, RecursionError, secret_box.SecretKeyError):
            self.trial_identity = None
            raise GrantUnreadable("Unreadable Tibber authorization") from None
        except OSError:
            self.trial_identity = None
            raise

    def _read_grant(self):
        with os.fdopen(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise ValueError("Expected an owner-only Tibber grant")
            grant = json.load(f)
        if self.db_path:
            if not secret_box.is_encrypted(grant):
                raise GrantUnreadable
            clear = secret_box.decrypt_value(
                secret_box.load_key(self.db_path), "vehicle.tibber", grant
            )
            if not clear:
                raise ValueError("Unreadable authorization")
            grant = json.loads(clear)
        self.validate(grant)
        return grant

    @staticmethod
    def validate(grant):
        for key in ("home_id", "device_id"):
            if not re.fullmatch(r"[a-zA-Z0-9_:-]{1,256}", grant[key]):
                raise ValueError("Invalid Tibber ID")
        for key in ("access_token", "refresh_token", "client_id"):
            if not isinstance(grant[key], str) or not grant[key].strip():
                raise ValueError("Incomplete Tibber authorization")
        if not grant.get("client_secret") and grant.get("pkce") is not True:
            raise ValueError("Missing client credentials")

    def save(self, grant):
        self.validate(grant)
        if self.db_path:
            key = secret_box.load_key(self.db_path)
            grant = secret_box.encrypt_value(key, "vehicle.tibber", json.dumps(grant))
        save_grant(self.path, grant)

    def _persist(self):
        if self._pending is None:
            return
        before, rotated = self._pending
        if self._load() != before:
            self._pending = None
            raise ValueError("Tibber authorization changed")
        try:
            self.save(rotated)
        except OSError:
            _log.warning("Cannot store renewed car authorization. Retrying on next poll.")
            raise
        self._pending = None

    async def read(self) -> VehicleLevel:
        async with read_client() as client:
            return await self.fetch(client)

    async def fetch(self, client: httpx.AsyncClient) -> VehicleLevel:
        self.inventory = None
        # A token may be single-use. Retry the write before another refresh,
        # without replacing an owner's newly linked car or recreating a removed grant.
        self._persist()
        g = self._load()
        suffix = f"/homes/{g['home_id']}/devices/{g['device_id']}"

        async def device():
            return await vehicle_get(client, suffix, g["access_token"])

        response = await device()
        if response.status_code == 401:
            token = await client.post(
                TOKEN,
                headers={"User-Agent": USER_AGENT},
                data={
                    "grant_type": "refresh_token",
                    "client_id": g["client_id"],
                    **({"client_secret": g["client_secret"]} if g.get("client_secret") else {}),
                    "refresh_token": g["refresh_token"],
                },
                follow_redirects=False,
            )
            fresh = token.raise_for_status().json()
            check_scope(fresh)
            before = g.copy()
            g["access_token"] = fresh["access_token"]
            if fresh.get("refresh_token"):
                g["refresh_token"] = fresh["refresh_token"]
            if not isinstance(g["access_token"], str) or not g["access_token"]:
                raise ValueError("Missing Tibber access token")
            self._pending = before, g
            self._persist()
            response = await device()
        data = response.raise_for_status().json()
        if isinstance(data, dict) and data.get("id") == g["device_id"]:
            self.inventory = inventory(data)
        level = observation(data, g["device_id"])
        if self.db_path and self._load() == g:
            from datetime import UTC, datetime

            before = g.get("reading")
            if level.reported_at <= datetime.now(UTC) and (
                not before or level.reported_at > datetime.fromisoformat(before[1])
            ):
                g["reading"] = [level.pct, level.reported_at.isoformat()]
                self.save(g)
        return level


def observation(data, device_id):
    if data["id"] != device_id:
        raise ValueError("Unexpected vehicle")
    # Never substitute the charge target, range or the charger power.
    [level] = [c for c in data["capabilities"] if c["id"] == "storage.stateOfCharge"]
    reading = VehicleLevel.parse(level["value"], level["unit"], data["status"]["lastSeen"])
    return replace(reading, extras=_extras(data["capabilities"]))


def _extras(capabilities):
    """Range and charge limit as the car reports them, for the device overview only."""
    result = []
    for source, key, scales in (
        ("range.remaining", "range", {"km": 1, "m": 0.001, "mi": 1.609344}),
        ("storage.targetStateOfCharge", "charge_limit", {"%": 1, "percent": 1}),
    ):
        found = [c for c in capabilities if c["id"] == source]
        if len(found) != 1 or found[0].get("unit") not in scales:
            continue
        try:
            value = float(found[0]["value"]) * scales[found[0]["unit"]]
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            result.append((key, value))
    return tuple(result)
