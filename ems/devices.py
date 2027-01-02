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

from ems.consumers.plug_model import (
    ACTIONS,
    POWER_SETTINGS,
    SETTINGS,
    SWITCH_ACTIONS,
    asks_first,
    production,
    usual_guard,
)
from ems.freshness import DEFAULT_STALE_AFTER_S, Freshness, classify
from ems.meter_counters import counters_from_payload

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
    "power_l1": (words("Vermogen fase 1", "Power phase 1"), "W", True),
    "power_l2": (words("Vermogen fase 2", "Power phase 2"), "W", True),
    "power_l3": (words("Vermogen fase 3", "Power phase 3"), "W", True),
    "voltage": (words("Spanning", "Voltage"), "V", True),
    "voltage_l1": (words("Spanning fase 1", "Voltage phase 1"), "V", True),
    "voltage_l2": (words("Spanning fase 2", "Voltage phase 2"), "V", True),
    "voltage_l3": (words("Spanning fase 3", "Voltage phase 3"), "V", True),
    "current": (words("Stroom", "Current"), "A", True),
    "frequency": (words("Netfrequentie", "Grid frequency"), "Hz", True),
    "power_factor": (words("Arbeidsfactor", "Power factor"), "", True),
    "reactive_power": (words("Blindvermogen", "Reactive power"), "var", True),
    "apparent_power": (words("Schijnbaar vermogen", "Apparent power"), "VA", True),
    "power_failures": (words("Stroomstoringen", "Power failures"), "", True),
    "long_power_failures": (words("Lange stroomstoringen", "Long power failures"), "", True),
    "voltage_sags": (words("Spanningsdips", "Voltage sags"), "", True),
    "month_peak": (words("Hoogste vermogen deze maand", "Highest power this month"), "W", True),
    "feed_in": (words("Levert nu terug", "Feeding in now"), "W", True),
    "returned_total": (words("Meterstand teruglevering", "Export reading"), "kWh", True),
    "switch": (words("Schakelaar", "Switch"), "", True),
    "temperature": (words("Temperatuur", "Temperature"), "°C", True),
    "signal": (words("Wifi-signaal", "Wi-Fi signal"), "dBm", True),
    "signal_strength": (words("Wifi-sterkte", "Wi-Fi strength"), "%", True),
    "uptime": (words("Aan sinds herstart", "Time since restart"), "h", True),
    "update": (words("Nieuwe software", "New firmware"), "", True),
    "problem": (words("Storing", "Fault"), "", True),
    "max_charge": (words("Laadvermogen in EMS", "Charging power in EMS"), "W", True),
    "max_discharge": (words("Ontlaadvermogen in EMS", "Discharging power in EMS"), "W", True),
    "meter_link": (words("Koppeling met de netmeter", "Link to the grid meter"), "", True),
    "limit_reason": (words("Laadgrens bepaald door", "Charging limit set by"), "", True),
    "range": (words("Actieradius", "Range"), "km", True),
    "charge_limit": (words("Laadgrens van de auto", "Charge limit of the car"), "%", True),
    "firmware": (words("Softwareversie", "Firmware"), "", True),
}

# HomeWizard field -> entity key. Everything not listed stays out, such as the Wi-Fi name.
_METER_EXTRAS = {
    **{f"active_power_l{i}_w": f"power_l{i}" for i in (1, 2, 3)},
    "active_voltage_v": "voltage",
    **{f"active_voltage_l{i}_v": f"voltage_l{i}" for i in (1, 2, 3)},
    "active_current_a": "current",
    "active_frequency_hz": "frequency",
    "active_power_factor": "power_factor",
    "active_reactive_power_var": "reactive_power",
    "active_apparent_power_va": "apparent_power",
    "any_power_fail_count": "power_failures",
    "long_power_fail_count": "long_power_failures",
    "montly_power_peak_w": "month_peak",  # the vendor's own spelling
    "wifi_strength": "signal_strength",
}
_ON = {True: words("Aan", "On"), False: words("Uit", "Off")}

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
    "shelly": "Shelly",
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
    **details: Any,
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
        # What only some devices have: model, purpose, settings and actions (see `plugs`).
        "model": "",
        "settings": [],
        "actions": [],
    } | details


def _optional(key: str, value: float | None, at: datetime | None, now: datetime) -> list[dict]:
    """Extra data only appears when the device really reports it."""
    return [] if value is None else [entity(key, value, at, now)]


