"""One device model for every smart plug brand: device → entities, settings and actions.

An adapter translates a vendor payload into the shared keys below and never invents its own names,
so "power" means the same for a Shelly, a HomeWizard socket, a Matter plug and a Home Assistant
sensor. Two entities carry a ``role``: EMS uses those for its own calculations (`Reading`). All
other entities are extra device data: shown to the resident, never used in a calculation.

Adding a brand: implement `PlugAdapter`, fill `values` with the keys it can report, and register
it in `ems/web/routes/plugs.py`. The report, the web page and the iPhone app need no new fields.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol


class EntitySpec(NamedTuple):
    nl: str
    en: str
    unit: str = ""
    role: str = ""
    diagnostic: bool = False


# Order is display order. `role` is the default mapping onto what EMS calculates with.
ENTITIES: dict[str, EntitySpec] = {
    "power": EntitySpec("Vermogen", "Power", "W", role="power"),
    "energy": EntitySpec("Totaal verbruikt", "Total used", "kWh", role="energy"),
    "on": EntitySpec("Ingeschakeld", "Switched on"),
    "feed_in": EntitySpec("Levert terug", "Feeding in", "W"),
    "returned": EntitySpec("Totaal teruggeleverd", "Total fed in", "kWh"),
    "voltage": EntitySpec("Spanning", "Voltage", "V"),
    "current": EntitySpec("Stroom", "Current", "A"),
    "temperature": EntitySpec("Temperatuur stekker", "Plug temperature", "°C"),
    "problem": EntitySpec("Storing", "Problem"),
    "frequency": EntitySpec("Netfrequentie", "Grid frequency", "Hz", diagnostic=True),
    "power_factor": EntitySpec("Arbeidsfactor", "Power factor", diagnostic=True),
    "reactive_power": EntitySpec("Blindvermogen", "Reactive power", "var", diagnostic=True),
    "apparent_power": EntitySpec("Schijnbaar vermogen", "Apparent power", "VA", diagnostic=True),
    "signal": EntitySpec("Wifi-signaal", "Wi-Fi signal", "dBm", diagnostic=True),
    "uptime": EntitySpec("Actief sinds herstart", "Running since restart", "h", diagnostic=True),
    "update": EntitySpec("Nieuwe firmware", "New firmware", diagnostic=True),
}


class SettingSpec(NamedTuple):
    nl: str
    en: str
    options: dict[str, tuple[str, str]]


_ON_OFF = {"on": ("Aan", "On"), "off": ("Uit", "Off")}
SETTINGS: dict[str, SettingSpec] = {
    "power_on_state": SettingSpec(
        "Na stroomuitval",
        "After a power cut",
        {"restore": ("Laatste stand", "Last state"), **_ON_OFF},
    ),
    "led": SettingSpec(
        "Lampje",
        "Light",
        {
            "power": ("Toont verbruik", "Shows power use"),
            "switch": ("Toont aan of uit", "Shows on or off"),
            "off": ("Uit", "Off"),
        },
    ),
    "switch_lock": SettingSpec("Vergrendeld op aan", "Locked on", _ON_OFF),
}


class ActionSpec(NamedTuple):
    nl: str
    en: str
    confirm: bool = False
    switches: bool = False  # changes the power to the appliance: needs the owner's permission


ACTIONS: dict[str, ActionSpec] = {
    "turn_on": ActionSpec("Zet aan", "Turn on", switches=True),
    "turn_off": ActionSpec("Zet uit", "Turn off", confirm=True, switches=True),
    "identify": ActionSpec("Laat lampje knipperen", "Blink the light"),
}
SWITCH_ACTIONS = ("turn_on", "turn_off")


@dataclass(frozen=True)
class Entity:
    key: str
    value: float | bool | str
    spec: EntitySpec


@dataclass(frozen=True)
class Device:
    """One outlet as it was at the last reading."""

    model: str = ""
    firmware: str = ""
    entities: tuple[Entity, ...] = ()
    settings: Mapping[str, str | None] = field(default_factory=dict)
    actions: tuple[str, ...] = ()

    def role(self, role: str) -> float | None:
        for entity in self.entities:
            if entity.spec.role == role and not isinstance(entity.value, (bool, str)):
                return entity.value
        return None


@dataclass(frozen=True)
class Reading:
    """What EMS calculates with. `device` carries everything else the plug told us."""

    watts: float | None = None
    kwh: float | None = None
    device: Device | None = field(default=None, compare=False)

    @property
    def usable(self) -> bool:
        return self.watts is not None or self.kwh is not None

    @classmethod
    def of(cls, device: Device) -> Reading:
        return cls(device.role("power"), device.role("energy"), device)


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
    """A short printable string from a device; anything else becomes empty."""
    return "".join(c for c in x if c.isprintable())[:limit].strip() if isinstance(x, str) else ""


def flow(watts) -> dict[str, float | None]:
    """Split signed power. A plug that feeds in (balcony solar) uses 0 W; it isn't unknown."""
    value = number(watts, signed=True)
    if value is None:
        return {}
    return {"power": max(0.0, value), "feed_in": -value if value < 0 else None}


