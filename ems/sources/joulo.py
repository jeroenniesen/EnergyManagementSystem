"""One charger, read-only. Keep provider IDs, tokens, tags and payloads out of snapshots."""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol
from uuid import UUID

import httpx

from ems.household_review import stamp, valid


@dataclass(frozen=True)
class Transaction:
    start: datetime
    end: datetime
    wh: int
    eligible: bool | None
    cents: int | None


class ReimbursementReader(Protocol):
    async def sessions(self, start: datetime, end: datetime) -> list[Transaction]: ...
    async def position(self, year: int) -> dict: ...


def scaled(number, scale: int) -> int:
    if not valid(number) or not 0 <= number < 10**8:
        raise ValueError("Invalid Joulo value")
    return int((Decimal(str(number)) * scale).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def transaction(row):
    start, end = stamp(row["started_at"]), stamp(row["ended_at"])
    energy = scaled(row["kwh"], 1000)
    if start >= end:
        raise ValueError("Invalid session window")
    first, last = row.get("meter_start_wh"), row.get("meter_stop_wh")
    if first is not None and last is not None:
        if not valid(first) or not valid(last) or first < 0 or abs(last - first - energy) > 10:
            raise ValueError("Invalid meter readings")
    eligible = row.get("counts_for_ere")
    estimate = row.get("estimated_euro")
    cents = None
    if eligible is False:
        cents = 0
    elif eligible is True and estimate is not None:
        cents = scaled(estimate, 100)
    return Transaction(start, end, energy, eligible if isinstance(eligible, bool) else None, cents)


class Joulo:
    def __init__(self, token: str, charger: str, *, transport=None):
        self._charger = str(UUID(charger))
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("Invalid Joulo configuration")
        self._token = token
        self._transport = transport

    def _client(self):
        return httpx.AsyncClient(
            base_url="https://api.joulo.nl/functions/v1/api/",
            headers={"Authorization": f"Bearer {self._token}"},
            follow_redirects=False,
            trust_env=False,
            timeout=8,
            transport=self._transport,
        )

    async def sessions(self, start, end):
        async with self._client() as client:
            return await self._pages(client, start, end)

    async def _pages(self, client, start, end):
        unique = {}
        for offset in range(0, 2000, 100):
            response = await client.get(
                "sessions",
                params={
                    "charger_id": self._charger,
                    "limit": 100,
                    "offset": offset,
                    "from": start.isoformat(),
                    "to": end.isoformat(),
                },
            )
            response.raise_for_status()
            rows = response.json()["sessions"]
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("Invalid Joulo page")
            for row in rows:
                if row["charger_id"] != self._charger:
                    raise ValueError("Wrong charger")
                if row["status"] != "completed":
                    continue
                key = UUID(row["id"])
                item = transaction(row)
                if unique.setdefault(key, item) != item:
                    raise ValueError("Conflicting session")
            if len(rows) < 100:
                return sorted(unique.values(), key=lambda x: x.start)
        raise ValueError("Incomplete Joulo history")

    async def position(self, year):
        async with self._client() as client:
            response = await client.get("ere-position", params={"year": year})
            response.raise_for_status()
            item = response.json()
        if item["compliance_year"] != year:
            raise ValueError("Wrong year")
        return {key: scaled(item[key]["net_eur"], 100) for key in ("paid", "payable", "reserved")}
