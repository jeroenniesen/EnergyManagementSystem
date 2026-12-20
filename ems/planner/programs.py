"""Resident battery programs. Internal state is never a general settings field."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta

KEY = "_battery_program"
FULL = "strategy.nightly_full"
RESERVE = "battery.night_reserve_kwh"
ADVICE = "ev.advice_enabled"
KEYS = (KEY, FULL, RESERVE, ADVICE)
# Host-only acceptance gate, after observing the new policies. A phone cannot arm it.
ACCEPTED = os.environ.get("EMS_BATTERY_PROGRAMS_REVIEWED") == "1"
BOUNDS = {"auto": (0, 0), "full": (0, 0), "self": (0, 0), "room": (0, 0),
          "safe": (20, 90), "cheap": (10, 40), "trip": (1, 28)}


@dataclass(frozen=True)
class Program:
    mode: str = "auto"
    value: int = 0

    def __post_init__(self):
        if not isinstance(self.mode, str) or self.mode not in BOUNDS:
            raise ValueError("invalid mode")
        low, high = BOUNDS[self.mode]
        if type(self.value) is not int or not low <= self.value <= high:
            raise ValueError("invalid parameter")

    @property
    def trial(self) -> bool:
        return self.mode not in ("auto", "full") and not ACCEPTED

    @property
    def nightly(self) -> bool:
        return self.mode in ("full", "safe", "cheap")

    def fields(self) -> dict:
        return {"mode": self.mode, "value": self.value}


def selection(settings: dict, today: date, *, live: bool = False) -> Program:
    fallback = Program("full" if settings.get(FULL) else "auto")
    state = settings.get(KEY)
    if not isinstance(state, dict):
        return fallback
    try:
        p = Program(state["mode"], state["value"])
        if p.mode == "trip":
            remaining = (date.fromisoformat(state["until"]) - today).days
            p = (Program("trip", remaining) if remaining > 0 else
                 Program(state["previous"]["mode"], state["previous"]["value"]))
        if live and (p.trial or state.get("trial")):
            return fallback
        return p if p.mode not in ("auto", "full") else fallback
    except (ValueError, KeyError, TypeError):
        return fallback


def new_state(settings: dict, today: date, program: Program, history: list) -> dict:
    current = selection(settings, today, live=not program.trial)
    state = dict(program.fields(), history=history[:8], trial=program.trial)
    if program.mode == "trip":
        state["until"] = (today + timedelta(days=program.value)).isoformat()
        state["previous"] = (settings[KEY]["previous"] if current.mode == "trip"
                             else current.fields())
    return state
