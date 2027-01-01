"""Dutch feed-in terms. Keep gross consumption and wholesale prices distinct."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from zoneinfo import ZoneInfo

from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH, REFUND_KEY, SALDERING_END

NL = ZoneInfo("Europe/Amsterdam")
HISTORY = "prices.contract_history.v1"
# Tibber's purchase fee (inkoopvergoeding), €0.0205 + VAT. Part of its all-in price, also for
# households that never picked a supplier preset ("" means Tibber, as before the presets).
TIBBER_MARKUP = 0.0248
KEYS = (
    "prices.export_price_model", "prices.supplier", "prices.supplier_markup_eur_per_kwh",
    "prices.energy_tax_eur_per_kwh", "prices.fixed_feed_in_eur_per_kwh",
    "grid_fees.price_includes_all_fees", "grid_fees.import_fee_eur_per_kwh",
    "grid_fees.export_fee_eur_per_kwh", REFUND_KEY,
)


def remember(settings, changes, today):
    """A settings edit applies to this local day. Freeze earlier days before the first edit."""
    old = {k: settings[k] for k in KEYS}
    if not any(k in changes and changes[k] != old[k] for k in KEYS):
        return None
    journal = dict(settings.get(HISTORY, {}))
    # On the last day of saldering, selecting next year's model must not
    # reprice the energy already settled under net metering.
    if (today == date(2026, 12, 31)
            and changes.get("prices.export_price_model") in ("fixed", "spot_minus_tax")
            and changes["prices.export_price_model"] != old["prices.export_price_model"]):
        today = SALDERING_END
    # A second edit may precede the effective date of a scheduled change.
    # Preserve the terms then in force, not the already selected next contract.
    effective = on_day(settings, today.isoformat())
    snapshot = {key: effective[key] for key in KEYS}
    if not snapshot[REFUND_KEY]:
        # Absent means off: 0.47.0 wrote snapshots without this key and drops ones that have it,
        # so a home without a refund can still go back to that version.
        del snapshot[REFUND_KEY]
    journal.setdefault(today.isoformat(), snapshot)
    return journal


def on_day(settings, day):
    for until, snapshot in sorted(settings.get(HISTORY, {}).items()):
        if day < until:
            return settings | {REFUND_KEY: False} | snapshot
    return settings


def component(slot):
    if isinstance(slot, dict):
        return slot.get("market_eur_per_kwh")
    return getattr(slot, "market_eur_per_kwh", None)


@dataclass(frozen=True)
class FeedIn:
    model: str
    tax: float
    fixed: float
    deduction: float
    markup: float | None
    combined: float
    embedded: float = 0.0  # supplier markup inside the all-in price, for estimated splits only
    refund: bool = False  # supplier refunds the tax on grid power that was stored and fed back

    @classmethod
    def from_settings(cls, s, model=None):
        # Pre-68 presets and older phones encode markup + export deduction in one
        # wire field. Decompose once. Without a preset this is a standalone fee.
        supplier = s.get("prices.supplier")
        markup = float(s.get("prices.supplier_markup_eur_per_kwh", 0)) if supplier else None
        fee = float(s.get("grid_fees.export_fee_eur_per_kwh", 0))
        deduction = fee - markup if markup is not None and fee >= markup else fee
        return cls(
            model or s.get("prices.export_price_model", "spot_minus_tax"),
            float(s.get("prices.energy_tax_eur_per_kwh", ENERGY_TAX_2027_EUR_PER_KWH)),
            float(s.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
            round(deduction, 8), markup, fee,
            TIBBER_MARKUP if supplier in (None, "", "tibber") else markup or 0.0,
            bool(s.get(REFUND_KEY, False)),
        )

    def refund_rate(self, at: datetime | date) -> float:
        """Energy tax (incl. VAT) refunded per kWh bought, stored and fed back. Zero under net
        metering: there is no double tax to refund."""
        day = at.astimezone(NL).date() if isinstance(at, datetime) else at
        return self.tax if self.refund and day >= SALDERING_END else 0.0

    def quote(self, total, at: datetime | date, market=None):
        """Return €/kWh and provenance. Never use an estimated split to initiate trading."""
        day = at.astimezone(NL).date() if isinstance(at, datetime) else at
        if self.model == "fixed":
            return self.fixed - self.deduction, "fixed"
        if day < SALDERING_END:
            if self.model == "net_metering":
                return total - self.combined, "net_metering"
            return total - self.tax - self.combined, "legacy"
        if type(market) in (float, int) and isfinite(market):
            return market - self.deduction, "market"
        # Old caches lack a split. The estimate can inform a preview, but is
        # neither evidence of the customer's markup nor an authoritative price.
        return (total - self.tax - self.embedded) / 1.21 - self.deduction, "estimate"

    def credit(self, total, at, slot=None):
        return self.quote(total, at, component(slot))[0]
