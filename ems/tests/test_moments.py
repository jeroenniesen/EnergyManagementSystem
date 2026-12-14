"""Daily moments (dashboard redesign 2026-12-14): pick_moment rules and the /api/moment route."""
from datetime import datetime
from zoneinfo import ZoneInfo

from ems.moments import pick_moment

TZ = ZoneInfo("Europe/Amsterdam")
MORNING = datetime(2026, 6, 14, 7, 30, tzinfo=TZ)
EVENING = datetime(2026, 6, 14, 19, 0, tzinfo=TZ)
NIGHT_ON_SUN = {"has_data": True, "coverage": 1.0, "battery_to_home": 3.4, "grid_to_home": 0.1,
                "grid_to_battery": 0.0}
SUNNY_DAY = {"has_data": True, "coverage": 1.0, "solar_to_battery": 6.2, "grid_to_battery": 0.0}


def test_negative_price_wins_any_time():
    m = pick_moment(now_local=EVENING, current_price_eur_per_kwh=-0.031,
                    night=None, yesterday=None)
    assert m == {"kind": "negative_price", "price_eur_per_kwh": -0.031}


def test_zero_price_is_not_a_moment():
    assert pick_moment(now_local=EVENING, current_price_eur_per_kwh=0.0,
                       night=None, yesterday=None) is None


def test_slept_on_sun_in_the_morning():
    m = pick_moment(now_local=MORNING, current_price_eur_per_kwh=0.21,
                    night=NIGHT_ON_SUN, yesterday=SUNNY_DAY)
    assert m == {"kind": "slept_on_sun", "battery_kwh": 3.4}


def test_slept_on_sun_only_in_the_morning():
    assert pick_moment(now_local=EVENING, current_price_eur_per_kwh=0.21,
                       night=NIGHT_ON_SUN, yesterday=SUNNY_DAY) is None


def test_not_when_the_grid_filled_the_battery_or_ran_the_house():
    grid_filled = {**SUNNY_DAY, "grid_to_battery": 2.0}
    grid_night = {**NIGHT_ON_SUN, "grid_to_home": 1.2}
    trickle = {**NIGHT_ON_SUN, "battery_to_home": 0.4}
    cloudy = {**SUNNY_DAY, "solar_to_battery": 0.3}
    for night, day in ((NIGHT_ON_SUN, grid_filled), (grid_night, SUNNY_DAY),
                       (trickle, SUNNY_DAY), (NIGHT_ON_SUN, cloudy)):
        assert pick_moment(now_local=MORNING, current_price_eur_per_kwh=0.2,
                           night=night, yesterday=day) is None


def test_not_when_the_battery_was_grid_charged_overnight():
    night = {**NIGHT_ON_SUN, "grid_to_battery": 5.0}
    assert pick_moment(now_local=MORNING, current_price_eur_per_kwh=0.2,
                       night=night, yesterday=SUNNY_DAY) is None


def test_not_with_gaps_in_the_history():
    gappy = {**NIGHT_ON_SUN, "coverage": 0.4}
    assert pick_moment(now_local=MORNING, current_price_eur_per_kwh=0.2,
                       night=gappy, yesterday=SUNNY_DAY) is None


def test_not_before_the_night_window_has_ended():
    early = datetime(2026, 6, 14, 5, 30, tzinfo=TZ)
    assert pick_moment(now_local=early, current_price_eur_per_kwh=0.2,
                       night=NIGHT_ON_SUN, yesterday=SUNNY_DAY) is None


def test_a_price_that_rounds_to_zero_is_not_getting_paid():
    assert pick_moment(now_local=EVENING, current_price_eur_per_kwh=-0.004,
                       night=None, yesterday=None) is None


def test_no_data_is_never_a_moment():
    assert pick_moment(now_local=MORNING, current_price_eur_per_kwh=None,
                       night={"has_data": False}, yesterday=SUNNY_DAY) is None
    assert pick_moment(now_local=MORNING, current_price_eur_per_kwh=None,
                       night=None, yesterday=None) is None


def test_api_moment_route_answers():
    from fastapi.testclient import TestClient

    from ems.sources.mock import MockSource
    from ems.web.api import create_app

    with TestClient(create_app(MockSource(), dry_run=True, dev_mode="mock")) as client:
        resp = client.get("/api/moment")
    assert resp.status_code == 200
    body = resp.json()
    assert "moment" in body
    assert body["moment"] is None or body["moment"]["kind"] in {"negative_price", "slept_on_sun"}