def _meter_extras(payload: Mapping[str, Any] | None, at: datetime | None,
                  now: datetime) -> list[dict]:
    """Everything else a HomeWizard meter said in the same answer."""
    if not payload:
        return []

    def number(field: str) -> float | None:
        value = payload.get(field)
        return value if type(value) in (int, float) else None

    rows = [row for field, key in _METER_EXTRAS.items()
            for row in _optional(key, number(field), at, now)]
    sags = [v for i in (1, 2, 3) if (v := number(f"voltage_sag_l{i}_count")) is not None]
    return rows + (_optional("voltage_sags", sum(sags), at, now) if sags else [])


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
    payloads: Mapping[str, Mapping[str, Any]] | None = None,
    probed: tuple[Any, datetime] | None = None,
    own: bool = False,
) -> list[dict]:
    """Grid meter, solar meter, car meter and battery from one shared reading."""
    sample, at, fresh = observation or (None, None, frozenset())

    def signal(key: str, attribute: str, name: str) -> dict:
        if key in meters:
            return entity(name, meters[key], at, now)
        # The sample repeats an old value, or 0, for a device that did not answer.
        value = getattr(sample, attribute, None) if key in fresh else None
        return entity(name, value, at, now)

    # With device roles leading, the sample holds the total of a role. This list shows the meter.
    meters: dict[str, float | None] = {}
    registers_ = list(getattr(sample, "meter_counters", ()))
    if own:
        fresh = set(fresh) - {"solar", "ev"}
        registers_ = [c for c in registers_ if c.meter == "p1"]
        for key, meter, direction in (("solar", "solar", -1), ("ev", "car", 1)):
            payload = (payloads or {}).get(meter)
            watts = payload.get("active_power_w") if payload else None
            known = type(watts) in (int, float)
            meters[key] = max(0.0, direction * watts) if known else None
            if payload and known:
                fresh.add(key)
                counted = counters_from_payload(meter, payload)
                registers_ += [counted] if counted else []

    def extras(meter: str, key: str) -> list[dict]:
        return _meter_extras((payloads or {}).get(meter) if key in fresh else None, at, now)

    counters = {c.meter: c for c in registers_}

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
        name = words("Slimme meter", "Smart meter")
        result.append(device("grid", "grid", name, meter_brand, [
            signal("grid", "grid_power_w", "power"),
            *registers("p1", import_total="import_kwh", import_low="import_t1_kwh",
                       import_normal="import_t2_kwh", export_total="export_kwh",
                       export_low="export_t1_kwh", export_normal="export_t2_kwh"),
            *_optional("gas_total", getattr(sample, "total_gas_m3", None), at, now),
            *(entity(f"current_l{i}", a, at, now) for i, a in enumerate(currents[:3], 1)),
            *extras("p1", "grid"),
        ]))
    if "solar" in roles:
        result.append(device("solar", "solar", words("Zonnepanelen", "Solar panels"), meter_brand, [
            signal("solar", "solar_power_w", "power"),
            # This meter counts production as export (see ems.sources.live.solar_w).
            *registers("solar", production_total="export_kwh"),
            *extras("solar", "solar"),
        ]))
    if "battery" in roles:
        result.append(device(
            "battery", "battery", words("Thuisaccu", "Home battery"), "Indevolt" if live else "",
            [signal("battery", "battery_power_w", "power"), signal("soc", "soc_pct", "soc"),
             *_battery_limits(probed, now)],
            parts=_towers(towers, now),
        ))
    if "car" in roles:
        name = words("Meter van de laadpaal", "Charger meter")
        result.append(device("car-meter", "car-meter", name, meter_brand, [
            signal("ev", "ev_power_w", "power"),
            *registers("car", energy_total="import_kwh"),
            *extras("car", "ev"),
        ]))
    return result


def _battery_limits(probed: tuple[Any, datetime] | None, now: datetime) -> list[dict]:
    """From the last time EMS checked what the battery can do. May be a while ago."""
    if probed is None:
        return []
    report, at = probed
    linked = words("In orde", "Working") if report.p1_paired else words("Ontbreekt", "Missing")
    return [
        entity("meter_link", None, at, now, text=linked, stale=False),
        entity("max_charge", report.max_charge_w, at, now, stale=False),
        entity("max_discharge", report.max_discharge_w, at, now, stale=False),
    ]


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


def extra_meters(meters: Iterable[Mapping[str, Any]],
                 latest: Mapping[str, tuple[Mapping[str, Any], datetime]],
                 models: Mapping[str, str], now: datetime) -> list[dict]:
    """Energy meters the resident added, such as the one of a heat pump."""
    result = []
    for meter in meters:
        payload, at = latest.get(meter["source"], ({}, None))
        counter = counters_from_payload("car", payload)
        result.append(device(meter["uid"], "meter", words(meter["name"], meter["name"]),
                             "HomeWizard", [
            entity("power", payload.get("active_power_w"), at, now),
            *_optional("energy_total", getattr(counter, "import_kwh", None), at, now),
            *_optional("returned_total", getattr(counter, "export_kwh", None) or None, at, now),
            *_meter_extras(payload, at, now),
        ], room=meter["room"], model=models.get(meter["source"], ""), measures=meter["measures"]))
    return result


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
        for key, attribute in (("limit_reason", "limit_source"), ("firmware", "firmware")):
            if value := getattr(reading, attribute, None):
                rows.append(entity(key, None, at, now, text=words(value, value)))
    codes = [*getattr(reading, "errors", ()), *getattr(reading, "warnings", ())]
    if codes and text:
        listed = ", ".join(str(c) for c in codes)
        rows.append(entity("problem", None, at or now, now,
                           text=words(f"Code {listed}", f"Code {listed}")))
    return device("charger", "charger", words("Laadpaal", "Charger"), label, rows)


