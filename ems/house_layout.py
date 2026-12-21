"""Household topology. Confirmed limits can constrain EV advice. Never generates commands."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

BALANCE = "house.charger_load_balancing"
KEY = "installation.house.v1"
HEAT = Literal["unknown", "pump", "hybrid", "gas", "district", "electric", "boiler", "none"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Node(Record):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    kind: Literal["grid", "meter", "charger", "heat", "battery", "solar", "load"]
    name: str = Field(max_length=60, pattern=r"^[^\x00-\x1f]*$", default="")
    location: str = Field(max_length=60, pattern=r"^[^\x00-\x1f]*$", default="")
    parent: str = Field(default="", max_length=48)
    phase: Literal["unknown", "L1", "L2", "L3", "L123"] = "unknown"
    # Optional limits in W for advisory calculations. Never used as controller settings.
    limits: dict[Literal["L1", "L2", "L3"], int] = Field(default_factory=dict)
    source: str = Field(default="", max_length=180)
    witness: str = Field(default="", max_length=180)
    balancing: bool = False
    scope: str = Field(default="", max_length=48)
    group: bool = False
    external: bool = False


class Layout(Record):
    nodes: list[Node] = Field(min_length=1, max_length=48)
    heating: HEAT = "unknown"
    water: HEAT = "unknown"
    comfort: str = Field(default="", max_length=60, pattern=r"^[^\x00-\x1f]*$")

    @model_validator(mode="after")
    def tree(self):
        index = {n.id: n for n in self.nodes}
        if len(index) != len(self.nodes):
            raise ValueError("duplicate")
        for n in self.nodes:
            if (n.kind == "grid") != (n.id == "grid") or (n.id == "grid") != (not n.parent):
                raise ValueError("root")
            seen = set()
            p = n
            while p.parent:
                if p.parent in seen or p.parent not in index:
                    raise ValueError("cycle")
                seen.add(p.parent)
                p = index[p.parent]
                if p.kind not in ("meter", "grid"):
                    raise ValueError("parent")
            if n.scope and n.scope not in seen:
                raise ValueError("scope")
            if n.limits and (
                n.kind not in ("grid", "meter")
                or any(not 0 < w <= 1000000 for w in n.limits.values())
            ):
                raise ValueError("limits")
            if n.kind != "charger" and (
                n.witness or n.balancing or n.scope or n.group or n.external
            ):
                raise ValueError("owner")
        return self


class Change(Record):
    revision: int = Field(ge=0)
    action: Literal["preview", "draft", "activate", "discard"]
    layout: Layout


def seed(settings: dict, label: str | None, power: dict) -> Layout:
    nodes = [Node(id="grid", kind="grid", source="grid")]
    for kind, key in (("solar", "meters.solar_ip"), ("battery", "battery.indevolt_ip")):
        if settings.get(key) or kind in power:
            nodes.append(Node(id=kind, kind=kind, parent="grid", source=kind))
    if label or settings.get("meters.car_ip"):
        meter = bool(settings.get("meters.car_ip"))
        nodes.append(
            Node(
                id="car",
                kind="charger",
                parent="grid",
                name=(label or "")[:60],
                source="ev" if meter else "charger",
                witness="charger" if meter and label else "",
                balancing=settings.get(BALANCE) is True,
                scope="grid" if settings.get(BALANCE) is True else "",
            )
        )
    return Layout(nodes=nodes)


def readings(cache: dict, charger: dict, appliances: list, now: datetime):
    """Only align explicit fresh power, never stale fallback values or cumulative meters."""
    power = {}
    labels = {}
    sample, at, fresh = cache.get("house_observation", (None, None, ()))
    if sample and at and 0 <= (now - at).total_seconds() < 90:
        for key in ("grid", "solar", "battery", "ev"):
            watts = getattr(sample, key + "_power_w", None)
            if key in fresh and watts is not None and math.isfinite(watts):
                power[key] = round(watts)

        def aligned(stamp):
            try:
                dt = datetime.fromisoformat(stamp)
                return 0 <= (now - dt).total_seconds() < 90 and abs((dt - at).total_seconds()) <= 30
            except (TypeError, ValueError):
                return False

        if (
            charger.get("state") in ("connected", "charging", "unplugged")
            and not charger.get("warning")
            and aligned(charger.get("observed_at"))
            and type(charger.get("power_w")) is int
        ):
            power["charger"] = charger["power_w"]
    else:
        at = None
    for d in appliances:
        if not d["capabilities"]["reports_power"] or d["integration"] == "mock":
            continue
        key = "device:" + d["integration"] + ":" + d["id"]
        labels[key] = d["name"]
        s = d.get("status") or {}
        w = s.get("power_w")
        if (
            at
            and s.get("state") not in ("offline", "unknown")
            and aligned(s.get("observed_at"))
            and type(w) in (float, int)
            and math.isfinite(w)
        ):
            power[key] = round(w)
    return power, labels, at


def assess(layout: Layout, power: dict, settings: dict):
    """Signed net flow across each cut. Only direct children are subtracted."""
    issues = []

    def issue(code, n):
        issues.append({"code": code, "node": n.id})

    used = set()
    missing = set()
    net = {}
    for n in layout.nodes:
        for key in (n.source, n.witness):
            if not key:
                continue
            if key in used:
                issue("duplicate", n)
            used.add(key)
            valid = (
                key == n.kind
                if n.kind in ("grid", "solar", "battery")
                else (n.kind == "charger" and key in ("ev", "charger")) or key.startswith("device:")
            )
            if not valid:
                issue("source", n)
        if n.kind == "charger" and n.balancing and not n.scope:
            issue("scope", n)
        if n.kind in ("heat", "load") and not n.source:
            continue  # included in ordinary demand
        if not n.source or n.source not in power:
            missing.add(n.id)
            issue("missing", n)
        else:
            if power[n.source] < 0 and n.kind not in ("meter", "grid", "battery"):
                issue("source", n)
            net[n.id] = power[n.source] * (-1 if n.kind in ("solar", "battery") else 1)
    for n in layout.nodes:
        if n.kind == "grid" and (
            ("solar" not in used and ("solar" in power or settings.get("meters.solar_ip")))
            or (
                "battery" not in used
                and ("battery" in power or settings.get("battery.indevolt_ip"))
            )
        ):
            issue("generation", n)
    residual = {}
    for n in layout.nodes:
        if n.kind not in ("grid", "meter") or n.id not in net:
            continue
        children = [c.id for c in layout.nodes if c.parent == n.id]
        if missing.intersection(children):
            continue
        diff = net[n.id] - sum(net.get(k, 0) for k in children)
        residual[n.id] = diff
        if diff < -50:
            issue("overlap", n)
    total = None
    if "grid" in net and not issues:
        total = net["grid"] - sum(net[n.id] for n in layout.nodes if n.kind in ("solar", "battery"))
        if total < 0:
            total = None
            issue("overlap", next(n for n in layout.nodes if n.kind == "grid"))
    report = {"issues": issues, "residual": residual, "total": total}
    if len(issues) == 1 and issues[0]["code"] == "overlap":
        parent = issues[0]["node"]
        # A proposed move must explain the difference at BOTH meters. Never auto-move.
        siblings = [n for n in layout.nodes if n.parent == parent]
        moves = [
            {"node": car.id, "parent": meter.id}
            for car in siblings
            if car.kind == "charger" and net[car.id] + residual[parent] >= 0
            for meter in siblings
            if meter.kind == "meter" and residual[meter.id] >= net[car.id]
        ]
        if len(moves) == 1:
            report["suggestion"] = moves[0]
    return report
