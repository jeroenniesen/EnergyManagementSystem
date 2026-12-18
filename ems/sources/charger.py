"""Normalized read-only charger contract. Positive W and cumulative Wh, never inferred SoC."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class State(StrEnum):
    UNPLUGGED = "unplugged"
    CONNECTED = "connected"
    CHARGING = "charging"
    FAULT = "fault"
    UNKNOWN = "unknown"
    OFFLINE = "offline"


@dataclass(frozen=True)
class Reading:
    state: State
    power_w: int | None = None
    session_wh: int | None = None  # may refer to a previous session, even when plugged in
    total_wh: int | None = None
    currents_ma: tuple[int, int, int] | None = None
    requested_ma: int | None = None
    effective_ma: int | None = None
    limit_source: str | None = None
    phase_count: int | None = None
    access_mode: str | None = None
    firmware: str | None = None
    force_single_allowed: bool | None = None
    forced_single: bool | None = None
    errors: tuple[int, ...] = ()
    warnings: tuple[int, ...] = ()


class ChargerReader(Protocol):
    def read(self) -> Reading: ...
