"""Read-only setup checklist for onboarding (#290): plain Dutch items + layered readiness.

Pure — callers gather facts (freshness, probes, price source kind) and pass them in. Uses
``ems.readiness.compute_readiness`` for watch vs control layers; does not touch settings or control.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ems.readiness import Readiness, compute_readiness

# A forecast older than this never produces a "tomorrow" number in the wizard (#294).
FORECAST_MAX_AGE = timedelta(hours=24)
# Steps that must be green for the setup to count as complete (#295). EV is optional; capability and
# grid fuse only matter for live control, which the wizard never switches on.
REQUIRED_FOR_COMPLETE: tuple[str, ...] = ("battery", "p1", "prices", "forecast")

# Internal status keys → exact homeowner-facing words (issue #290).
_STATUS_LABEL = {
    "werkt": "Werkt",
    "ontbreekt": "Ontbreekt",
    "optioneel": "Optioneel",
    "nodig_om_te_sturen": "Nodig om te sturen",
}


@dataclass(frozen=True)
class SetupChecklistItem:
    key: str
    sentence: str
    status: str  # werkt | ontbreekt | optioneel | nodig_om_te_sturen
    button_label: str
    settings_section: str
    blocks_watch: bool
    optional: bool = False

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "sentence": self.sentence,
            "status": _STATUS_LABEL[self.status],
            "button_label": self.button_label,
            "settings_section": self.settings_section,
            "optional": self.optional,
        }


@dataclass(frozen=True)
class SetupChecklist:
    steps_remaining: int
    watch_ready: bool
    headline: str
    readiness: Readiness
    items: tuple[SetupChecklistItem, ...]
    complete: bool = False
    first_open_step: str | None = None
    forecast_tomorrow_kwh: float | None = None

    def to_dict(self) -> dict:
        return {
            "steps_remaining": self.steps_remaining,
            "watch_ready": self.watch_ready,
            "complete": self.complete,
            "first_open_step": self.first_open_step,
            "forecast_tomorrow_kwh": self.forecast_tomorrow_kwh,
            "headline": self.headline,
            "readiness": self.readiness.to_dict(),
            "items": [i.to_dict() for i in self.items],
        }


def build_setup_checklist(
    *,
    store_ok: bool,
    sensing_ok: bool,
    plan_ok: bool,
    data_quality: str,
    plan_valid: bool,
    operational: bool,
    capability_ok: bool,
    freshness: dict[str, str] | None,
    battery_ok: bool,
    battery_present: bool,
    p1_paired: bool,
    soc_ready: bool,
    prices_live: bool,
    forecast_ok: bool,
    grid_fuse_unset: bool,
    location_set: bool = True,
    forecast_tomorrow_kwh: float | None = None,
    ev_ok: bool = False,
) -> SetupChecklist:
    """Assemble homeowner checklist items and derive steps until EMS can watch (sensing_ready)."""
    readiness = compute_readiness(
        store_ok=store_ok,
        sensing_ok=sensing_ok,
        plan_ok=plan_ok,
        data_quality=data_quality,
        plan_valid=plan_valid,
        operational=operational,
        capability_ok=capability_ok,
    )
    fresh = freshness or {}
    grid_fresh = fresh.get("grid") == "fresh"

    if battery_ok and soc_ready:
        battery_status = "werkt"
    else:
        battery_status = "ontbreekt"

    if grid_fresh and p1_paired:
        p1_status = "werkt"
    else:
        p1_status = "ontbreekt"

    prices_status = "werkt" if prices_live else "ontbreekt"
    # #294: the step is done once the home's location is saved; the forecast itself can take up to
    # an hour to arrive, which the wizard says in words rather than marking the step red.
    if not location_set:
        forecast_status = "ontbreekt"
    else:
        forecast_status = "werkt"
    ev_status = "werkt" if ev_ok else "optioneel"
    capability_status = "werkt" if capability_ok else "nodig_om_te_sturen"
    fuse_status = "nodig_om_te_sturen" if grid_fuse_unset else "werkt"

    items = (
        SetupChecklistItem(
            key="battery",
            sentence="EMS ziet je batterij en weet hoe vol ze is.",
            status=battery_status,
            button_label="Batterij instellen",
            settings_section="battery",
            blocks_watch=True,
        ),
        SetupChecklistItem(
            key="p1",
            sentence="De stroommeter op je meterkast stuurt actuele metingen door.",
            status=p1_status,
            button_label="Meter instellen",
            settings_section="meters",
            blocks_watch=True,
        ),
        SetupChecklistItem(
            key="prices",
            sentence="Je dynamische stroomprijzen komen binnen van Tibber.",
            status=prices_status,
            button_label="Prijzen instellen",
            settings_section="prices",
            blocks_watch=False,
        ),
        SetupChecklistItem(
            key="forecast",
            sentence="Je locatie staat goed, zodat EMS je zonne-opbrengst kan voorspellen.",
            status=forecast_status,
            button_label="Locatie instellen",
            settings_section="site",
            blocks_watch=False,
        ),
        SetupChecklistItem(
            key="ev",
            sentence="De laadpaal van je elektrische auto wordt apart gemeten.",
            status=ev_status,
            button_label="Auto instellen",
            settings_section="meters",
            blocks_watch=False,
            optional=True,
        ),
        SetupChecklistItem(
            key="capability",
            sentence="EMS heeft de grenzen van je batterij bevestigd.",
            status=capability_status,
            button_label="Batterij controleren",
            settings_section="battery",
            blocks_watch=False,
        ),
        SetupChecklistItem(
            key="grid_fuse",
            sentence="Je hoofdzekering staat in EMS, zodat laden veilig blijft.",
            status=fuse_status,
            button_label="Zekering bevestigen",
            settings_section="control",
            blocks_watch=False,
        ),
    )

    steps_remaining = sum(
        1 for i in items if i.status == "ontbreekt" and i.blocks_watch
    )
    watch_ready = readiness.sensing_ready
    if watch_ready:
        headline = "EMS kan meekijken"
    elif steps_remaining == 1:
        headline = "Nog 1 stap tot EMS kan meekijken"
    else:
        headline = f"Nog {steps_remaining} stappen tot EMS kan meekijken"

    by_key = {i.key: i for i in items}
    open_steps = [k for k in REQUIRED_FOR_COMPLETE if by_key[k].status != "werkt"]

    return SetupChecklist(
        steps_remaining=steps_remaining,
        watch_ready=watch_ready,
        headline=headline,
        readiness=readiness,
        items=items,
        complete=not open_steps,
        first_open_step=open_steps[0] if open_steps else None,
        forecast_tomorrow_kwh=forecast_tomorrow_kwh,
    )


def real_forecast_fetched_at(source: object | None) -> datetime | None:
    """When the forecast source last delivered a REAL forecast, else None.

    Demo curves (MockSolarForecastSource) and model fallbacks never count: the wizard may only
    show a number that came from a forecast provider (#294).
    """
    if source is None:
        return None
    label = str(getattr(source, "source_label", "") or "").lower()
    if not label or "fallback" in label or "model" in label:
        return None
    fetched = getattr(source, "_last_fetch_at", None)
    if fetched is None:
        cache = getattr(source, "_cache", None)
        if isinstance(cache, tuple) and cache:
            fetched = cache[0]
    return fetched if isinstance(fetched, datetime) else None


def tomorrow_forecast_kwh(
    slots: list,
    fetched_at: datetime | None,
    now: datetime,
    tz: ZoneInfo,
) -> float | None:
    """Expected (P50) solar kWh for tomorrow (local), or None when there is no recent real forecast.

    None when ``fetched_at`` is missing or older than 24 hours, or when the slots do not cover
    tomorrow at all. Rounded to one decimal.
    """
    if fetched_at is None or now - fetched_at > FORECAST_MAX_AGE:
        return None
    tomorrow = (now.astimezone(tz) + timedelta(days=1)).date()
    covered = [s for s in slots if s.start.astimezone(tz).date() == tomorrow]
    if not covered:
        return None
    kwh = sum(max(0.0, float(s.p50_w)) for s in covered) * 0.25 / 1000.0
    return round(kwh, 1)
