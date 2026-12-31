"""Reporting only. A single background reader owns cloud I/O, never a request handler."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ems.economics import EconomicSnapshot
from ems.feed_in import FeedIn, on_day
from ems.household_review import STEP, floor, stamp, valid
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH
from ems.sources.joulo import Joulo, ReimbursementReader, Transaction

_log = logging.getLogger(__name__)
GAP = timedelta(minutes=7)
SKEW = timedelta(minutes=2)
REFRESH = 900


def agrees(wh, other):
    return other is not None and abs(wh - other) <= max(100, wh * 0.05)


def estimate(start, end, rows, prices, wh):
    """Marginal car cost, holding all other measured demand constant, including storage."""
    points = [(stamp(r["ts"]), r) for r in rows]
    if not points or points[0][0] > start + GAP or points[-1][0] >= end:
        return None
    points[0] = (start, points[0][1])
    points.append((end, None))
    cost = Decimal(0)
    energy = 0
    for (a, row), (b, _) in zip(points, points[1:], strict=False):
        car, grid = row.get("ev_power_w"), row.get("grid_power_w")
        if not (valid(car) and valid(grid) and car >= 0 and a < b <= a + GAP):
            return None
        imported = min(car, max(grid, 0))
        while a < b:
            slot = floor(a)
            if slot not in prices:
                return None
            buy, sell = prices[slot]
            until = min(slot + STEP, b)
            seconds = (until - a).total_seconds()
            energy += car * seconds / 3600
            cost += (
                (
                    Decimal(str(imported)) * Decimal(str(buy))
                    + Decimal(str(car - imported)) * Decimal(str(sell))
                )
                * Decimal(str(seconds))
                / 3600000
            )
            a = until
    if energy <= 0 or not agrees(wh, energy):
        return None
    return int((cost * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def reconcile(records, transactions: list[Transaction], connected):
    """One local plug window may cover several OCPP transactions. Never reuse a receipt."""
    groups = [[] for _ in records]
    unmatched = []
    uncertain = set()
    for item in transactions:
        possible = [
            i
            for i, r in enumerate(records)
            if r["start"]
            and stamp(r["start"]) - SKEW <= item.start
            and item.end <= stamp(r["end"]) + SKEW
        ]
        if len(possible) == 1:
            groups[possible[0]].append(item)
        else:
            uncertain.update(possible)
            unmatched.append(item)
    result = []
    for i, (r, items) in enumerate(zip(records, groups, strict=True)):
        wh, measured = r["charger_wh"], r["homewizard_wh"]
        remote = sum(t.wh for t in items) if items else None
        fee = None
        if r.get("partial") or not r["start"] or measured is None:
            state = "incomplete"
        elif not agrees(wh, measured):
            state = "mismatch"
        elif i in uncertain:
            state = "ambiguous"
        elif not connected:
            state = "unavailable"
        elif not items:
            state = "missing"
        elif abs(remote - wh) > max(20, wh * 0.01):
            state = "mismatch"
        elif any(t.cents is None for t in items):
            state = "pending"
        else:
            fee = sum(t.cents for t in items)
            state = (
                "matched"
                if all(t.eligible for t in items)
                else ("mixed" if any(t.eligible for t in items) else "excluded")
            )
        result.append(
            dict(
                start=r["start"], transactions=len(items),
                end=r["end"],
                charger_wh=wh,
                homewizard_wh=measured,
                joulo_wh=remote,
                fee=fee,
                state=state,
                cost=None,
            )
        )
    for item in unmatched:
        result.append(
            dict(
                end=item.end.isoformat(),
                charger_wh=None,
                homewizard_wh=None,
                joulo_wh=item.wh,
                fee=None,
                state="unmatched",
                cost=None,
            )
        )
    return result


def summarize(month, rows):
    local = [r for r in rows if r["state"] != "unmatched"]

    def total(field):
        if local and all(r[field] is not None for r in local):
            return sum(r[field] for r in local)
        return None

    cost, fee = total("cost"), total("fee")
    net = cost - fee if cost is not None and fee is not None else None
    return dict(
        month=month,
        local_only=len(rows) != len(local),
        wh=total("charger_wh"),
        cost=cost,
        fee=fee,
        net=net,
        sessions=sorted(rows, key=lambda r: r["end"], reverse=True),
    )


class ChargeReport:
    def __init__(
        self, monitor, zone, settings, day_model, source: ReimbursementReader | None, invalid=False
    ):
        self.monitor, self.zone, self.settings, self.day_model = monitor, zone, settings, day_model
        self.source, self.invalid = source, invalid
        self.report = None
        self._cache = {}

    async def cost(self, record, start, end):
        history = self.monitor.history
        if not history or not self.settings.get("meters.car_ip"):
            return None
        start_iso, end_iso = start.isoformat(), end.isoformat()
        prices = {}
        for p in await history.prices_between(floor(start).isoformat(), end_iso):
            slot = stamp(p["start_ts"])
            raw = p["eur_per_kwh"]
            if not valid(raw):
                continue
            terms = on_day(self.settings, slot.astimezone(self.zone).date().isoformat())
            current = str(terms.get("prices.export_price_model", "spot_minus_tax"))
            econ = EconomicSnapshot.from_settings(
                terms,
                raw_price_eur_per_kwh=raw,
                export_model=self.day_model(slot.astimezone(self.zone).date().isoformat(), current),
                energy_tax_eur_per_kwh=float(
                    terms.get("prices.energy_tax_eur_per_kwh", ENERGY_TAX_2027_EUR_PER_KWH)
                ),
                fixed_feed_in_eur_per_kwh=float(
                    terms.get("prices.fixed_feed_in_eur_per_kwh", 0.01)
                ),
            )
            rule = FeedIn.from_settings(terms, econ.export_model)
            prices[slot] = (econ.import_price_eur_per_kwh, rule.credit(raw, slot, p))
        rows = await history.raw_between(start_iso, end_iso, limit=130000)
        return await asyncio.to_thread(estimate, start, end, rows, prices, record["charger_wh"])

    async def refresh(self, now):
        today = now.astimezone(self.zone)
        previous = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=1
        )
        since = previous.replace(day=1).astimezone(UTC)
        months = {d.strftime("%Y-%m"): [] for d in (today, previous)}
        records = [r.copy() for r in self.monitor.archive if since <= stamp(r["end"]) <= now]
        state = "configuration" if self.invalid else "unlinked"
        position = None
        items = []
        if self.source:
            try:
                items = await self.source.sessions(since - timedelta(days=7), now)
                state = "online"
            except Exception:
                _log.warning("Joulo sessions unavailable")
                state = "offline"
            if state == "online":
                try:
                    position = await self.source.position(today.year)
                except Exception:
                    _log.warning("Joulo annual position unavailable")
        report = reconcile(records, items, state == "online")
        cache = {}
        for r, out in zip(records, report, strict=False):
            if (
                r.get("partial")
                or not r["start"]
                or not agrees(r["charger_wh"], r["homewizard_wh"])
            ):
                continue
            start, end = stamp(r["start"]), stamp(r["end"])
            if not start < end <= start + timedelta(days=7):
                continue
            key = (
                start,
                end,
                r["charger_wh"],
                r["homewizard_wh"],
                self.settings.get("meters.car_ip"),
                tuple(
                    (k, v)
                    for k, v in sorted(self.settings.items())
                    if k.startswith("grid_fees.")
                    or k
                    in {
                        "prices.energy_tax_eur_per_kwh",
                        "prices.fixed_feed_in_eur_per_kwh",
                        "prices.export_price_model",
                    }
                ),
            )
            try:
                value = self._cache.get(key)
                if value is None:
                    value = await self.cost(r, start, end)
                if value is not None:
                    cache[key] = out["cost"] = value
            except Exception:
                continue
        self._cache = cache
        for row in report:
            month = stamp(row["end"]).astimezone(self.zone).strftime("%Y-%m")
            if month in months and stamp(row["end"]) <= now:
                months[month].append(row)
        self.report = dict(
            status=state,
            as_of=now.isoformat(),
            year=today.year,
            position=position,
            months=[summarize(k, v) for k, v in months.items()],
        )

    def snapshot(self, now):
        if not self.report:
            return dict(status="loading", months=[])
        if not timedelta(0) <= now - stamp(self.report["as_of"]) < timedelta(seconds=2 * REFRESH):
            return dict(status="offline", months=[], year=now.astimezone(self.zone).year)
        return self.report

    async def run(self, stop):
        await self.monitor.ready.wait()
        while not stop.is_set():
            try:
                async with asyncio.timeout(90):
                    await self.refresh(datetime.now(UTC))
            except Exception:
                _log.warning("Charging report unavailable")
                self.report = dict(status="offline", as_of=datetime.now(UTC).isoformat(), months=[])
            try:
                await asyncio.wait_for(stop.wait(), REFRESH)
            except TimeoutError:
                pass


def configured_report(monitor, zone, settings, day_model, env=None):
    if monitor is None:
        return None
    env = os.environ if env is None else env
    token = env.get("EMS_JOULO_TOKEN", "")
    charger = env.get("EMS_JOULO_CHARGER_ID", "")
    source = None
    invalid = False
    if token or charger:
        try:
            source = Joulo(token, charger)
        except ValueError:
            invalid = True
    return ChargeReport(monitor, zone, settings, day_model, source, invalid)
