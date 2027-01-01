"""One physical outlet contributes at most once to the existing non-EV load."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta

from ems.storage import secret_box

PERIODS = ("now", "day", "week", "month", "year")
KINDS = (
    "dishwasher fridge freezer coffee kettle microwave airfryer "
    "washer dryer combo robot iron dehumidifier vacuum "
    "tv computer office console audio network light "
    "ac heater fan boiler aquarium pond bike other"
).split()


_NL = (
    "Vaatwasser|Koelkast|Vriezer|Koffiemachine|Waterkoker|Magnetron|Airfryer|"
    "Wasmachine|Wasdroger|Was-droogcombinatie|Robotstofzuiger|Strijkijzer|"
    "Luchtontvochtiger|Stofzuiger|Televisie|Computer|Thuiskantoor|Spelcomputer|"
    "Audioapparatuur|Netwerkapparatuur|Verlichting|Airconditioning|Elektrische verwarming|"
    "Ventilator|Boiler|Aquarium|Vijverpomp|Elektrische fiets|Ander apparaat"
).split("|")
_EN = (
    "Dishwasher|Fridge|Freezer|Coffee machine|Kettle|Microwave|Air fryer|"
    "Washing machine|Dryer|Washer dryer|Robot vacuum|Iron|Dehumidifier|Vacuum cleaner|"
    "Television|Computer|Home office|Game console|Audio equipment|Network equipment|Lighting|"
    "Air conditioning|Electric heater|Fan|Water heater|Aquarium|Pond pump|E-bike|"
    "Other appliance"
).split("|")
CATALOG = [dict(id=k, nl=nl, en=en) for k, nl, en in zip(KINDS, _NL, _EN, strict=True)]


def start_of(now, period):
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "year":
        return day.replace(month=1, day=1)
    if period == "month":
        return day.replace(day=1)
    if period == "week":
        return day - timedelta(days=day.weekday())
    return day


def delta(previous, reading, seconds):
    if not 0 < seconds <= 86400:
        return None, False
    watts, kwh = previous
    if reading.kwh is not None or kwh is not None:
        if kwh is None or reading.kwh is None or reading.kwh < kwh:
            return None, False
        return reading.kwh - kwh, seconds > 150
    if seconds > 150 or watts is None or reading.watts is None:
        return None, False
    return (watts + reading.watts) * seconds / 7200000, True


class PlugStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def init(self):
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS smart_plugs(
            id TEXT PRIMARY KEY,platform TEXT,source TEXT,credential TEXT,
            name TEXT,kind TEXT,room TEXT,parent TEXT,ts REAL,watts REAL,kwh REAL,counter_ts REAL,
            UNIQUE(platform,source));
            CREATE TABLE IF NOT EXISTS plug_intervals(
            slot INTEGER,id TEXT,energy REAL,seconds REAL,estimated INTEGER,
            PRIMARY KEY(slot,id));
            """)

    def targets(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT id,platform,source FROM smart_plugs")]

    def credential(self, source):
        with self.connection() as db:
            row = db.execute(
                "SELECT credential FROM smart_plugs WHERE platform='homewizard' AND source=?",
                (source,),
            ).fetchone()
            if row:
                return secret_box.decrypt_value(
                    secret_box.load_key(self.path), "socket." + source, json.loads(row[0])
                )
        return None

    def save(self, values, platform, source, token, reading, ts):
        uid = uuid.uuid4().hex
        encrypted = (
            json.dumps(
                secret_box.encrypt_value(secret_box.load_key(self.path), "socket." + source, token)
            )
            if token
            else None
        )
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM smart_plugs").fetchone()[0] >= 32:
                raise ValueError("limit")
            db.execute(
                "INSERT INTO smart_plugs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    platform,
                    source,
                    encrypted,
                    *values,
                    ts,
                    reading.watts,
                    reading.kwh,
                    ts if reading.kwh is not None else None,
                ),
            )
        return uid

    def change(self, uid, values):
        with self.connection() as db:
            if values is None:
                db.execute("DELETE FROM smart_plugs WHERE id=?", (uid,))
                db.execute("DELETE FROM plug_intervals WHERE id=?", (uid,))
            elif not db.execute(
                "UPDATE smart_plugs SET name=?,kind=?,room=?,parent=? WHERE id=?", (*values, uid)
            ).rowcount:
                raise ValueError("missing")

    def record(self, measurements, ts):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,ts,watts,kwh,counter_ts FROM smart_plugs").fetchall():
                uid, last_seen, w, k, counter_ts = row
                value = measurements.get(uid)
                if value is None or not value.usable or ts <= last_seen:
                    continue
                # Once a counter is present keep it as the sole energy source.
                # A power-only update must not erase the baseline or count twice.
                prev = counter_ts if counter_ts is not None else last_seen
                energy, estimated = delta((w, k), value, ts - prev)
                if energy is not None:
                    # Split across tariff and local day boundaries in proportion to overlap.
                    slot = int(prev // 900) * 900
                    while slot < ts:
                        span = min(slot + 900, ts) - max(prev, slot)
                        db.execute(
                            """INSERT INTO plug_intervals VALUES(?,?,?,?,?)
                        ON CONFLICT(slot,id) DO UPDATE SET energy=energy+excluded.energy,
                        seconds=seconds+excluded.seconds,
                        estimated=max(estimated,excluded.estimated)
                        """,
                            (
                                slot,
                                uid,
                                energy * span / (ts - prev),
                                span,
                                2 if ts - prev > 150 else int(estimated),
                            ),
                        )
                        slot += 900
                db.execute(
                    "UPDATE smart_plugs SET ts=?,watts=?,kwh=COALESCE(?,kwh),counter_ts=? "
                    "WHERE id=?",
                    (ts, value.watts, value.kwh, ts if value.kwh is not None else counter_ts, uid),
                )
            db.execute("DELETE FROM plug_intervals WHERE slot<?", (ts - 370 * 86400,))

    def report(self, now, period, anchor=None):
        stamp = now.timestamp()
        live = period == "now"
        start = start_of(now, period)
        end = now
        if anchor and not live:
            start = start_of(
                datetime.combine(anchor, datetime.min.time(), tzinfo=now.tzinfo), period
            )
            next_start = start_of(
                start + timedelta(days={"day": 1, "week": 7, "month": 32, "year": 366}[period]),
                period,
            )
            end = min(now, next_start)
        cutoff = end.timestamp()
        with self.connection() as db:
            db.execute("BEGIN")
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT id,platform,name,kind,room,parent,ts,watts,kwh FROM smart_plugs "
                    "ORDER BY rowid"
                )
            ]
            if not rows:
                return dict(devices=[], house=None, other=None, conflict=False)
            house = None
            stats = {}
            if live:
                row = db.execute(
                    "SELECT ts,non_ev_load_w FROM derived_samples ORDER BY ts DESC LIMIT 1"
                ).fetchone()
                if row and 0 <= stamp - datetime.fromisoformat(row[0]).timestamp() < 420:
                    house = row[1]
            else:
                start_iso = start.astimezone(UTC).isoformat()
                end_iso = end.astimezone(UTC).isoformat()
                # Only allocate measured load in quarters covered by the house recorder.
                loads = dict(
                    db.execute(
                        """SELECT unixepoch(ts)/900*900,avg(non_ev_load_w)
                    FROM derived_samples WHERE ts>=? AND ts<? AND non_ev_load_w IS NOT NULL
                    GROUP BY 1""",
                        (start_iso, end_iso),
                    )
                )
                if loads:
                    house = sum(
                        max(0, w) * min(900, cutoff - slot) / 3600000 for slot, w in loads.items()
                    )
                prices = dict(
                    db.execute(
                        """SELECT unixepoch(start_ts),eur_per_kwh
                    FROM price_slots WHERE start_ts>=? AND start_ts<?""",
                        (start_iso, end_iso),
                    )
                )
                for slot, uid, energy, seconds, estimate in db.execute(
                    "SELECT slot,id,energy,seconds,estimated FROM plug_intervals "
                    "WHERE slot>=? AND slot<? ORDER BY slot",
                    (start.timestamp(), cutoff),
                ):
                    data = stats.setdefault(
                        uid,
                        dict(
                            value=0.0,
                            cost=0.0,
                            estimated=False,
                            seconds=0.0,
                            bins={},
                            unmatched=False,
                        ),
                    )
                    data["value"] += energy
                    if estimate != 2:
                        data["seconds"] += seconds
                    data["estimated"] |= bool(estimate)
                    data["unmatched"] |= slot not in loads
                    if estimate == 2 or prices.get(slot) is None:
                        data["cost"] = None
                    elif data["cost"] is not None:
                        data["cost"] += prices[slot] * energy
                    local = datetime.fromtimestamp(slot, now.tzinfo)
                    key = local.strftime(
                        {"day": "%H", "week": "%d/%m", "month": "%d", "year": "%m"}[period]
                    )
                    data["bins"][key] = data["bins"].get(key, 0) + energy
        unmatched = False
        for row in rows:
            row["read_at"] = datetime.fromtimestamp(row["ts"], UTC).isoformat()
            row["offline"] = not 0 <= stamp - row.pop("ts") <= 150
            row["counter"] = row.pop("kwh") is not None
            if row["offline"]:
                row["watts"] = None
            data = stats.get(row["id"], {})
            row["value"] = row["watts"] if live else data.get("value")
            row["cost"] = data.get("cost")
            row["estimated"] = data.get("estimated", False)
            row["partial"] = not live and data.get("seconds", 0) + 150 < cutoff - start.timestamp()
            row["series"] = [dict(label=k, value=v) for k, v in data.get("bins", {}).items()]
            unmatched |= data.get("unmatched", False)
        measured = sum(r["value"] or 0 for r in rows)
        conflict = house is not None and (measured > house + 1e-6 or unmatched)
        return dict(
            devices=rows,
            house=house,
            conflict=conflict,
            other=None if conflict or house is None else max(0, house - measured),
        )
