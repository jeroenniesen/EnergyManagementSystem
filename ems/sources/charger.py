"""Normalized read-only charger contract. Positive W and cumulative Wh, never inferred SoC."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


def has_home_balancer(settings: Mapping[str, object] | None) -> bool:
    return settings is not None and settings.get("house.charger_load_balancing") is True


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
    household_limited: bool = False  # explicit adapter evidence, never inferred from low power

    def home_limit(self, settings: Mapping[str, object] | None) -> str | None:
        """A house setting declares intent. Only the device can report an active limit."""
        if (
            self.household_limited is not True
            or self.state not in (State.CONNECTED, State.CHARGING)
            or self.errors
            or self.warnings
            or type(self.effective_ma) is not int
            or type(self.requested_ma) is not int
            or not 0 <= self.effective_ma < self.requested_ma
        ):
            return None
        return "confirmed" if has_home_balancer(settings) else "detected"


class ChargerReader(Protocol):
    def read(self) -> Reading: ...
