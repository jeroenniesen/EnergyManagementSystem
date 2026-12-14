from ems.enough_until import enough_until

T = "2026-12-14T{:02d}:{:02d}:00+01:00"


def _t(i: int) -> str:
    return T.format(20 + i // 4, (i % 4) * 15)


def _slot(i: int, soc: float, action: str = "discharge", battery_w: float | None = 800.0) -> dict:
    if action in ("grid_charge", "solar_charge") and battery_w == 800.0:
        battery_w = -2000.0
    return {"start": _t(i), "soc_pct": soc, "action": action, "battery_w": battery_w}


def test_refill_comes_first():
    slots = [_slot(0, 60), _slot(1, 50), _slot(2, 52, "grid_charge"), _slot(3, 15)]
    assert enough_until(slots, 62, 15, "end") == {"at": _t(2), "kind": "refill"}


def test_a_refill_under_way_is_not_the_promise():
    slots = [_slot(0, 60, "grid_charge"), _slot(1, 70, "grid_charge"), _slot(2, 65),
             _slot(3, 50), _slot(4, 52, "solar_charge")]
    assert enough_until(slots, 58, 15, "end") == {"at": _t(4), "kind": "refill"}
    assert enough_until(slots[:4], 58, 15, "end") == {"at": "end", "kind": "horizon"}


def test_a_trickle_is_no_refill():
    slots = [_slot(0, 40), _slot(1, 39, "solar_charge", -60.0), _slot(2, 15)]
    assert enough_until(slots, 41, 15, "end") == {"at": _t(3), "kind": "reserve"}


def test_reserve_is_reached_at_the_end_of_the_slot():
    slots = [_slot(0, 30), _slot(1, 15.3), _slot(2, 40, "solar_charge")]
    assert enough_until(slots, 32, 15, "end") == {"at": _t(2), "kind": "reserve"}


def test_whole_horizon():
    slots = [_slot(0, 80, "self_consume"), _slot(1, 70)]
    assert enough_until(slots, 82, 15, "end") == {"at": "end", "kind": "horizon"}


def test_nothing_to_promise():
    assert enough_until([], 50, 15, "end") is None
    assert enough_until([_slot(0, 15)], 15.2, 15, "end") is None
    assert enough_until([_slot(0, 50)], None, 15, "end") is None
