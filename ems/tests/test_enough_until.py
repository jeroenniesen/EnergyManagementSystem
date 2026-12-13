from ems.enough_until import enough_until


def _slot(start: str, soc: float, action: str = "discharge") -> dict:
    return {"start": start, "soc_pct": soc, "action": action}


def test_refill_comes_first():
    slots = [_slot("t0", 60), _slot("t1", 50), _slot("t2", 52, "grid_charge"), _slot("t3", 15)]
    assert enough_until(slots, 62, 15, "end") == {"at": "t2", "kind": "refill"}


def test_a_refill_under_way_is_not_the_promise():
    slots = [_slot("t0", 60, "grid_charge"), _slot("t1", 70, "grid_charge"), _slot("t2", 65),
             _slot("t3", 50), _slot("t4", 52, "solar_charge")]
    assert enough_until(slots, 58, 15, "end") == {"at": "t4", "kind": "refill"}
    assert enough_until(slots[:4], 58, 15, "end") == {"at": "end", "kind": "horizon"}


def test_reserve_reached_before_refill():
    slots = [_slot("t0", 30), _slot("t1", 15.3), _slot("t2", 40, "solar_charge")]
    assert enough_until(slots, 32, 15, "end") == {"at": "t1", "kind": "reserve"}


def test_whole_horizon():
    slots = [_slot("t0", 80, "self_consume"), _slot("t1", 70)]
    assert enough_until(slots, 82, 15, "end") == {"at": "end", "kind": "horizon"}


def test_nothing_to_promise():
    assert enough_until([], 50, 15, "end") is None
    assert enough_until([_slot("t0", 15)], 15.2, 15, "end") is None
    assert enough_until([_slot("t0", 50)], None, 15, "end") is None
