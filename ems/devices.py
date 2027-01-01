"""One read-only view of every device EMS reads: meter, panels, battery, charger, car, plugs.

Each device is described the same way: fixed entity keys, a unit, the time of the reading and
whether that reading is current. The functions here only arrange values EMS already holds in
memory. They never contact a device, and no address, serial number or credential is included.
Unknown is always null, never zero. The planner and controller do not use this module."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from ems.freshness import DEFAULT_STALE_AFTER_S, Freshness, classify

Text = dict[str, str]


def words(nl: str, en: str) -> Text:
    return {"nl": nl, "en": en}


# key -> (name, unit, extra). "extra" is shown under "More data" in both apps.
ENTITIES: dict[str, tuple[Text, str, bool]] = {
    "power": (words("Vermogen", "Power"), "W", False),
    "soc": (words("Accustand", "Charge level"), "%", False),
    "state": (words("Status", "Status"), "", False),
    "energy_today": (words("Verbruik vandaag", "Used today"), "kWh", False),
    "session_energy": (words("Deze laadbeurt", "This session"), "kWh", False),
    "mode": (words("Stand", "Mode"), "", True),
    "capacity": (words("Capaciteit", "Capacity"), "kWh", True),
    "import_total": (words("Meterstand afname", "Import reading"), "kWh", True),
    "import_low": (words("Afname laag tarief", "Import, low rate"), "kWh", True),
    "import_normal": (words("Afname normaal tarief", "Import, normal rate"), "kWh", True),
    "export_total": (words("Meterstand teruglevering", "Export reading"), "kWh", True),
    "export_low": (words("Teruglevering laag tarief", "Export, low rate"), "kWh", True),
    "export_normal": (words("Teruglevering normaal tarief", "Export, normal rate"), "kWh", True),
    "production_total": (words("Meterstand opwek", "Production reading"), "kWh", True),
    "energy_total": (words("Meterstand", "Meter reading"), "kWh", True),
    "gas_total": (words("Meterstand gas", "Gas reading"), "m³", True),
    "current_l1": (words("Stroom fase 1", "Current phase 1"), "A", True),
    "current_l2": (words("Stroom fase 2", "Current phase 2"), "A", True),
    "current_l3": (words("Stroom fase 3", "Current phase 3"), "A", True),
    "limit": (words("Ingestelde laadgrens", "Charging limit"), "A", True),
    "phases": (words("Aantal fasen", "Phases"), "", True),
    "firmware": (words("Softwareversie", "Firmware"), "", True),
}

BATTERY_MODES = {
    "self-consumption": words("Zelfconsumptie", "Self-consumption"),
    "standby": words("Stand-by", "Standby"),
    "charging": words("Laadt", "Charging"),
    "discharging": words("Ontlaadt", "Discharging"),
    "outdoor": words("Buitengebruik", "Outdoor"),
    "schedule": words("Schema", "Schedule"),
}
CHARGER_STATES = {
    "unplugged": words("Geen auto aangesloten", "No car connected"),
    "connected": words("Auto aangesloten", "Car connected"),
    "charging": words("Laadt", "Charging"),
    "fault": words("Storing", "Fault"),
}
APPLIANCE_STATES = {
    "idle": words("Staat klaar", "Idle"),
    "running": words("Draait", "Running"),
    "delayed": words("Start later", "Starts later"),
}
PLATFORMS = {
    "homewizard": "HomeWizard",
    "matter": "Matter",
    "ha": "Home Assistant",
    "smartthings": "SmartThings",
}

Observation = tuple[Any, datetime, frozenset[str]]


def entity(
    key: str,
    value: float | None,
    at: datetime | None,
    now: datetime,
    *,
    text: Text | None = None,
    estimated: bool = False,
    stale: bool | None = None,
) -> dict[str, Any]:
    """One reading. Without a value it is missing, whatever its timestamp says."""
    name, unit, extra = ENTITIES[key]
    if value is not None and (isinstance(value, bool) or not math.isfinite(value)):
        value = None
    known = value is not None or text is not None
    if not known or at is None:
        state = Freshness.MISSING
    elif stale is not None:
        state = Freshness.STALE if stale else Freshness.FRESH
    else:
        state = classify(at, now, DEFAULT_STALE_AFTER_S)
    return {
        "key": key,
        "name": name,
        "unit": unit,
        "extra": extra,
        "value": None if value is None or at is None else round(float(value), 3),
        "text": None if at is None else text,
        "estimated": estimated,
        "state": state.value,
        "at": at.astimezone(UTC).isoformat() if at is not None and known else None,
    }


def device(
    uid: str,
    kind: str,
    name: Text,
    brand: str,
    entities: Iterable[dict],
    *,
    room: str = "",
    parts: Iterable[dict] = (),
) -> dict[str, Any]:
    """A device is as current as its main readings. Optional extras never make it look broken."""
    rows = list(entities)
    main = {e["state"] for e in rows if not e["extra"]}
    state = next((s for s in ("fresh", "stale") if s in main), "missing")
    return {
        "id": uid,
        "kind": kind,
        "name": name,
        "brand": brand,
        "room": room,
        "state": state,
        "entities": rows,
        "parts": list(parts),
    }


def _optional(key: str, value: float | None, at: datetime | None, now: datetime) -> list[dict]:
    """Extra data only appears when the device really reports it."""
    return [] if value is None else [entity(key, value, at, now)]


def newest(*observations: Observation | None) -> Observation | None:
    """The dashboard and the recorder each keep their own last reading. Use the latest."""
    known = [o for o in observations if o is not None and o[0] is not None and o[1] is not None]
    return max(known, key=lambda o: o[1]) if known else None


def metered(
    observation: Observation | None,
    roles: set[str],
    towers: tuple[list | None, datetime | None],
    now: datetime,
    *,
    live: bool,
) -> list[dict]:
    """Grid meter, solar meter, car meter and battery from one shared reading."""
    sample, at, fresh = observation or (None, None, frozenset())

    def signal(key: str, attribute: str, name: str) -> dict:
        # The sample repeats an old value, or 0, for a device that did not answer.
        value = getattr(sample, attribute, None) if key in fresh else None
        return entity(name, value, at, now)

    counters = {c.meter: c for c in getattr(sample, "meter_counters", ())}

    def registers(meter: str, **fields: str) -> list[dict]:
        counter = counters.get(meter)
        return [
            row
            for key, field in fields.items()
            for row in _optional(key, getattr(counter, field, None), at, now)
        ]

    meter_brand = "HomeWizard" if live else ""
    result = []
    if "grid" in roles:
        currents = getattr(sample, "phase_current_a", ()) if "grid" in fresh else ()
        name = words("Netmeter (P1)", "Grid meter (P1)")
        result.append(device("grid", "grid", name, meter_brand, [
            signal("grid", "grid_power_w", "power"),
            *registers("p1", import_total="import_kwh", import_low="import_t1_kwh",
                       import_normal="import_t2_kwh", export_total="export_kwh",
                       export_low="export_t1_kwh", export_normal="export_t2_kwh"),
            *_optional("gas_total", getattr(sample, "total_gas_m3", None), at, now),
            *(entity(f"current_l{i}", a, at, now) for i, a in enumerate(currents[:3], 1)),
        ]))
    if "solar" in roles:
        result.append(device("solar", "solar", words("Zonnepanelen", "Solar panels"), meter_brand, [
            signal("solar", "solar_power_w", "power"),
            # This meter counts production as export (see ems.sources.live.solar_w).
            *registers("solar", production_total="export_kwh"),
        ]))
    if "battery" in roles:
        result.append(device(
            "battery", "battery", words("Thuisaccu", "Home battery"), "Indevolt" if live else "",
            [signal("battery", "battery_power_w", "power"), signal("soc", "soc_pct", "soc")],
            parts=_towers(towers, now),
        ))
    if "car" in roles:
        name = words("Meter van de laadpaal", "Charger meter")
        result.append(device("car-meter", "car-meter", name, meter_brand, [
            signal("ev", "ev_power_w", "power"),
            *registers("car", energy_total="import_kwh"),
        ]))
    return result


def _towers(towers: tuple[list | None, datetime | None], now: datetime) -> list[dict]:
    readings, at = towers
    parts = []
    for index, tower in enumerate(readings or (), 1):
        # An offline tower reports 0 W. That is not a measurement.
        online = bool(tower.online)
        rows = [
            entity("soc", tower.soc_pct if online else None, at, now),
            entity("power", tower.power_w if online else None, at, now),
            *_optional("capacity", tower.capacity_kwh, at, now),
        ]
        if online and tower.mode:
            rows.append(entity("mode", None, at, now,
                               text=BATTERY_MODES.get(tower.mode, words(tower.mode, tower.mode))))
        name = (words("Hoofdtoren", "Main tower") if tower.role == "master"
                else words(f"Toren {index}", f"Tower {index}"))
        parts.append(device(f"tower-{index}", "tower", name, "", rows))
    return parts


def charger(snapshot: Mapping[str, Any], reading: Any, now: datetime) -> dict:
    """The charger through its own connection, next to the separate car meter."""
    label = str(snapshot.get("label") or "")
    at = parse(snapshot.get("observed_at"))
    state = str(snapshot.get("state") or "")
    # A fault can arrive without a good reading before it. It is still what the charger says.
    text = CHARGER_STATES.get(state)
    rows = [
        entity("state", None, at or (now if text else None), now, text=text),
        entity("power", snapshot.get("power_w"), at, now),
    ]
    if state in ("connected", "charging", "unplugged"):
        session, limit = snapshot.get("session_wh"), snapshot.get("limit_ma")
        total = getattr(reading, "total_wh", None)
        if session is not None:
            rows.append(entity("session_energy", session / 1000, at, now))
        for index, current in enumerate(snapshot.get("currents_ma") or (), 1):
            rows.append(entity(f"current_l{index}", current / 1000, at, now))
        rows += _optional("limit", None if limit is None else limit / 1000, at, now)
        rows += _optional("phases", snapshot.get("phase_count"), at, now)
        rows += _optional("energy_total", None if total is None else total / 1000, at, now)
        if firmware := getattr(reading, "firmware", None):
            rows.append(entity("firmware", None, at, now, text=words(firmware, firmware)))
    return device("charger", "charger", words("Laadpaal", "Charger"), label, rows)


def car(name: str, soc: Mapping[str, Any] | None, now: datetime) -> dict:
    """The same charge level the Car screen shows, including a level the resident typed in."""
    soc = soc or {}
    return device("car", "car", words(name or "Auto", name or "Car"),
                  str(soc.get("source_label") or ""), [
        entity("soc", soc.get("soc_pct"), parse(soc.get("anchor_ts")), now,
               estimated=bool(soc.get("estimated")), stale=bool(soc.get("stale"))),
    ])


def appliances(seen: tuple[Mapping[str, Any], datetime] | None, chosen: set[tuple[str, str]],
               now: datetime) -> list[dict]:
    """Appliances as EMS last read them for another screen. Never asks the vendor again."""
    if seen is None:
        return []
    payload, at = seen
    result = []
    for index, row in enumerate(payload.get("devices", ()), 1):
        if (row["integration"], row["id"]) not in chosen:
            continue
        status = row.get("status") or {}
        text = APPLIANCE_STATES.get(str(status.get("state")))
        online = text is not None
        caps = row.get("capabilities") or {}
        rows = [entity("state", None, at, now, text=text)]
        if caps.get("reports_power"):
            rows.append(entity("power", status.get("power_w") if online else None, at, now))
        if caps.get("reports_energy") and online:
            rows += _optional("energy_total", status.get("energy_kwh"), at, now)
        name = str(row["name"])
        result.append(device(f"appliance-{index}", "appliance", words(name, name),
                             PLATFORMS.get(row["integration"], ""), rows))
    return result


def plugs(rows: Iterable[Mapping[str, Any]], now: datetime) -> list[dict]:
    """Smart plugs from the recorded report for today. An offline plug has no current power."""
    result = []
    for row in rows:
        at, offline = parse(row["read_at"]), bool(row["offline"])
        result.append(device(
            "plug-" + str(row["id"]), "plug", words(row["name"], row["name"]),
            PLATFORMS.get(row["platform"], ""), [
                entity("power", row.get("watts"), at, now, stale=offline),
                entity("energy_today", row.get("value"), at, now, stale=offline,
                       estimated=bool(row.get("estimated") or row.get("partial"))),
            ], room=str(row.get("room") or "")))
    return result


def parse(stamp: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return at if at.tzinfo else None
