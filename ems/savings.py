"""Estimated arbitrage savings for a plan (SPEC §9.1 savings panel).

A rough, illustrative *net* figure: per discharge slot, the margin over the cost to have
stored that energy — charge price / efficiency PLUS degradation + risk. The delivered-energy
cost is priced at the *worst* (highest) of the plan's charge slots — a deliberately
conservative basis so the figure is a lower bound and never overclaims (GOAL §2/§5). Note
this is more conservative than the planner's own break-even, which sizes against the
cheapest-quartile charge price.

Discharge energy (W-B2): when a house-load profile is supplied, each discharge slot uses
``min(load_w, max_discharge_w) × 15 min`` — the same AC quantum winter demand-sizing /
evening-reserve use — not a fixed 1.5 kW assumption. Without a profile, the legacy
``discharge_kw`` fallback remains for UI / canned digests.
"""
from __future__ import annotations

from datetime import datetime

from ems.domain import BatteryIntent
from ems.economics import EconomicSnapshot
from ems.planner.schedule import Plan
from ems.tariffs import TariffPolicy

_SLOT_HOURS = 0.25
_DEFAULT_MAX_DISCHARGE_W = 4000.0


def _discharge_ac_kwh(
    *,
    start: datetime,
    load_w_by: dict[datetime, float] | None,
    max_discharge_w: float | None,
    discharge_kw: float,
    slot_power_w: float | None = None,
) -> float:
    """AC kWh the battery can serve into the house in one discharge slot."""
    if load_w_by is not None:
        load_w = max(0.0, float(load_w_by.get(start, 0.0)))
        cap = (
            float(max_discharge_w)
            if max_discharge_w is not None and max_discharge_w > 0
            else _DEFAULT_MAX_DISCHARGE_W
        )
        if slot_power_w is not None and slot_power_w > 0:
            cap = min(cap, float(slot_power_w))
        return min(load_w, cap) * _SLOT_HOURS / 1000.0
    return max(0.0, float(discharge_kw)) * _SLOT_HOURS


def estimate_daily_savings_eur(
    plan: Plan,
    price_by_start: dict[datetime, float],
    *,
    efficiency: float = 0.90,
    discharge_kw: float = 1.5,
    degradation_eur_per_kwh: float = 0.05,
    risk_margin_eur_per_kwh: float = 0.02,
    tariff_policy: TariffPolicy | None = None,
    load_w_by: dict[datetime, float] | None = None,
    max_discharge_w: float | None = None,
) -> float:
    """Net €: sum over discharge slots of (discharge_price − delivered_cost) × per-slot energy,
    where delivered_cost = max_charge_price/efficiency + degradation + risk. 0.0 on no-trade.

    With ``load_w_by``, per-slot energy is house load capped by ``max_discharge_w`` (and any
    slot ``power_w``). Without a profile, energy is ``discharge_kw × 0.25 h`` (legacy).
    """
    policy = tariff_policy or TariffPolicy()
    charge_prices = [
        policy.normalize(price_by_start[s.start]).import_eur_per_kwh
        for s in plan.slots
        if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET and s.start in price_by_start
    ]
    if not charge_prices:
        return 0.0
    delivered_cost = EconomicSnapshot(
        import_price_eur_per_kwh=max(charge_prices),
        export_price_eur_per_kwh=max(charge_prices),
        round_trip_efficiency=efficiency,
        degradation_eur_per_kwh=degradation_eur_per_kwh,
        risk_margin_eur_per_kwh=risk_margin_eur_per_kwh,
    ).delivered_energy_cost()
    total = 0.0
    for s in plan.slots:
        if s.intent is BatteryIntent.DISCHARGE_FOR_LOAD and s.start in price_by_start:
            margin = policy.normalize(price_by_start[s.start]).import_eur_per_kwh - delivered_cost
            if margin > 0:
                energy = _discharge_ac_kwh(
                    start=s.start,
                    load_w_by=load_w_by,
                    max_discharge_w=max_discharge_w,
                    discharge_kw=discharge_kw,
                    slot_power_w=s.power_w,
                )
                if energy > 0:
                    total += margin * energy
    return round(total, 2)
