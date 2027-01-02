"""What every plug brand must be able to tell EMS, whatever its own API looks like.

An adapter translates a vendor payload into the shared entity keys of ``ems.devices`` and never
invents its own names. EMS calculates with `watts` and `kwh`. Everything else in `values` is extra
device data: shown to the resident, never used in a calculation and never stored.

Adding a brand: implement `PlugAdapter` and register it in `ems/web/routes/plugs.py`. The report,
the web page and the iPhone app need no new fields."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import NamedTuple, Protocol

Value = float | bool | str

# key -> name and options, each as (Dutch, English).
_ON_OFF = {"on": ("Aan", "On"), "off": ("Uit", "Off")}
SETTINGS: dict[str, tuple[tuple[str, str], dict[str, tuple[str, str]]]] = {
    "power_on_state": (
        ("Na stroomuitval", "After a power cut"),
        {"restore": ("Laatste stand", "Last state"), **_ON_OFF},
    ),
    "led": (
        ("Lampje", "Light"),
        {
            "power": ("Toont verbruik", "Shows power use"),
            "switch": ("Toont aan of uit", "Shows on or off"),
            "off": ("Uit", "Off"),
        },
    ),
    "switch_lock": (("Vergrendeld op aan", "Locked on"), _ON_OFF),
}
ACTIONS: dict[str, tuple[str, str]] = {
    "turn_on": ("Zet aan", "Turn on"),
    "turn_off": ("Zet uit", "Turn off"),
    "identify": ("Laat lampje knipperen", "Blink the light"),
}
# These change the power to the appliance, so the owner has to allow them per plug.
SWITCH_ACTIONS = ("turn_on", "turn_off")
# How careful the switch of a plug is. The resident can choose another one per plug.
GUARDS = ("direct", "ask", "locked")
# These have to stay on. Lists show a lock; the switch is only on the page of the device.
_STAYS_ON = frozenset({"fridge", "freezer", "network", "aquarium", "pond"})
# Turning these on without somebody next to it can start a fire.
_HOT = frozenset({"iron", "heater", "airfryer", "kettle", "coffee", "microwave"})
# Turning these off loses work or stops a programme halfway. Nobody knows what "other" is.
_BUSY = frozenset({"computer", "office", "console", "washer", "dryer", "combo", "dishwasher",
                   "boiler", "other"})


def usual_guard(kind: str) -> str:
    return "locked" if kind in _STAYS_ON else "ask" if kind in _HOT | _BUSY else "direct"


def asks_first(kind: str, guard: str, action: str) -> bool:
    """Does a tap on this switch need a question first?"""
    if guard == "ask" and usual_guard(kind) == "ask":
        return action == ("turn_on" if kind in _HOT else "turn_off")
    return guard == "ask" or (guard == "locked" and action == "turn_off")


# Settings that can change the power as well: "locked on" switches the plug on. The value named
# here needs a confirmation.
POWER_SETTINGS = {"power_on_state": "off", "switch_lock": "on"}


@dataclass(frozen=True)
class Details:
    """One outlet as it was at the last reading. `hardware` is the MAC and stays inside EMS."""

    model: str = ""
    firmware: str = ""
    values: Mapping[str, Value] = field(default_factory=dict)
    settings: Mapping[str, str] = field(default_factory=dict)
    actions: tuple[str, ...] = ()
    hardware: str = ""
    directional: bool = False  # the meter tells use and feed-in apart


@dataclass(frozen=True)
class Reading:
    watts: float | None = None
    kwh: float | None = None
    details: Details | None = field(default=None, compare=False)
    # When the device said so, for a hub that passes on older readings. None: just now.
    at: datetime | None = field(default=None, compare=False)

    counter_at: datetime | None = field(default=None, compare=False)
    # A hub only repeats a value when it changes. These say until when the value surely
    # held. `at` keeps the device's own time, because the device roles accept recent values only.
    power_holds: datetime | None = field(default=None, compare=False)
    counter_holds: datetime | None = field(default=None, compare=False)

    @property
    def hardware(self) -> str:
        return self.details.hardware if self.details else ""

    def measured_at(self, received: float) -> float:
        known = [t.timestamp() for t in (self.at, self.power_holds) if t]
        return min(received, max(known)) if known else received

    def counted_at(self, received: float) -> float:
        known = [t.timestamp() for t in (self.counter_at, self.counter_holds) if t]
        if known:
            return min(received, max(known))
        return self.measured_at(received)

    def old_since(self, received: float) -> datetime | None:
        """When power that is not zero was measured, if that is too long ago to call it now."""
        old = self.watts and self.at and received - self.at.timestamp() > 150
        return self.at if old else None

    @property
    def usable(self) -> bool:
        return self.watts is not None or self.kwh is not None


def number(x, scale=1, *, signed=False):
    """A finite number, or None. Negative values are refused unless `signed`."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x) * scale
        return v if math.isfinite(v) and (signed or v >= 0) else None
    except (ValueError, TypeError, OverflowError):
        return None


