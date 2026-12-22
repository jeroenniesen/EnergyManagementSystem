"""Read only the explicitly selected Home Assistant car battery sensor."""

import hashlib
import re
from collections.abc import Mapping

import httpx

from ems.ha_url import normalize_ha_url
from ems.sources.vehicle import VehicleLevel, read_client


class HomeAssistantVehicle:
    def __init__(self, env: Mapping[str, str], settings: Mapping[str, object]):
        self.entity = env["EMS_EV_HA_ENTITY"]
        if not re.fullmatch(r"sensor\.[a-z0-9_]+", self.entity):
            raise ValueError("Expected one Home Assistant sensor")
        # Never combine a replacement base URL with the saved token for a different host.
        self._settings = None
        if "EMS_EV_HA_URL" in env or "EMS_EV_HA_TOKEN" in env:
            url, token = env["EMS_EV_HA_URL"], env["EMS_EV_HA_TOKEN"]
        else:
            self._settings = settings
            url, token = settings["consumers.ha.url"], settings["consumers.ha.token"]
        self.url = normalize_ha_url(url)
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Home Assistant access missing")
        self.trial_identity = hashlib.sha256(f"{self.url}#{self.entity}".encode()).hexdigest()
        self._token = token

    async def read(self) -> VehicleLevel:
        async with read_client() as client:
            return await self.fetch(client)

    async def fetch(self, client: httpx.AsyncClient) -> VehicleLevel:
        if self._settings is not None and (
            self._settings.get("consumers.ha.token") != self._token
            or normalize_ha_url(self._settings.get("consumers.ha.url", "")) != self.url
        ):
            raise ValueError("Home Assistant configuration changed")
        response = await client.get(
            f"{self.url}/api/states/{self.entity}",
            headers={"Authorization": f"Bearer {self._token}"},
            follow_redirects=False,
        )
        data = response.raise_for_status().json()
        attrs = data["attributes"]
        if (
            data["entity_id"] != self.entity
            or attrs.get("restored")
            or attrs.get("device_class") not in (None, "battery")
        ):
            raise ValueError("Unexpected Home Assistant sensor")
        return VehicleLevel.parse(
            data["state"],
            attrs["unit_of_measurement"],
            data.get("last_reported") or data["last_updated"],
        )
