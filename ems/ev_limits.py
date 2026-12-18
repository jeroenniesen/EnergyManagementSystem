"""Static AC bounds for advice only. Measured load balancing stays with the charger."""

from dataclasses import dataclass

from ems.cars import MIN_PHASE_W, CarModel
from ems.house_layout import Layout
from ems.settings import GRID_FUSE_PRESET_W


@dataclass(frozen=True)
class ChargingLimits:
    kw: float
    phases: int | None
    minimum_kw: float | None


def charging_limits(settings: dict, car: CarModel | None, layout: Layout | None) -> ChargingLimits:
    """Apply confirmed installation ceilings, never infer free headroom from a fuse."""
    charger_kw = float(settings["ev.charger_kw"])
    bound = min(charger_kw, car.max_ac_kw) if car else charger_kw
    fuse = settings.get("control.grid_fuse", "unset")
    per_phase = []
    if fuse in GRID_FUSE_PRESET_W:
        bound = min(bound, GRID_FUSE_PRESET_W[fuse] / 1000)
        per_phase.append(int(fuse.split("x")[1]) * 230)
    elif fuse == "custom" and (custom := settings.get("control.grid_limit_w", 0)) > 0:
        bound = min(bound, custom / 1000)
    amps = settings.get("ev.circuit_a", 0)
    if amps > 0:
        per_phase.append(amps * 230)

    nodes = {n.id: n for n in layout.nodes} if layout else {}
    chargers = [n for n in nodes.values() if n.kind == "charger"]
    charger = chargers[0] if len(chargers) == 1 else None
    path = []
    node = charger or nodes.get("grid")
    while node:
        path.append(node)
        node = nodes.get(node.parent)

    # A branch may constrain the connection to a single named phase.
    lines = {n.phase for n in path if n.phase in {"L1", "L2", "L3"}}
    single = fuse.startswith("1x") or bool(lines) or bool(car and car.ac_phases == (1,))
    wired_three = charger is not None and charger.phase == "L123"
    phases = 1 if single else 3 if wired_three else None
    if len(lines) > 1 or (wired_three and (lines or fuse.startswith("1x"))):
        return ChargingLimits(0, None, None)
    if wired_three and single:
        # The configured charger rating is the total across all three outputs.
        bound = min(bound, charger_kw / 3)
    if phases == 1 and car and car.ac_profiles:
        bound = min(bound, car.ac_profiles[0]["max_kw"])
    for item in path:
        for line, watts in item.limits.items():
            if not lines or line in lines:
                per_phase.append(watts)

    # With no phase assignment, apply a known circuit limit conservatively.
    if per_phase and (phases or lines or any(n.limits for n in path) or amps):
        bound = min(bound, min(per_phase) * (phases or 1) / 1000)
    minimum = MIN_PHASE_W * phases / 1000 if phases else None
    if (minimum and bound < minimum) or (per_phase and min(per_phase) < MIN_PHASE_W):
        bound = 0
    return ChargingLimits(bound, phases, minimum)
