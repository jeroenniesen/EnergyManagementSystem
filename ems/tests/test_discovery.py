"""LAN device discovery for onboarding — pure classification + sweep with injected I/O."""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from ems import discovery
from ems.discovery import (
    candidate_subnets,
    classify_homewizard,
    classify_indevolt,
    discover,
)
from ems.tests.test_setup_settings import _admin_headers, _app, _seed_admin


def test_candidate_subnets_private_only_hints_first_and_capped():
    nets = candidate_subnets(["192.168.1.20", "8.8.8.8"], ["10.0.5.7", "", "not-an-ip"])
    assert nets == ["10.0.5.0/24", "192.168.1.0/24"]
    assert candidate_subnets(["8.8.8.8", "100.64.0.1"]) == []
    many = candidate_subnets(["192.168.1.2", "192.168.2.2", "192.168.3.2"])
    assert len(many) == discovery.MAX_SUBNETS


def test_classify_homewizard_p1_and_kwh_and_ignores_others():
    p1 = classify_homewizard("192.168.1.10", {"product_type": "HWE-P1", "product_name": "P1 meter"})
    assert p1 is not None and p1.kind == "p1" and p1.brand == "HomeWizard"
    kwh = classify_homewizard("192.168.1.11", {"product_type": "HWE-KWH1"})
    assert kwh is not None and kwh.kind == "kwh"
    assert classify_homewizard("192.168.1.12", {"product_type": "HWE-SKT"}) is None
    assert classify_homewizard("192.168.1.13", None) is None


def test_classify_indevolt_needs_capacity_key():
    bat = classify_indevolt("192.168.1.50", {"142": 5.4, "606": 1000})
    assert bat is not None and bat.kind == "battery"
    assert bat.detail == "5.4 kWh · master"
    # The device returns the role as a string.
    assert "slave" in classify_indevolt("192.168.1.50", {"142": 5.4, "606": "1001"}).detail
    assert classify_indevolt("192.168.1.51", {"foo": 1}) is None
    assert classify_indevolt("192.168.1.52", ["142"]) is None


def test_discover_sweeps_and_sorts_battery_first():
    answers = {
        ("192.168.1.10", 80): {"product_type": "HWE-P1", "product_name": "P1 meter"},
        ("192.168.1.11", 80): {"product_type": "HWE-KWH1", "product_name": "kWh meter"},
        ("192.168.1.50", 8080): {"142": 5.4, "606": 1000},
        ("192.168.1.60", 80): {"hello": "router"},
    }
    probed: list[tuple[str, int]] = []

    async def port_open(ip, port):
        return (ip, port) in answers

    async def probe(ip, port):
        probed.append((ip, port))
        return answers[(ip, port)]

    result = asyncio.run(discover(["192.168.1.0/24"], port_open=port_open, probe=probe))
    kinds = [(d["kind"], d["ip"]) for d in result["devices"]]
    assert kinds == [("battery", "192.168.1.50"), ("p1", "192.168.1.10"), ("kwh", "192.168.1.11")]
    assert result["subnets"] == ["192.168.1.0/24"]
    # Only hosts with an open port get an HTTP probe.
    assert sorted(probed) == sorted(answers)


def test_discover_skips_public_networks():
    async def port_open(ip, port):  # pragma: no cover - must never be called
        raise AssertionError("probed a public address")

    result = asyncio.run(discover(["8.8.8.0/24"], port_open=port_open))
    assert result["devices"] == []


def test_discover_endpoint_admin_only_and_writes_nothing(tmp_path, monkeypatch):
    async def fake_discover(subnets, **_kw):
        return {"devices": [{"kind": "p1", "ip": "192.168.1.10", "brand": "HomeWizard",
                             "model": "P1 meter", "detail": ""}],
                "subnets": subnets, "duration_ms": 1}

    monkeypatch.setattr(discovery, "discover", fake_discover)
    monkeypatch.setattr(discovery, "local_ipv4_addresses", lambda: ["192.168.1.5"])
    app, db = _app(tmp_path)
    _seed_admin(db)
    with TestClient(app) as c:
        assert c.post("/api/setup/discover").status_code == 401
        h = _admin_headers(c)
        before = c.get("/api/settings", headers=h).json()["values"]
        r = c.post("/api/setup/discover", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["subnets"] == ["192.168.1.0/24"]
        assert body["devices"][0]["kind"] == "p1"
        assert c.get("/api/settings", headers=h).json()["values"] == before


def test_plugs_are_only_found_when_asked_for():
    from types import SimpleNamespace

    def browse(service):
        return {
            discovery.HW_MDNS_V1: [SimpleNamespace(
                ipv4="192.168.1.60", txt={"product_type": "HWE-SKT", "serial": "x"})],
            discovery.SHELLY_MDNS: [
                SimpleNamespace(ipv4="192.168.1.61", txt={"gen": "3", "app": "PlugSG3"}),
                SimpleNamespace(ipv4="192.168.1.62", txt={"gen": "1"})],
            # The address it announces itself is ignored: a token is sent there later.
            discovery.HA_MDNS: [
                SimpleNamespace(ipv4="192.168.1.70", port=8123,
                                txt={"internal_url": "http://elsewhere.example"}),
                SimpleNamespace(ipv4="192.168.1.71", port=8123,
                                txt={"internal_url": "https://home.example"}),
                SimpleNamespace(ipv4="8.8.8.8", port=8123, txt={})],
        }.get(service, [])

    assert asyncio.run(discover([], browse=browse))["devices"] == []
    found = asyncio.run(discover([], browse=browse, plugs=True))["devices"]
    assert [(d["kind"], d["brand"], d["ip"]) for d in found] == [
        ("plug", "HomeWizard", "192.168.1.60"), ("plug", "Shelly", "192.168.1.61"),
        ("ha", "Home Assistant", "192.168.1.70"), ("ha", "Home Assistant", "192.168.1.71")]
    assert [d["detail"] for d in found[-2:]] == [
        "http://192.168.1.70:8123", "https://192.168.1.71:8123"]