def entities(values: Mapping[str, float | bool | str | None]) -> tuple[Entity, ...]:
    """Known keys with a value, in display order. Missing stays missing, never zero."""
    return tuple(
        Entity(key, value, spec)
        for key, spec in ENTITIES.items()
        if (value := values.get(key)) is not None and value != ""
    )


def describe(device: Device | None, *, fresh: bool, editable: bool, switching: bool) -> dict:
    """The public description of a device. Never contains an address, serial or credential."""
    if device is None:
        return dict(model="", firmware="", entities=[], settings=[], actions=[])
    usable = fresh and editable
    return dict(
        model=device.model,
        firmware=device.firmware,
        entities=[
            dict(
                key=e.key,
                nl=e.spec.nl,
                en=e.spec.en,
                value=round(e.value, 3) if isinstance(e.value, float) else e.value,
                unit=e.spec.unit,
                role=e.spec.role,
                diagnostic=e.spec.diagnostic,
            )
            for e in device.entities
        ]
        if fresh
        else [],
        settings=[
            dict(
                key=key,
                nl=SETTINGS[key].nl,
                en=SETTINGS[key].en,
                value=value,
                options=[dict(id=k, nl=nl, en=en) for k, (nl, en) in SETTINGS[key].options.items()],
            )
            for key, value in device.settings.items()
        ]
        if usable
        else [],
        actions=[
            dict(key=key, nl=ACTIONS[key].nl, en=ACTIONS[key].en, confirm=ACTIONS[key].confirm)
            for key in device.actions
            if switching or not ACTIONS[key].switches
        ]
        if usable
        else [],
    )


class NeedsAccess(Exception):
    """The resident has to do something first: press the button or type the password."""

    def __init__(self, step: str) -> None:
        super().__init__(step)
        self.step = step  # "confirm" | "password"


class AccessDenied(Exception):
    """The plug refused the stored access. Ask the resident to connect again."""


class Refused(Exception):
    """The plug is reachable and said no. `code` is stable for the clients."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Found(NamedTuple):
    label: str
    reading: Reading
    locked: bool = False  # measurements appear once access is granted
    secret: str | None = None


class PlugAdapter(Protocol):
    """One brand or hub. `source` is a stable outlet id; `secret` is opaque and stored encrypted."""

    async def discover(self, known: Mapping[str, str | None]) -> dict[str, Found]: ...

    async def check(
        self, source: str, secret: str | None, password: str
    ) -> tuple[Reading, str | None]: ...

    async def sample(
        self, known: Mapping[str, str | None]
    ) -> dict[str, Reading | AccessDenied]: ...

    async def run(self, source: str, secret: str | None, action: str) -> None: ...

    async def configure(self, source: str, secret: str | None, key: str, value: str) -> None: ...
