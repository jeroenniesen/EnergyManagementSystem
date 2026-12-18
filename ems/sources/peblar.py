"""Read-only Peblar WLAC v1 contract. No network, credentials or command path.

API schema: https://developer.peblar.com/local-rest-api/openapi.bundled.yaml
Keep raw meter units (mA, W, Wh). The EV's battery percentage is not a meter value.
"""

from collections.abc import Mapping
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


def _integer(value: object) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("Expected a non-negative integer")
    return value


def _codes(value: object) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise ValueError("Expected a list of codes")
    return tuple(_integer(code) for code in value)


def decode(
    health: Mapping[str, object],
    system: Mapping[str, object],
    interface: Mapping[str, object],
    meter: Mapping[str, object],
) -> Reading:
    """One complete poll. Never interpret incomplete data or zero W as a full car."""
    if not all(isinstance(part, Mapping) for part in (health, system, interface, meter)):
        return Reading(State.UNKNOWN)
    access = health.get("AccessMode")
    firmware = system.get("FirmwareVersion")
    single = system.get("Force1PhaseAllowed")
    source = interface.get("ChargeCurrentLimitSource")
    if (
        health.get("ApiVersion") != "1.0"
        or access not in ("ReadOnly", "ReadWrite")
        or not isinstance(firmware, str)
        or not firmware.strip()
        or not isinstance(single, bool)
        or ("Force1Phase" in interface and type(interface["Force1Phase"]) is not bool)
        or not isinstance(source, str)
        or not source.strip()
    ):
        return Reading(State.UNKNOWN)
    try:
        phases = _integer(system["PhaseCount"])
        if phases not in (1, 3):
            return Reading(State.UNKNOWN)
        errors = _codes(system["ActiveErrorCodes"])
        cp = interface["CpState"]
        power = _integer(meter["PowerTotal"])
        currents = (
            _integer(meter["CurrentPhase1"]),
            _integer(meter["CurrentPhase2"]),
            _integer(meter["CurrentPhase3"]),
        )
        if errors or cp in ("State D", "State E", "State F", "State Invalid"):
            state = State.FAULT
        elif cp == "State A" and power == 0 and not any(currents):
            state = State.UNPLUGGED
        elif cp in ("State B", "State C") and power == 0 and not any(currents):
            # Authorization, a pause and completion can all look like this.
            state = State.CONNECTED
        elif cp == "State C" and power > 0 and any(currents):
            state = State.CHARGING
        else:
            state = State.UNKNOWN

        return Reading(
            state=state,
            power_w=power,
            session_wh=_integer(meter["EnergySession"]),
            total_wh=_integer(meter["EnergyTotal"]),
            currents_ma=currents,
            requested_ma=_integer(interface["ChargeCurrentLimit"]),
            effective_ma=_integer(interface["ChargeCurrentLimitActual"]),
            limit_source=source,
            phase_count=phases,
            access_mode=access,
            firmware=firmware,
            force_single_allowed=single,
            forced_single=interface.get("Force1Phase"),
            errors=errors,
            warnings=_codes(system["ActiveWarningCodes"]),
        )
    except (KeyError, ValueError):
        return Reading(State.UNKNOWN)
