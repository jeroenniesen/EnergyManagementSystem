"""PeblarRestReader against a fake transport only. No device, network or real credentials."""

import json

import httpx
import pytest

from ems.sources.charger import ChargerReader, Reading, State
from ems.sources.peblar import decode
from ems.sources.peblar_rest import PeblarRestReader

IP = "192.168.77.20"
TOKEN = "T0k3n!" + "x" * 57 + "~"  # synthetic, 64 visible ASCII characters
PATHS = ["health", "system", "evinterface", "meter"]


@pytest.fixture
def payloads():
    return {
        "health": {"ApiVersion": "1.0", "AccessMode": "ReadOnly"},
        "system": {
            "PhaseCount": 3,
            "FirmwareVersion": "test",
            "ActiveErrorCodes": [],
            "ActiveWarningCodes": [],
            "Force1PhaseAllowed": False,
        },
        "evinterface": {
            "CpState": "State C",
            "ChargeCurrentLimit": 16000,
            "ChargeCurrentLimitActual": 8000,
            "ChargeCurrentLimitSource": "Dynamic load balancing",
        },
        "meter": {
            "PowerTotal": 5520,
            "EnergySession": 1380,
            "EnergyTotal": 90000,
            "CurrentPhase1": 8000,
            "CurrentPhase2": 8000,
            "CurrentPhase3": 8000,
        },
    }


class Fake:
    """Serves payloads; ``fail`` maps an endpoint to a Response or an exception to raise."""

    def __init__(self, payloads, fail=None):
        self.payloads, self.fail, self.requests = payloads, fail or {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        name = request.url.path.rsplit("/", 1)[-1]
        outcome = self.fail.get(name)
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is not None:
            return outcome
        return httpx.Response(200, json=self.payloads[name])

    def reader(self) -> PeblarRestReader:
        return PeblarRestReader(IP, TOKEN, transport=httpx.MockTransport(self))


def test_four_read_only_gets_with_raw_token(payloads):
    fake = Fake(payloads)
    reader: ChargerReader = fake.reader()
    reading = reader.read()
    assert reading == decode(*payloads.values())
    assert reading.state == State.CHARGING and reading.access_mode == "ReadOnly"
    assert [str(r.url) for r in fake.requests] == [f"http://{IP}/api/wlac/v1/{p}" for p in PATHS]
    assert "Authorization" not in fake.requests[0].headers
    for r in fake.requests:
        assert r.method == "GET" and not r.content
    for r in fake.requests[1:]:
        assert r.headers["Authorization"] == TOKEN


@pytest.mark.parametrize(
    "health",
    [
        {"ApiVersion": "1.0", "AccessMode": "ReadWrite"},
        {"ApiVersion": "1.0", "AccessMode": "Unknown"},
        {"ApiVersion": "1.0"},
        {"ApiVersion": "2.0", "AccessMode": "ReadOnly"},
        {"ApiVersion": 1.0, "AccessMode": "ReadOnly"},
        ["ReadOnly"],
    ],
)
def test_unconfirmed_access_stops_after_health(payloads, health):
    payloads["health"] = health
    fake = Fake(payloads)
    assert fake.reader().read() == Reading(State.UNKNOWN)
    assert len(fake.requests) == 1


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize(
    ("status", "kwargs"),
    [
        (401, {}),
        (403, {}),
        (404, {}),
        (429, {"headers": {"Retry-After": "1"}}),
        (500, {}),
        (302, {"headers": {"Location": "http://203.0.113.9/steal"}}),
        (200, {"text": "not json"}),
        (200, {"text": " " * 65537 + "{}"}),
        (200, {"json": [1, 2]}),
    ],
)
def test_bad_endpoint_is_unknown_and_stops(payloads, index, status, kwargs):
    fake = Fake(payloads, {PATHS[index]: httpx.Response(status, **kwargs)})
    assert fake.reader().read() == Reading(State.UNKNOWN)
    assert len(fake.requests) == index + 1  # no redirect, retry or further endpoint


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize(
    "error", [httpx.ConnectError("x"), httpx.ConnectTimeout("x"), httpx.ReadTimeout("x")]
)
def test_unreachable_is_offline_without_retry(payloads, index, error):
    fake = Fake(payloads, {PATHS[index]: error})
    assert fake.reader().read() == Reading(State.OFFLINE)
    assert len(fake.requests) == index + 1


@pytest.mark.parametrize(
    ("part", "key", "value"),
    [
        ("system", "PhaseCount", 2),
        ("evinterface", "ChargeCurrentLimit", -1),
        ("meter", "PowerTotal", 0),
        ("meter", "EnergyTotal", 2**63),
        ("meter", "EnergySession", "1380"),
        ("meter", "CurrentPhase1", 1.5),
    ],
)
def test_invalid_samples_are_unknown(payloads, part, key, value):
    payloads[part][key] = value
    fake = Fake(payloads)
    assert fake.reader().read().state == State.UNKNOWN
    assert len(fake.requests) == 4


def test_payloads_are_not_modified(payloads):
    before = json.dumps(payloads, sort_keys=True)
    Fake(payloads).reader().read()
    assert json.dumps(payloads, sort_keys=True) == before


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "8.8.8.8",
        "169.254.1.1",
        "100.64.0.1",
        "172.32.0.1",
        "0.0.0.0",
        "localhost",
        "peblar.local",
        f"{IP}:80",
        f"{IP}/api",
        f"http://{IP}",
        f" {IP}",
        "192.168.077.020",
        "10.1",
        "::ffff:192.168.1.1",
        "",
        None,
    ],
)
def test_rejects_non_private_ipv4_literals(ip):
    with pytest.raises(ValueError) as exc:
        PeblarRestReader(ip, TOKEN)
    assert str(exc.value) == "Peblar address must be a private IPv4 literal"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


@pytest.mark.parametrize(
    "token",
    ["", "x" * 63, "x" * 65, "x" * 63 + " ", "x" * 63 + "\t", "x" * 63 + "é", None, b"x" * 64],
)
def test_rejects_malformed_tokens(token):
    with pytest.raises(ValueError) as exc:
        PeblarRestReader(IP, token)
    assert str(exc.value) == "Peblar token must be 64 visible ASCII characters"


def test_secrets_stay_out_of_repr_and_states(payloads):
    reader = Fake(payloads, {"system": httpx.ConnectError(f"{IP} {TOKEN}")}).reader()
    reading = reader.read()
    for text in (repr(reader), str(reader), repr(reading)):
        assert TOKEN not in text and IP not in text


def test_read_write_grant_requires_opt_in_and_never_issues_commands(payloads):
    payloads["health"]["AccessMode"] = "ReadWrite"
    fake = Fake(payloads)
    reader = PeblarRestReader(IP, TOKEN, transport=httpx.MockTransport(fake),
                              observe_read_write=True)
    assert reader.read().state == State.CHARGING
    assert not reader.needs_read_only
    assert len(fake.requests) == 4
    assert all(r.method == "GET" and not r.content for r in fake.requests)
    assert "Authorization" not in fake.requests[0].headers
    payloads["health"]["AccessMode"] = "unknown"
    assert reader.read().state == State.UNKNOWN
    assert len(fake.requests) == 5