def car(name: str, soc: Mapping[str, Any] | None, now: datetime, level: Any = None) -> dict:
    """The same charge level the Car screen shows, including a level the resident typed in."""
    soc = soc or {}
    return device("car", "car", words(name or "Auto", name or "Car"),
                  str(soc.get("source_label") or ""), [
        entity("soc", soc.get("soc_pct"), parse(soc.get("anchor_ts")), now,
               estimated=bool(soc.get("estimated")), stale=bool(soc.get("stale"))),
        # Only next to the level from the same message of the car.
        *(row for key, value in (getattr(level, "extras", ()) if soc.get("soc_pct") is not None
                                 and not soc.get("estimated") else ())
          for row in _optional(key, value, level.reported_at, now)),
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


def plugs(rows: Iterable[Mapping[str, Any]], now: datetime,
          latest: Mapping[str, tuple[Any, datetime]] | None = None) -> list[dict]:
    """Smart plugs from the recorded report for today. An offline plug has no current power."""
    result = []
    for row in rows:
        if row.get("archived"):
            continue
        at, offline = parse(row["read_at"]), bool(row["offline"])
        reading, seen = (latest or {}).get(str(row["id"]), (None, None))
        details = getattr(reading, "details", None)
        purpose = str(row.get("purpose") or "appliance")
        power = row.get("watts")
        if purpose == "solar" and reading is not None and not offline:
            power = production(reading)
        entities = [entity("power", power, at, now, stale=offline)]
        if purpose == "appliance":
            entities.append(entity(
                "energy_today", row.get("value"), at, now, stale=offline,
                estimated=bool(row.get("estimated") or row.get("partial"))))
        model, settings, actions = "", [], []
        if details:
            model = details.model
            for key, value in details.values.items():
                if key not in ENTITIES:
                    continue
                if isinstance(value, bool):
                    entities.append(entity(key, None, seen, now, stale=offline, text=_ON[value]))
                elif isinstance(value, str):
                    entities.append(
                        entity(key, None, seen, now, stale=offline, text=words(value, value)))
                else:
                    entities.append(entity(key, value, seen, now, stale=offline))
            if details.firmware:
                entities.append(entity("firmware", None, seen, now, stale=offline,
                                       text=words(details.firmware, details.firmware)))
            switching = bool(row.get("switching"))
            settings = [_setting(k, v) | {"allowed": switching or k not in POWER_SETTINGS}
                        for k, v in details.settings.items() if k in SETTINGS]
            actions = [{"key": k, "name": words(*ACTIONS[k]), "confirm": k == "turn_off",
                        "allowed": switching or k not in SWITCH_ACTIONS}
                       for k in details.actions if k in ACTIONS]
        result.append(device(
            "plug-" + str(row["id"]), "plug", words(row["name"], row["name"]),
            PLATFORMS.get(row["platform"], ""), entities, room=str(row.get("room") or ""),
            model=model, settings=settings, actions=[] if offline else actions,
            plug=str(row["id"]), purpose=purpose, switching=bool(row.get("switching")),
            access_lost=bool(row.get("credential_error")),
            appliance=str(row.get("kind") or "other"), parent=str(row.get("parent") or ""),
            platform=str(row["platform"])))
        guarded(result[-1])
    return result


def guarded(plug: dict, chosen: str = "") -> None:
    """How careful its switch is: what the resident chose, else what fits the appliance."""
    # A plug on solar panels or a car is no appliance: never switch that by accident.
    kind = plug["appliance"] if plug["purpose"] == "appliance" else "other"
    plug["guard"] = chosen or usual_guard(kind)
    for action in plug["actions"]:
        action["ask"] = action["key"] in SWITCH_ACTIONS and asks_first(
            kind, plug["guard"], action["key"])


def _setting(key: str, value: str) -> dict:
    name, options = SETTINGS[key]
    return {"key": key, "name": words(*name), "value": value,
            "confirm": POWER_SETTINGS.get(key, ""),  # this choice needs a second tap
            "options": [{"key": k, "name": words(*label)} for k, label in options.items()]}


def parse(stamp: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return at if at.tzinfo else None
