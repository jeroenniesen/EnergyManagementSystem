"""End of Dutch net metering (saldering) on 1 January 2027 — the homeowner-facing transition.

Three things live here, all small and testable without a clock:

- the 2027 energy-tax figure the export value uses (``ENERGY_TAX_2027_EUR_PER_KWH``);
- ``export_change`` — the additive ``/api/dashboard`` block the app and web use to explain what
  changes (before the date) and what EMS did (after it);
- ``run_transition`` — the once-a-cycle job in the notify loop: a heads-up notification in the
  two weeks before the date, and on/after the date an automatic switch of a stored
  ``net_metering`` export model to ``spot_minus_tax`` (owner decision 2026-12-13: automatic, with
  notice and a way back that is never saldering — the household may pick a fixed feed-in tariff).

Households already on the product default (``spot_minus_tax``) or on ``fixed`` are untouched: the
switch only changes a model that the law ends. Days before the switch keep the money figures they
were stored with (``daily_finance`` rows are per day), so December stays valued under saldering.
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

_log = logging.getLogger("ems.saldering")

SALDERING_END = date(2027, 1, 1)
NOTICE_DAYS = 14
# Keep the "EMS switched" card on Home for two weeks after the date, then it moves to Settings.
AFTER_CARD_DAYS = 14

# Energiebelasting elektriciteit 2027, first bracket: €0.0880 ex VAT = €0.1065 incl. 21% VAT
# (Belastingplan 2027). Used for imports and approximate splits of legacy prices.
ENERGY_TAX_2027_EUR_PER_KWH = 0.1065
# The previous product default. It was never a real tariff (2026 was €0.1109 incl. VAT), so a
# stored value equal to it is migrated to the 2027 figure (see ems.settings migration).
LEGACY_DEFAULT_ENERGY_TAX = 0.13

EXPORT_MODEL_KEY = "prices.export_price_model"
CONFIRMED_KEY = "prices.export_model_confirmed"
REFUND_KEY = "prices.battery_tax_refund"
# runtime_state keys (override/control-state store): when the switch ran, and from which model.
SWITCHED_AT_KEY = "prices.saldering_switched_at"
SWITCHED_FROM_KEY = "prices.saldering_switched_from"

NOTICE_KEY = "saldering_ending"
SWITCHED_KEY = "saldering_switched"


TAX_MIGRATED_KEY = "prices.energy_tax_2027_migrated"


def tax_migration_writes(stored: dict[str, Any]) -> dict[str, Any]:
    """Boot-time, once: a stored copy of the old €0.13 default becomes the 2027 rate. The marker
    (also written by every explicit save of the tax, see api) keeps a deliberate 0.13."""
    if stored.get(TAX_MIGRATED_KEY):
        return {}
    if stored.get("prices.energy_tax_eur_per_kwh") == LEGACY_DEFAULT_ENERGY_TAX:
        return {"prices.energy_tax_eur_per_kwh": ENERGY_TAX_2027_EUR_PER_KWH,
                TAX_MIGRATED_KEY: True}
    return {}


def model_for_day(current: str, day: str | date, *, switched_from: str | None) -> str:
    """Export model to value one local day with: days before the end date keep saldering when EMS
    switched this household away from it (finance is per day; December stays December)."""
    day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
    if switched_from == "net_metering" and day_str < SALDERING_END.isoformat():
        return "net_metering"
    return current


def saldering_ended(today: date) -> bool:
    return today >= SALDERING_END


def net_metering_allowed(today: date) -> bool:
    """Saving ``net_metering`` is refused from the end date on: the law no longer offers it."""
    return not saldering_ended(today)


def _model(settings: dict[str, Any]) -> str:
    return str(settings.get(EXPORT_MODEL_KEY) or "spot_minus_tax")


def export_change(
    settings: dict[str, Any], today: date, *, switched_at: str | None = None,
) -> dict[str, Any] | None:
    """Additive dashboard block, or None when there is nothing to tell (outside the window).

    ``phase``:
    - ``upcoming``  — before the date. ``will_switch`` says whether EMS will change this
      household's model (only when it is still on ``net_metering``).
    - ``switched``  — on/after the date and EMS changed the model (``switched_at`` set).
    - ``ended``     — on/after the date, nothing to change (already dynamic/fixed).
    """
    from ems.feed_in import FeedIn

    days_left = (SALDERING_END - today).days
    model = _model(settings)
    base = {
        "date": SALDERING_END.isoformat(),
        "days_left": max(0, days_left),
        "export_model": model,
        "energy_tax_eur_per_kwh": round(float(settings.get(
            "prices.energy_tax_eur_per_kwh", ENERGY_TAX_2027_EUR_PER_KWH)), 4),
        "export_fee_eur_per_kwh": round(FeedIn.from_settings(settings).deduction, 4),
        "fixed_feed_in_eur_per_kwh": round(float(settings.get(
            "prices.fixed_feed_in_eur_per_kwh", 0.01) or 0.0), 4),
        "battery_tax_refund": bool(settings.get(REFUND_KEY, False)),
    }
    if days_left > 0:
        # Before the date the card shows for everyone, but EMS only acts for net_metering.
        return {**base, "phase": "upcoming", "will_switch": model == "net_metering",
                "show_on_home": days_left <= NOTICE_DAYS + 7}
    since = (today - SALDERING_END).days
    if model == "net_metering":
        # Date passed but the switch has not run yet (first minutes of the year, or a retry):
        # say what is about to happen, never "nothing changes".
        return {**base, "phase": "upcoming", "will_switch": True, "show_on_home": True}
    if switched_at:
        return {**base, "phase": "switched", "will_switch": False, "switched_at": switched_at,
                "show_on_home": since < AFTER_CARD_DAYS}
    if since < AFTER_CARD_DAYS:
        return {**base, "phase": "ended", "will_switch": False, "show_on_home": since < 3}
    return None


def net_metering_disabled(schema: list[dict], today: date) -> list[dict]:
    """Settings schema for the UI: from the end date `net_metering` is shown but not selectable."""
    if net_metering_allowed(today):
        return schema
    out = []
    for row in schema:
        if row.get("key") == EXPORT_MODEL_KEY:
            disabled = list(row.get("disabled_options") or [])
            if "net_metering" not in disabled:
                disabled.append("net_metering")
            row = {**row, "disabled_options": disabled}
        out.append(row)
    return out


def notice_text(today: date) -> tuple[str, str]:
    days = (SALDERING_END - today).days
    when = "morgen" if days == 1 else f"over {days} dagen"
    return (
        "Saldering stopt op 1 januari",
        f"De salderingsregeling stopt {when}. Teruggeleverde stroom levert daarna minder op. "
        "EMS rekent dan met de marktprijs min terugleverkosten. Heeft je contract een vaste "
        "terugleververgoeding? Kies die in Instellingen.",
    )


def switched_text() -> tuple[str, str]:
    return (
        "EMS rekent nu zonder saldering",
        "Sinds 1 januari levert teruggeleverde stroom minder op. EMS gebruikt daarom de "
        "marktprijs min terugleverkosten. Krijg "
        "je een vaste vergoeding per kWh? Kies dan 'Vaste vergoeding' in Instellingen.",
    )


async def run_transition(
    *,
    today: date,
    settings_cache: dict[str, Any],
    settings_store: Any,
    state_store: Any,
    notifier: Any,
    audit_store: Any = None,
    now: datetime | None = None,
    on_settings_changed: Any = None,
) -> str | None:
    """One pass: notice before the date, switch on/after it. Returns what happened (for tests):
    ``"notice"`` / ``"switched"`` / None. Idempotent: the notice dedupes on its key, the switch
    only runs while the stored model is still ``net_metering``."""
    model = _model(settings_cache)
    if model != "net_metering":
        return None
    if not saldering_ended(today):
        if (SALDERING_END - today).days > NOTICE_DAYS or notifier is None:
            return None
        title, body = notice_text(today)
        row = await notifier.send(NOTICE_KEY, title, body, dedupe_key=f"{NOTICE_KEY}:2027")
        return "notice" if row is not None else None
    if settings_store is None:
        return None
    stamp = (now or datetime.now()).isoformat()
    from ems.feed_in import HISTORY, KEYS, remember
    from ems.settings import effective_settings
    from ems.storage.settings import SettingsConflict, SettingsStore

    patch = {EXPORT_MODEL_KEY: "spot_minus_tax", CONFIRMED_KEY: False}
    stored = (await settings_store.all() if isinstance(settings_store, SettingsStore)
              else settings_cache)
    previous = effective_settings(stored)
    if _model(previous) != "net_metering":
        return None
    patch[HISTORY] = remember(previous, patch, SALDERING_END)
    expected = {key: stored.get(key) for key in (*KEYS, HISTORY, CONFIRMED_KEY)}
    try:
        if isinstance(settings_store, SettingsStore):
            await settings_store.set_many(patch, expected=expected)
        else:
            await settings_store.set_many(patch)
    except SettingsConflict:
        return None
    if state_store is not None:
        await state_store.set_many({SWITCHED_AT_KEY: stamp, SWITCHED_FROM_KEY: "net_metering"})
    if on_settings_changed is not None:
        await on_settings_changed()
    if audit_store is not None:
        await audit_store.append(
            stamp, "config_change",
            "Saldering ended: export value switched from net metering to dynamic (spot minus tax)",
            {"keys": [EXPORT_MODEL_KEY], "event": "saldering_switch", "actor": "ems"},
        )
    if notifier is not None:
        title, body = switched_text()
        await notifier.send(SWITCHED_KEY, title, body, dedupe_key=f"{SWITCHED_KEY}:2027")
    _log.info("saldering ended: export model switched net_metering → spot_minus_tax")
    return "switched"