def text(x, limit=48) -> str:
    """A short printable string from a device. Anything else becomes empty."""
    return "".join(c for c in x if c.isprintable())[:limit].strip() if isinstance(x, str) else ""


def flow(watts) -> tuple[float | None, float | None]:
    """Split signed power into used and fed in. Feeding in means using 0 W, not unknown."""
    value = number(watts, signed=True)
    if value is None:
        return None, None
    return max(0.0, value), max(0.0, -value)


def production(reading: Reading) -> float | None:
    """Solar power of panels on a plug. Meters that report a direction show what flows back, so a
    small draw at night is 0. Other plugs only know an amount, and the resident said it is solar."""
    fed_in = reading.details.values.get("feed_in") if reading.details else None
    if fed_in is not None:
        return float(fed_in)
    if reading.watts is None:
        return None
    return 0.0 if reading.details and reading.details.directional else reading.watts


def known(values: Mapping[str, Value | None]) -> dict[str, Value]:
    """Only what the device really reported. Missing stays missing, never zero."""
    return {k: v for k, v in values.items() if v is not None and v != ""}


def mac(value: object) -> str:
    """A MAC address as twelve lowercase hex digits, or empty."""
    raw = str(value or "").lower().replace(":", "").replace("-", "")
    return raw if len(raw) == 12 and all(c in "0123456789abcdef" for c in raw) else ""


class NeedsAccess(Exception):
    """The resident has to do something first: press the button or type the password."""

    def __init__(self, step: str) -> None:
        super().__init__(step)
        self.step = step  # "confirm" | "password"


class AccessDenied(Exception):
    """The plug refused the stored access. Ask the resident to connect it again."""


class Refused(Exception):
    """The plug or hub is reachable and said no. `code` is stable for the apps."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Resolved(Exception):
    """Access was granted and now the outlets are known. Nothing was linked yet."""

    def __init__(self, sources: list[str], secret: str | None) -> None:
        super().__init__("resolved")
        self.sources, self.secret = sources, secret


class PartialAccess(Exception):
    """Access was granted but the first reading failed. Keep the secret for the next try."""

    def __init__(self, secret: str) -> None:
        super().__init__("partial")
        self.secret = secret


class Found(NamedTuple):
    label: str
    reading: Reading
    locked: bool = False  # measurements appear once access is granted
    detail: str = ""  # room and model, to recognise it in a long list
    other: bool = False  # probably not a plug, such as a meter, battery or price sensor
    room: str = ""


Secrets = Mapping[str, str | None]  # source -> stored secret


class PlugAdapter(Protocol):
    """One brand or hub. `source` is a stable outlet id, `secret` is opaque and kept encrypted."""

    async def discover(self, linked: Secrets) -> dict[str, Found]: ...

    async def check(
        self, source: str, secret: str | None, password: str
    ) -> tuple[Reading, str | None]:
        """Read one outlet before it is linked. Raises NeedsAccess for a button or password."""
        ...

    async def sample(self, linked: Secrets) -> dict[str, Reading | AccessDenied]: ...

    async def run(self, source: str, secret: str | None, action: str) -> None: ...

    async def configure(self, source: str, secret: str | None, key: str, value: str) -> None: ...
