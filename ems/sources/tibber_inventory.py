"""Bounded metadata for the local administrator. Never a source of planning inputs."""

from datetime import UTC, datetime, timedelta

# Some are probes for possible fields, not promises about any car or Tibber's semantics.
_FIELDS = (
    "storage.stateOfCharge",
    "storage.targetStateOfCharge",
    "storage.minimumStateOfCharge",
    "storage.capacity",
    "range.remaining",
    "connector.status",
    "charging.status",
    "charging.power",
    "charging.current",
    "charging.limit",
    "charging.startTime",
    "charging.endTime",
    "charging.departureTime",
    "charging.schedule",
    "departureTime",
    "nextDeparture",
    "weeklySchedule",
    "scheduleException",
    "isOnline",
)
_UNITS = ("%", "percent", "m", "km", "mi", "Wh", "kWh", "W", "kW", "A", "V", "s", "min", "h")
_RESOLUTIONS = ("quarterHour", "hour", "day", "month")


def _shape(item):
    if "value" not in item:
        return "missing"
    value = item["value"]
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string" if value.strip() else "empty"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "structured" if value else "empty"


def inventory(data):
    try:
        return _parse(data)
    except Exception:
        # Metadata must never interrupt the normal battery reading or pairing.
        return None


def _parse(data):
    """Only allowlisted literals, counts and a private timestamp survive parsing."""
    status = data.get("status")
    status = status if isinstance(status, dict) else {}
    try:
        seen = datetime.fromisoformat(status.get("lastSeen"))
        seen = seen.astimezone(UTC) if seen.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        seen = None
    fields = []
    other = dates = 0
    missing = []
    for group in ("capabilities", "attributes", "status"):
        items = data.get(group)
        if group == "status":
            items = (
                [{"id": "isOnline", "value": status["isOnline"]}] if "isOnline" in status else []
            )
        if not isinstance(items, list):
            missing.append(group)
            continue
        found = {}
        for item in items:
            key = item.get("id") if isinstance(item, dict) else None
            if key not in _FIELDS:
                other += 1
                if isinstance(item, dict) and item.get("$type", item.get("type")) in (
                    "dateTime",
                    "datetime",
                    "date",
                    "dateTimeAttribute",
                    "DateTimeAttribute",
                ):
                    dates += 1
                continue
            unit = item.get("unit")
            found[key] = dict(
                group=group,
                field=key,
                shape="duplicate" if key in found else _shape(item),
                unit=unit if unit in _UNITS else None,
            )
        fields.extend(found[k] for k in _FIELDS if k in found)
    history = data.get("supportedHistory")
    history = history if isinstance(history, dict) else {}
    resolutions = history.get("resolutions")
    days = history.get("maxRetentionDays")
    if isinstance(days, str) and len(days) <= 5 and days.isdecimal():
        days = int(days)
    return seen, dict(
        fields=fields,
        other=other,
        other_dates=dates,
        missing=missing,
        resolutions=(
            [r for r in _RESOLUTIONS if r in resolutions] if isinstance(resolutions, list) else None
        ),
        retention_days=days if type(days) is int and 0 <= days <= 99999 else None,
    )


def describe(snapshot, now):
    seen, report = snapshot
    age = now - seen if seen else None
    contact = "unknown"
    if age is not None and age >= timedelta(0):
        contact = (
            "recent"
            if age < timedelta(minutes=5)
            else ("older" if age > timedelta(minutes=15) else "current")
        )
    return dict(report, contact=contact)
