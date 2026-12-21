"""Fresh commissioning data only. Keep EMS preferences separate from hardware ratings."""

import math


def number(data, key, low, high):
    raw = data.get(str(key))
    if type(raw) not in (str, float, int):
        return None
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and low <= value <= high else None


def indevolt_tower(client, roles):
    try:
        data = client.read_keys([142, 606, 6002, 114, 11009, 11032, 6105, 7120])
    except Exception:
        # Never use cached nameplate values or include raw device errors.
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        "ip": client.ip,
        "role": roles.get(number(data, 606, 1000, 1002)),
        "capacity_kwh": number(data, 142, 0.1, 50),
        "soc_pct": number(data, 6002, 0, 100),
        "charge_w": number(data, 114, 1, 100000),
        "ac_limit_w": number(data, 11009, 100, 10800),
        "output_w": number(data, 11032, 1, 100000),
        "backup_soc": number(data, 6105, 0, 100),
        "meter_connected": {1000: True, 1001: False}.get(number(data, 7120, 1000, 1001)),
    }


def installation(towers):
    # A missing partner, standalone in a cluster or duplicate address makes a sum ambiguous.
    roles = [t["role"] for t in towers]
    complete = roles == ["none"] or (
        len(roles) > 1 and roles[0] == "master" and all(r == "slave" for r in roles[1:])
    )
    complete &= len({t["ip"] for t in towers}) == len(towers)
    complete &= all(t["capacity_kwh"] and t["soc_pct"] is not None for t in towers)
    total = sum(t["capacity_kwh"] for t in towers) if complete else 0
    return {"towers": towers, "total_kwh": round(total, 3) if 1 <= total <= 50 else None}
