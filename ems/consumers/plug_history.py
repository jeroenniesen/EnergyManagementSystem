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
            -- Beside the tables above, so an older EMS version can still read those.
            CREATE TABLE IF NOT EXISTS plug_details(
            id TEXT PRIMARY KEY,purpose TEXT NOT NULL DEFAULT 'appliance',
            switching INTEGER NOT NULL DEFAULT 0,hardware TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS plug_safety(
            id TEXT PRIMARY KEY,blocked INTEGER NOT NULL DEFAULT 0,
            power INTEGER NOT NULL DEFAULT 0);
            INSERT OR IGNORE INTO plug_safety(id,power)
            SELECT id,watts IS NOT NULL FROM smart_plugs;
            CREATE TABLE IF NOT EXISTS plug_archive(
            id TEXT PRIMARY KEY,platform TEXT,name TEXT,kind TEXT,room TEXT,parent TEXT,
            purpose TEXT,removed REAL);
            """)

    def targets(self):
        with self.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT p.id,p.platform,p.source,p.name,p.kind,
                    COALESCE(d.purpose,'appliance') purpose,COALESCE(d.switching,0) switching,
                    COALESCE(d.hardware,'') hardware,COALESCE(s.blocked,0) blocked,
                    COALESCE(s.power,0) power
                    FROM smart_plugs p LEFT JOIN plug_details d ON d.id=p.id
                    LEFT JOIN plug_safety s ON s.id=p.id"""
                )
            ]

    @staticmethod
    def _label(platform, source):
        # The HomeWizard label dates from before there were more brands with a secret.
        return "socket." + source if platform == "homewizard" else f"plug.{platform}.{source}"

    def credential(self, source, platform="homewizard"):
        with self.connection() as db:
            row = db.execute(
                "SELECT credential FROM smart_plugs WHERE platform=? AND source=?",
                (platform, source),
            ).fetchone()
            if row and row[0]:
                return secret_box.decrypt_value(
                    secret_box.load_key(self.path), self._label(platform, source),
                    json.loads(row[0]),
                )
        return None

    def _encrypt(self, platform, source, token):
        if not token:
            return None
        key = secret_box.load_key(self.path)
        return json.dumps(secret_box.encrypt_value(key, self._label(platform, source), token))

    @staticmethod
    def _unique(db, uid, platform, hardware):
        # Multiple outlets of a strip share a MAC within one adapter. Across
        # adapters we cannot prove outlet independence, so refuse the second link.
        if hardware and db.execute(
            "SELECT 1 FROM plug_details d JOIN smart_plugs p USING(id) "
            "WHERE d.hardware=? AND p.platform!=? AND p.id!=?", (hardware, platform, uid)
        ).fetchone():
            raise sqlite3.IntegrityError("duplicate outlet")

    def block(self, uid):
        """Keep the original identity until an explicit relink, even after restart."""
        with self.connection() as db:
            db.execute("UPDATE plug_safety SET blocked=1 WHERE id=?", (uid,))
            db.execute("UPDATE plug_details SET switching=0 WHERE id=?", (uid,))
            db.execute("UPDATE smart_plugs SET ts=0,watts=NULL,kwh=NULL,counter_ts=NULL "
                       "WHERE id=?", (uid,))

    @staticmethod
    def _split_history(db, uid):
        if not db.execute("SELECT 1 FROM plug_intervals WHERE id=?", (uid,)).fetchone():
            return
        # Reuse the archived-device projection. Keep the public live id stable.
        previous = uid + "." + uuid.uuid4().hex[:16]
        db.execute("""INSERT INTO plug_archive SELECT ?,platform,name,kind,room,parent,
                   purpose,unixepoch() FROM smart_plugs JOIN plug_details USING(id)
                   WHERE id=?""", (previous, uid))
        db.execute("UPDATE plug_intervals SET id=? WHERE id=?", (previous, uid))
        db.execute("UPDATE smart_plugs SET ts=0,watts=NULL,kwh=NULL,counter_ts=NULL "
                   "WHERE id=?", (uid,))

    def details(self, uid, *, labels=None, **values):
        """Set purpose, switching or hardware of one plug. Unnamed fields keep their value."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT platform FROM smart_plugs WHERE id=?", (uid,)).fetchone()
            if not row:
                raise ValueError("missing")
            self._unique(db, uid, row[0], values.get("hardware"))
            db.execute("INSERT OR IGNORE INTO plug_details(id) VALUES(?)", (uid,))
            if "purpose" in values and db.execute(
                "SELECT 1 FROM plug_details WHERE id=? AND purpose!=?", (uid, values["purpose"])
            ).fetchone():
                self._split_history(db, uid)
            for column in ("purpose", "switching", "hardware"):
                if column in values:
                    db.execute(
                        f"UPDATE plug_details SET {column}=? WHERE id=?", (values[column], uid))

            if labels is not None:
                db.execute("UPDATE smart_plugs SET name=?,kind=?,room=?,parent=? WHERE id=?",
                           (*labels, uid))

    def update_credential(self, uid, platform, source, token):
        """Another outlet on this strip shares access, never its measurement or identity."""
        encrypted = self._encrypt(platform, source, token)
        with self.connection() as db:
            db.execute("UPDATE smart_plugs SET credential=? "
                       "WHERE id=? AND platform=? AND source=?", (encrypted, uid, platform, source))

    def relink(self, uid, platform, source, token, reading, ts):
        """New access for the same plug, or another plug that takes over its place.

        History stays. A different plug starts counting from its own register, so the difference
        between two registers is never booked as use."""
        encrypted = self._encrypt(platform, source, token)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT platform,source,hardware,blocked FROM smart_plugs "
                "LEFT JOIN plug_details USING(id) LEFT JOIN plug_safety USING(id) WHERE id=?",
                (uid,)).fetchone()
            if not row:
                raise ValueError("missing")
            if row["hardware"] and not reading.hardware:
                raise ValueError("identity_unverified")
            self._unique(db, uid, platform, reading.hardware)
            if (tuple(row[:2]) == (platform, source) and not row["blocked"]
                    and (not row["hardware"] or row["hardware"] == reading.hardware)):
                if reading.hardware:
                    db.execute("UPDATE plug_details SET hardware=? WHERE id=?",
                               (reading.hardware, uid))
                db.execute("UPDATE smart_plugs SET credential=? WHERE id=?", (encrypted, uid))
                return
            db.execute(
                "UPDATE smart_plugs SET platform=?,source=?,credential=?,ts=?,watts=?,kwh=?,"
                "counter_ts=? WHERE id=?",
                (platform, source, encrypted, reading.measured_at(ts), reading.watts, reading.kwh,
                 ts if reading.kwh is not None else None, uid),  # count from the link on
            )
            # Another device: the permission to switch was given for the old one.
            db.execute("INSERT OR IGNORE INTO plug_details(id) VALUES(?)", (uid,))
            db.execute("UPDATE plug_details SET switching=0,hardware=? WHERE id=?",
                       (reading.hardware, uid))
            db.execute("INSERT OR REPLACE INTO plug_safety(id,power) VALUES(?,?)",
                       (uid, reading.watts is not None))

    def archive(self, uid, ts):
        """Unlink the plug but keep what it measured."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                """INSERT INTO plug_archive SELECT p.id,p.platform,p.name,p.kind,p.room,p.parent,
                COALESCE(d.purpose,'appliance'),? FROM smart_plugs p
                LEFT JOIN plug_details d ON d.id=p.id WHERE p.id=?""", (ts, uid)
            ).rowcount:
                raise ValueError("missing")
            db.execute("DELETE FROM plug_safety WHERE id=?", (uid,))
            db.execute("DELETE FROM smart_plugs WHERE id=?", (uid,))
            db.execute("DELETE FROM plug_details WHERE id=?", (uid,))

    def save(self, values, platform, source, token, reading, ts, *,
             purpose="appliance", switching=False):
        uid = uuid.uuid4().hex
        encrypted = self._encrypt(platform, source, token)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._unique(db, uid, platform, reading.hardware)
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
                    reading.measured_at(ts),
                    reading.watts,
                    reading.kwh,
                    ts if reading.kwh is not None else None,  # count from the link on
                ),
            )
            db.execute("INSERT INTO plug_details(id,purpose,switching,hardware) VALUES(?,?,?,?)",
                       (uid, purpose, int(switching), reading.hardware))
            db.execute("INSERT INTO plug_safety(id,power) VALUES(?,?)",
                       (uid, reading.watts is not None))
        return uid

    def change(self, uid, values):
        with self.connection() as db:
            if values is None:
                for table in ("smart_plugs", "plug_details", "plug_safety",
                              "plug_archive", "plug_intervals"):
                    db.execute(f"DELETE FROM {table} WHERE id=? OR instr(id,?)=1",
                               (uid, uid + "."))
            elif not db.execute(
                "UPDATE smart_plugs SET name=?,kind=?,room=?,parent=? WHERE id=?", (*values, uid)
            ).rowcount:
                raise ValueError("missing")

    def record(self, measurements, ts, sources=None):
        """`sources` is which plug each reading came from. A plug replaced meanwhile is skipped,
        because its old register says nothing about the new one."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute(
                    "SELECT id,ts,watts,kwh,counter_ts,platform,source FROM smart_plugs"
            ).fetchall():
                uid, last_seen, w, k, counter_ts, *plug = row
                if sources is not None and sources.get(uid) != tuple(plug):
                    continue
                value = measurements.get(uid)
                if value is None or not value.usable:
                    continue
                measured = value.measured_at(ts)
                counted = value.counted_at(ts) if value.kwh is not None else None
                if measured <= last_seen and (counted is None or counted <= (counter_ts or 0)):
                    continue
                if value.watts is not None:
                    db.execute("UPDATE plug_safety SET power=1 WHERE id=? AND power=0", (uid,))
                # Once a counter is present keep it as the sole energy source.
                # A power-only update must not erase the baseline or count twice.
                prev = counter_ts if counter_ts is not None else last_seen
                end = counted if counted is not None else measured
                energy, estimated = delta((w, k), value, end - prev)
                if energy is not None:
                    # Split across tariff and local day boundaries in proportion to overlap.
                    slot = int(prev // 900) * 900
                    while slot < end:
                        span = min(slot + 900, end) - max(prev, slot)
                        db.execute(
                            """INSERT INTO plug_intervals VALUES(?,?,?,?,?)
                        ON CONFLICT(slot,id) DO UPDATE SET energy=energy+excluded.energy,
                        seconds=seconds+excluded.seconds,
                        estimated=max(estimated,excluded.estimated)
                        """,
                            (
                                slot,
                                uid,
                                energy * span / (end - prev),
                                span,
                                2 if end - prev > 150 else int(estimated),
                            ),
                        )
                        slot += 900
                if measured > last_seen:
                    db.execute("UPDATE smart_plugs SET ts=?,watts=? WHERE id=?",
                               (measured, value.watts, uid))
                if counted is not None and counted > (counter_ts or 0):
                    db.execute("UPDATE smart_plugs SET kwh=?,counter_ts=? WHERE id=?",
                               (value.kwh, counted, uid))
            db.execute("DELETE FROM plug_intervals WHERE slot<?", (ts - 370 * 86400,))
            db.execute("DELETE FROM plug_archive WHERE removed<?", (ts - 370 * 86400,))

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
                    """SELECT p.id,platform,name,kind,room,parent,ts,watts,kwh,
                    COALESCE(d.purpose,'appliance') purpose,COALESCE(d.switching,0) switching,
                    0 archived FROM smart_plugs p LEFT JOIN plug_details d ON d.id=p.id
                    ORDER BY p.rowid"""
                )
            ]
            if not live:
                # A removed plug whose history was kept still explains the periods it measured.
                rows += [
                    dict(r)
                    for r in db.execute(
                        """SELECT id,platform,name,kind,room,parent,removed ts,NULL watts,NULL kwh,
                        purpose,0 switching,1 archived FROM plug_archive WHERE id IN
                        (SELECT id FROM plug_intervals WHERE slot>=? AND slot<?) ORDER BY rowid""",
                        (start.timestamp(), cutoff),
                    )
                ]
            if not rows:
                return dict(devices=[], others=[], house=None, other=None, conflict=False)
            # A car or balcony panels on a plug already count in their own place.
            counted = {r["id"] for r in rows if r["purpose"] == "appliance"}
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
            row["archived"], row["switching"] = bool(row["archived"]), bool(row["switching"])
            row["offline"] = row["archived"] or not 0 <= stamp - row.pop("ts") <= 150
            row["counter"] = row.pop("kwh") is not None
            if row["offline"]:
                row["watts"] = None
            data = stats.get(row["id"], {})
            row["value"] = row["watts"] if live else data.get("value")
            row["cost"] = data.get("cost")
            row["estimated"] = data.get("estimated", False)
            row["partial"] = not live and data.get("seconds", 0) + 150 < cutoff - start.timestamp()
            row["series"] = [dict(label=k, value=v) for k, v in data.get("bins", {}).items()]
            unmatched |= row["id"] in counted and data.get("unmatched", False)
        devices = [r for r in rows if r["id"] in counted]
        measured = sum(r["value"] or 0 for r in devices)
        conflict = house is not None and (measured > house + 1e-6 or unmatched)
        return dict(
            devices=devices,
            others=[r for r in rows if r["id"] not in counted],
            house=house,
            conflict=conflict,
            other=None if conflict or house is None else max(0, house - measured),
        )
