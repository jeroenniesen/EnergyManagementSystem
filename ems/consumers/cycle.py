"""Notice from the power of a plug that a wash is done. Only tells, never switches."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

# Only appliances with a start and an end. A fridge or television is never "done".
QUIET = {
    "washer": timedelta(minutes=5),
    "dryer": timedelta(minutes=5),
    "combo": timedelta(minutes=8),
    "dishwasher": timedelta(minutes=20),  # dries for a while with hardly any power
}
BUSY_W = 50.0  # a programme really runs: above a lit display or standby
IDLE_W = 10.0
SHORTEST = timedelta(minutes=10)  # opening the door or choosing a programme is not a wash
LONGEST_GAP = timedelta(minutes=5)  # without readings nobody knows whether it kept running
FORGET = timedelta(hours=1)


@dataclass
class Cycle:
    start: datetime | None = None
    last_use: datetime | None = None  # the last reading above standby
    seen: datetime | None = None
    quiet_since: datetime | None = None

    def observe(self, kind: str, watts: float | None, now: datetime) -> datetime | None:
        """One reading. Returns when the programme started, once, at the moment it is done."""
        quiet = QUIET.get(kind)
        if quiet is None:
            self.__init__()
            return None
        if watts is None:
            return None
        gap = now - self.seen if self.seen else timedelta()
        self.seen = now
        if gap > FORGET:
            self.start = self.quiet_since = None
        elif gap > LONGEST_GAP:
            self.quiet_since = None
        if self.start is None:
            if watts >= BUSY_W:
                self.start = self.last_use = now
            return None
        if watts > IDLE_W:
            self.last_use, self.quiet_since = now, None
            return None
        self.quiet_since = self.quiet_since or now
        if now - self.quiet_since < quiet:
            return None
        start, used = self.start, (self.last_use or self.start) - self.start
        self.start = self.quiet_since = None
        return start if used >= SHORTEST else None
