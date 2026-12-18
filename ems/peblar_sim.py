"""Offline, deterministic charger scenarios. Run with python -m ems.peblar_sim.

Only the test harness knows the scenario. EMS consumers see ChargerReader.read().
The synthetic electrical values below are examples, never installation defaults.
"""

from dataclasses import dataclass
from enum import StrEnum

from ems.sources.charger import Reading, State
from ems.sources.peblar import decode


class Scenario(StrEnum):
    UNPLUGGED = "unplugged"
    CONNECTED = "connected"
    AWAITING_AUTH = "awaiting_auth"
    CHARGING = "charging"
    PAUSED = "paused"
    FULL = "full"
    BLOCKED = "blocked"
    BLOCKED_C = "blocked_c"
    FAULT = "fault"


@dataclass(frozen=True)
class Sample:
    scenario: Scenario
    seconds: int = 0
    online: bool = True
    available_a: int = 16


class Simulator:
    """Synthetic AC meter at 230 V per active phase, unity power factor."""

    def __init__(self, phases: int = 3, car_phases: int = 3):
        if any(type(n) is not int or n not in (1, 3) for n in (phases, car_phases)):
            raise ValueError("Simulate one or three phases")
        self._phases = phases
        self._active = min(phases, car_phases)
        self._sample = Sample(Scenario.UNPLUGGED)
        self._session_ws = 0
        self._total_ws = 0
        self._new_session = True

    def advance(self, sample: Sample) -> None:
        """Replay a fixture for an interval. Loss of telemetry does not stop the charger."""
        if (
            not isinstance(sample.scenario, Scenario)
            or type(sample.seconds) is not int
            or sample.seconds < 0
            or type(sample.available_a) is not int
            or sample.available_a < 0
            or type(sample.online) is not bool
        ):
            raise ValueError("Invalid fixture")
        if sample.scenario is Scenario.CHARGING and sample.available_a == 0:
            raise ValueError("Use a paused or blocked scenario at zero current")
        self._sample = sample
        if sample.scenario is Scenario.UNPLUGGED:
            # The last session counter stays readable until the next session starts.
            self._new_session = True
        if sample.scenario is Scenario.CHARGING:
            if self._new_session:
                self._session_ws = 0
                self._new_session = False
            ws = self._power_w * sample.seconds
            self._session_ws += ws
            self._total_ws += ws

    @property
    def _limit_a(self) -> int:
        return min(16, self._sample.available_a)

    @property
    def _power_w(self) -> int:
        return (
            230 * self._limit_a * self._active if self._sample.scenario is Scenario.CHARGING else 0
        )

    def read(self) -> Reading:
        if not self._sample.online:
            return Reading(State.OFFLINE)
        mode = self._sample.scenario
        cp = {
            Scenario.UNPLUGGED: "State A",
            Scenario.CHARGING: "State C",
            Scenario.BLOCKED_C: "State C",
            Scenario.FAULT: "State F",
        }.get(mode, "State B")
        blocked = mode in (Scenario.BLOCKED, Scenario.BLOCKED_C)
        source = "Dynamic load balancing" if self._limit_a < 16 else "Installation limit"
        current_ma = self._limit_a * 1000 if mode is Scenario.CHARGING else 0
        return decode(
            {"ApiVersion": "1.0", "AccessMode": "ReadOnly"},
            {
                "FirmwareVersion": "sim-1.0",
                "PhaseCount": self._phases,
                "Force1PhaseAllowed": False,
                "ActiveErrorCodes": [],
                "ActiveWarningCodes": [],
            },
            {
                "CpState": cp,
                "Force1Phase": False,
                "ChargeCurrentLimit": 16000,
                "ChargeCurrentLimitActual": 0 if blocked else 1000 * self._limit_a,
                "ChargeCurrentLimitSource": "OCPP smart charging" if blocked else source,
            },
            {
                "PowerTotal": self._power_w,
                "CurrentPhase1": current_ma,
                "CurrentPhase2": current_ma if self._active == 3 else 0,
                "CurrentPhase3": current_ma if self._active == 3 else 0,
                "EnergySession": self._session_ws // 3600,
                "EnergyTotal": self._total_ws // 3600,
            },
        )


def main() -> None:
    sim = Simulator()
    print("Offline simulation only. Synthetic values.")
    print("Scenario          Observed       Power W   Session Wh   Limit mA   Source")
    for step in (
        Sample(Scenario.UNPLUGGED),
        Sample(Scenario.CONNECTED),
        Sample(Scenario.AWAITING_AUTH),
        Sample(Scenario.CHARGING, 900),
        Sample(Scenario.PAUSED, 300),
        Sample(Scenario.BLOCKED, 300),
        Sample(Scenario.CHARGING, 900, available_a=8),
        Sample(Scenario.CHARGING, 60, online=False),
        Sample(Scenario.FULL),
        Sample(Scenario.UNPLUGGED),
        Sample(Scenario.FAULT),
    ):
        sim.advance(step)
        r = sim.read()
        print(
            f"{step.scenario:<17} {r.state:<14} {str(r.power_w):>7} {str(r.session_wh):>12}"
            f" {str(r.effective_ma):>10}   {r.limit_source or '-'}"
        )


if __name__ == "__main__":
    main()
