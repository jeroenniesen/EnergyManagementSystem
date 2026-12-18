"""Tibber Data API. Vehicle-only OAuth grant, separate from the price API token."""

import json
import os
import re
import stat
import tempfile
from pathlib import Path

import httpx

from ems.sources.vehicle import VehicleLevel, read_client

API = "https://data-api.tibber.com/v1"
TOKEN = "https://thewall.tibber.com/connect/token"
SCOPE = "data-api-vehicles-read"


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
    def __init__(self, path: Path):
        self.path = path
        if not path.is_absolute():
            raise ValueError("Expected absolute path to the Tibber grant")

    def _load(self):
        with os.fdopen(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise ValueError("Expected an owner-only Tibber grant")
            grant = json.load(f)
        for key in ("home_id", "device_id"):
            if not re.fullmatch(r"[a-zA-Z0-9_:-]{1,256}", grant[key]):
                raise ValueError("Invalid Tibber ID")
        for key in ("access_token", "refresh_token", "client_id", "client_secret"):
            if not isinstance(grant[key], str) or not grant[key].strip():
                raise ValueError("Incomplete Tibber authorization")
        return grant

    async def read(self) -> VehicleLevel:
        async with read_client() as client:
            return await self.fetch(client)

    async def fetch(self, client: httpx.AsyncClient) -> VehicleLevel:
        g = self._load()
        url = f"{API}/homes/{g['home_id']}/devices/{g['device_id']}"

        async def device():
            return await client.get(
                url,
                headers={"Authorization": "Bearer " + g["access_token"]},
                follow_redirects=False,
            )

        response = await device()
        if response.status_code == 401:
            token = await client.post(
                TOKEN,
                data={
                    "grant_type": "refresh_token",
                    "client_id": g["client_id"],
                    "client_secret": g["client_secret"],
                    "refresh_token": g["refresh_token"],
                },
                follow_redirects=False,
            )
            fresh = token.raise_for_status().json()
            check_scope(fresh)
            g["access_token"] = fresh["access_token"]
            if fresh.get("refresh_token"):
                g["refresh_token"] = fresh["refresh_token"]
            if not isinstance(g["access_token"], str) or not g["access_token"]:
                raise ValueError("Missing Tibber access token")
            save_grant(self.path, g)
            response = await device()
        data = response.raise_for_status().json()
        if data["id"] != g["device_id"]:
            raise ValueError("Unexpected vehicle")
        # Never substitute the charge target, range or the charger power.
        [level] = [c for c in data["capabilities"] if c["id"] == "storage.stateOfCharge"]
        return VehicleLevel.parse(level["value"], level["unit"], data["status"]["lastSeen"])
