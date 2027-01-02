"""Read-only evidence for local commissioning. Only propose changes to a draft."""

import hashlib
import hmac
import json
import secrets
from uuid import uuid4

from fastapi import HTTPException

from ems.house_layout import BALANCE, KEY, Layout, Node, seed
from ems.settings import PEBLAR_CONNECTION

# The review is only valid on the EMS process which inspected the station.
_key = secrets.token_bytes(32)


def house_draft(saved, settings, evidence):
    record = dict(saved.get(KEY, {}))
    raw = record.get("draft") or record.get("active")
    layout = (
        Layout.model_validate(raw)
        if raw
        else seed(settings, evidence["charger"], evidence["power"])
    )
    flag = saved.get(BALANCE, False) is True
    cars = [n for n in layout.nodes if n.kind == "charger"]
    prev = "draft_balancing" if record.get("draft") else "home_balancing"
    if len(cars) == 1 and record.get(prev, flag) != flag:
        cars[0].balancing = flag
        cars[0].scope = "grid" if flag else ""
    return record, layout


def draft_record(record, layout, saved, auto=False):
    """`auto`: the add-device route finishes this draft itself. Work of a resident stays theirs."""
    return {
        **record,
        "revision": record.get("revision", 0) + 1,
        "draft_balancing": saved.get(BALANCE, False) is True,
        "draft_auto": auto and (not record.get("draft") or record.get("draft_auto") is True),
        "draft": Layout.model_validate(layout.model_dump()).model_dump(),
    }


def review(body, saved, settings, evidence, reading, identity):
    record, layout = house_draft(saved, settings, evidence)
    revision = record.get("revision", 0) * 2 + int(saved.get(BALANCE) is True)
    if body.get("house_revision") != revision:
        raise HTTPException(409, "layout_changed")
    cars = [n for n in layout.nodes if n.kind == "charger"]
    car = cars[0] if cars else Node(id="d" + uuid4().hex, kind="charger", parent="grid")
    path = {n.id: n for n in layout.nodes}
    conflict = None
    if (
        len(cars) > 1
        or (not cars and len(path) >= 48)
        or car.source not in ("", "charger", "ev")
        or car.witness not in ("", "charger", "ev")
        or any(
            {"charger", "ev"}.intersection((n.source, n.witness))
            for n in layout.nodes
            if n is not car
        )
    ):
        conflict = "layout"
    ev = "ev" in (car.source, car.witness) or (
        not car.source and bool(settings.get("meters.car_ip"))
    )
    phases = reading.phase_count
    if phases not in (1, 3) or reading.power_w is None or reading.effective_ma is None:
        raise HTTPException(502, "incomplete_reading")
    fuse = settings.get("control.grid_fuse", "unset")
    if (phases == 3 and str(fuse).startswith("1x")) or (phases == 1 and car.phase == "L123"):
        conflict = "phase"
    node = car
    while True:
        if phases == 3 and node.phase in ("L1", "L2", "L3"):
            conflict = "phase"
        if not node.parent:
            break
        node = path[node.parent]
    circuit = settings.get("ev.circuit_a") or None
    if not cars and saved.get(BALANCE) is True:
        car.balancing, car.scope = True, "grid"
    known_balance = car.balancing
    # Bind confirmation to the device and the exact installation reviewed. Live
    # power and effective limit can legitimately change between the two reads.
    context = [body.get(k) for k in ("revision", "ip", "token", "observe")]
    context += [identity, phases, revision, layout.model_dump(), fuse, circuit, ev, known_balance]
    proof = hmac.new(_key, json.dumps(context, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    if body["action"] == "inspect":
        return {
            "proof": proof,
            "phases": phases,
            "limit_ma": reading.effective_ma,
            "power_w": reading.power_w,
            "circuit_a": circuit,
            "fuse": fuse,
            "balance": known_balance,
            "ev": ev,
            "conflict": conflict,
            "scope": car.scope,
            "primary": car.source or ("ev" if ev else "charger"),
        }
    if conflict or body.get("proof") != proof:
        raise HTTPException(409, "review_changed")
    if ev and body.get("same_meter") is not True:
        raise HTTPException(422, "meter_confirmation_required")
    before = layout.model_dump()
    if not cars:
        layout.nodes.append(car)
    if not car.name and not (cars and car.source == "charger"):
        car.name = "Peblar Business"
    if car.phase == "unknown" and phases == 3:
        car.phase = "L123"
    car.source = car.source or ("ev" if ev else "charger")
    car.witness = ("charger" if car.source == "ev" else "ev") if ev else ""
    if not known_balance and body.get("balance") is True:
        car.balancing = True
        car.scope = "grid"
    if before == layout.model_dump() and (record.get("draft") or record.get("active")):
        return None
    auto = body.get("auto") is True and body.get("balance") is not True
    return draft_record(record, layout, saved, auto)


def reserved(settings, ip):
    return any(ip == settings.get("meters." + role + "_ip") for role in ("p1", "solar", "car"))


def linked_addresses(saved, settings):
    """Addresses EMS reads from already. Discovery marks these as added."""
    known = set()
    if settings.get("connection.use_live_devices"):
        known = {settings.get("meters." + role + "_ip") for role in ("p1", "solar", "car")}
        known.add(settings.get("battery.indevolt_ip"))
        known.update(
            ip.strip() for ip in str(settings.get("battery.indevolt_ips_extra") or "").split(",")
        )
    known.update(m["ip"] for m in saved.get(KEY, {}).get("meters", {}).values())
    charger = saved.get(PEBLAR_CONNECTION)
    if isinstance(charger, dict):
        known.add(charger.get("ip"))
    return {ip for ip in known if ip}


def meter_record(body, saved, settings, evidence, reading):
    record, layout = house_draft(saved, settings, evidence)
    source, model, watts = reading
    revision = record.get("revision", 0) * 2 + int(saved.get(BALANCE) is True)
    if body.get("revision") != revision:
        raise HTTPException(409, "layout_changed")
    ip = body["ip"]
    if reserved(settings, ip) or any(source in (n.source, n.witness) for n in layout.nodes):
        raise HTTPException(409, "already_used")
    if body["action"] == "meter_preview":
        return {"source": source, "model": model, "watts": watts}
    if body.get("source") != source:
        raise HTTPException(409, "meter_changed")
    meters = dict(record.get("meters", {}))
    if (len(meters) >= 16 and source not in meters) or any(
        item["ip"] == ip and key != source for key, item in meters.items()
    ):
        raise HTTPException(409, "meter_in_use")
    name = body.get("name") or "HomeWizard " + model
    try:
        layout.nodes.append(
            Node(
                id="m" + uuid4().hex,
                kind="meter",
                name=name,
                source=source,
                parent=body.get("parent", "grid"),
                phase=body.get("phase", "unknown"),
            )
        )
        record = draft_record(record, layout, saved, body.get("auto") is True)
    except ValueError:
        raise HTTPException(422, "invalid_house_layout") from None
    meters[source] = {"ip": ip, "name": layout.nodes[-1].name}
    record["meters"] = meters
    return record
