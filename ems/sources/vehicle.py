"""Read-only port. A vehicle reports its own state of charge, never charger energy."""

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import httpx


@dataclass(frozen=True)
class VehicleLevel:
    pct: float
    reported_at: datetime
    # Other readings of the car, already in the unit of ems.devices. Shown, never calculated with.
    extras: tuple[tuple[str, float], ...] = field(default=(), compare=False)

    def __post_init__(self):
        if (
            type(self.pct) not in (int, float)
            or not math.isfinite(self.pct)
            or not 0 <= self.pct <= 100
            or self.reported_at.utcoffset() is None
        ):
            raise ValueError("Invalid vehicle battery observation")

    @classmethod
    def parse(cls, value, unit, stamp):
        if unit not in ("%", "percent") or type(value) not in (str, int, float):
            raise ValueError("Expected a percent reading")
        return cls(float(value), datetime.fromisoformat(stamp))


class VehicleReader(Protocol):
    async def read(self) -> VehicleLevel: ...


def read_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False)
