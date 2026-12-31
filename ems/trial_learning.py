"""Small, durable record of plug cycles. Never turn a missed start into a departure."""

from collections import Counter
from datetime import UTC, datetime, timedelta

from ems.trial_capture import MESSAGES, describe

HISTORY_KEY = "car.tibber.capture.v1"
WINDOW = timedelta(days=28)
LIMIT = 256


class CaptureHistory:
    def __init__(self, saved=None):
        data = saved if isinstance(saved, dict) else {}
        self.open = data.get("open") is True
        self.events = []
        self.dirty = False
        events = data.get("events")
        for item in events[:LIMIT] if isinstance(events, list) else ():
            try:
                at = datetime.fromisoformat(item["at"])
                code = item["code"]
                if at.tzinfo and code in MESSAGES:
                    self.events.append(dict(at=at.astimezone(UTC).isoformat(), code=code))
            except (TypeError, KeyError, ValueError, OverflowError):
                continue

    def start(self, now, reason):
        # A reboot during charging does not create another confirmed start.
        if self.open:
            return
        self.open = self.dirty = True
        if reason:
            self.events.insert(0, dict(at=now.astimezone(UTC).isoformat(), code=reason))
            del self.events[LIMIT:]

    def unplug(self):
        if self.open:
            self.open = False
            self.dirty = True

    async def flush(self, storage, now=None):
        if now is not None:
            bounded = [r for r in self.events if datetime.fromisoformat(r["at"]) >= now - WINDOW]
            if len(bounded) != len(self.events):
                self.events = bounded
                self.dirty = True
        if self.dirty and storage:
            self.dirty = False
            try:
                await storage.set_many({HISTORY_KEY: dict(open=self.open, events=self.events[:])})
            except BaseException:
                self.dirty = True
                raise

    def recent(self, now):
        return [
            r["code"] for r in self.events if now - WINDOW <= datetime.fromisoformat(r["at"]) <= now
        ]

    def summary(self, now):
        codes = self.recent(now)
        return dict(
            missed=len(codes),
            reasons=dict(Counter(codes)),
            last=describe(codes[0]) if codes else None,
        )


def installation_issue(settings, layout):
    from ems.cars import by_id
    from ems.ev_limits import charging_limits

    limits = charging_limits(settings, by_id(settings.get("ev.car_id", "")), layout)
    if not limits.phases:
        return "phases"
    if not settings.get("ev.circuit_a"):
        return "circuit"
    if not limits.kw:
        return "limit"
    return None
