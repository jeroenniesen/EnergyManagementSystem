"""Offline contract tests. Charger evidence must never imply authorization or battery SoC."""

import socket

import pytest

from ems.peblar_sim import Sample, Scenario, Simulator, main
from ems.sources.charger import ChargerReader, Reading, State
from ems.sources.peblar import decode


def test_observation_cannot_identify_the_reason_for_waiting():
    sim = Simulator()
    reader: ChargerReader = sim
    assert reader.read().state == State.UNPLUGGED
    for scenario in (Scenario.CONNECTED, Scenario.AWAITING_AUTH, Scenario.PAUSED, Scenario.FULL):
        sim.advance(Sample(scenario))
        assert reader.read().state == State.CONNECTED
        assert reader.read().power_w == 0
    sim.advance(Sample(Scenario.BLOCKED))
    assert reader.read().effective_ma == 0
    assert reader.read().limit_source == "OCPP smart charging"
    assert reader.read().state == State.CONNECTED
    sim.advance(Sample(Scenario.FAULT))
    assert reader.read().state == State.FAULT


@pytest.mark.parametrize(("phases", "car", "active"), [(3, 3, 3), (3, 1, 1), (1, 3, 1)])
def test_phase_limit_is_not_actual_power(phases, car, active):
    sim = Simulator(phases, car)
    sim.advance(Sample(Scenario.CHARGING, 900, available_a=8))
    r = sim.read()
    assert r.state == State.CHARGING
    assert r.phase_count == phases
    assert r.power_w == 1840 * active
    assert r.currents_ma == ((8000, 8000, 8000) if active == 3 else (8000, 0, 0))
    assert r.session_wh == 460 * active
    assert r.requested_ma == 16000 and r.effective_ma == 8000
    assert r.limit_source == "Dynamic load balancing"
    assert sim.read() == r
    sim.advance(Sample(Scenario.CHARGING, 0, available_a=25))
    assert sim.read().effective_ma == 16000


def test_session_and_lifetime_meters_across_gaps_and_replug():
    sim = Simulator()
    sim.advance(Sample(Scenario.CHARGING, 900))
    sim.advance(Sample(Scenario.PAUSED, 600))
    assert sim.read().session_wh == 2760
    sim.advance(Sample(Scenario.CHARGING, 900, online=False))
    assert sim.read() == Reading(State.OFFLINE)
    sim.advance(Sample(Scenario.FULL))
    assert sim.read().session_wh == 5520
    sim.advance(Sample(Scenario.UNPLUGGED))
    assert sim.read().session_wh == 5520
    sim.advance(Sample(Scenario.AWAITING_AUTH))
    assert sim.read().session_wh == 5520
    sim.advance(Sample(Scenario.CHARGING, 900))
    assert sim.read().session_wh == 2760
    assert sim.read().total_wh == 8280


def test_fractional_wh_are_not_lost():
    sim = Simulator()
    for _ in range(60):
        sim.advance(Sample(Scenario.CHARGING, 1))
    assert sim.read().session_wh == 184


@pytest.mark.parametrize(
    "sample",
    [
        Sample(Scenario.CHARGING, -1),
        Sample(Scenario.CHARGING, available_a=0),
        Sample(Scenario.PAUSED, available_a=-1),
        Sample(Scenario.CHARGING, True),
    ],
)
def test_bad_fixtures_do_not_change_state(sample):
    sim = Simulator()
    with pytest.raises(ValueError):
        sim.advance(sample)
    assert sim.read().state == State.UNPLUGGED


@pytest.fixture
def poll():
    return [
        {"ApiVersion": "1.0", "AccessMode": "ReadWrite"},
        {
            "PhaseCount": 3,
            "FirmwareVersion": "test",
            "ActiveErrorCodes": [],
            "ActiveWarningCodes": [11],
            "Force1PhaseAllowed": True,
        },
        {
            "CpState": "State C",
            "ChargeCurrentLimit": 16000,
            "ChargeCurrentLimitActual": 14000,
            "ChargeCurrentLimitSource": "Dynamic load balancing",
        },
        {
            "PowerTotal": 2800,
            "EnergySession": 2400,
            "EnergyTotal": 123400,
            "CurrentPhase1": 12500,
            "CurrentPhase2": 0,
            "CurrentPhase3": 0,
        },
    ]


def test_read_write_access_does_not_create_a_writer(poll):
    r = decode(*poll)
    assert r.access_mode == "ReadWrite" and r.state == State.CHARGING
    assert r.warnings == (11,)
    assert r.requested_ma > r.effective_ma > r.currents_ma[0]
    assert not hasattr(Simulator(), "apply")


@pytest.mark.parametrize(
    ("part", "key", "value"),
    [
        (0, "ApiVersion", "2.0"),
        (0, "AccessMode", "unknown"),
        (1, "PhaseCount", 4),
        (1, "ActiveErrorCodes", None),
        (2, "ChargeCurrentLimitActual", -1),
        (2, "CpState", "State A"),
        (2, "CpState", "unknown state"),
        (3, "PowerTotal", 0),
        (3, "EnergySession", True),
        (3, "CurrentPhase2", 1.5),
    ],
)
def test_invalid_or_inconsistent_samples_are_unknown(poll, part, key, value):
    poll[part][key] = value
    assert decode(*poll).state == State.UNKNOWN
    del poll[part][key]
    assert decode(*poll).state == State.UNKNOWN


def test_errors_take_precedence_over_power(poll):
    poll[1]["ActiveErrorCodes"] = [112]
    reading = decode(*poll)
    assert reading.state == State.FAULT
    assert reading.errors == (112,)


def test_cli_runs_without_network(monkeypatch, capsys):
    def no_socket(*args, **kwargs):
        pytest.fail("The simulator must never contact a device")

    monkeypatch.setattr(socket, "socket", no_socket)
    main()
    output = capsys.readouterr().out
    assert "offline" in output and "awaiting_auth" in output and "blocked" in output


@pytest.mark.parametrize("index", range(4))
def test_non_object_response_is_unavailable(poll, index):
    poll[index] = None
    assert decode(*poll) == Reading(State.UNKNOWN)


def test_control_pilot_and_meter_disagree(poll):
    poll[3]["CurrentPhase1"] = 0
    assert decode(*poll).state == State.UNKNOWN
    poll[2]["CpState"] = "State A"
    poll[3].update(PowerTotal=0, CurrentPhase1=2000)
    assert decode(*poll).state == State.UNKNOWN


@pytest.mark.parametrize("n", [True, 1.0, 0, 2, 4])
def test_unknown_phase_counts_are_not_simulated(n):
    with pytest.raises(ValueError):
        Simulator(phases=n)
    with pytest.raises(ValueError):
        Simulator(car_phases=n)


@pytest.mark.parametrize(
    "source",
    [
        "Dynamic load balancing",
        "Group load balancing",
        "High temperature",
        "OCPP smart charging",
        "Current limiter",
        "Installation limit",
        "Unknown",
    ],
)
def test_only_explicit_household_limit_can_be_projected(poll, source):
    poll[1]["ActiveWarningCodes"] = []
    poll[2]["ChargeCurrentLimitSource"] = source
    r = decode(*poll)
    assert r.household_limited is (source == "Dynamic load balancing")
    assert (
        r.home_limit({"house.charger_load_balancing": True}) == "confirmed"
    ) is r.household_limited
