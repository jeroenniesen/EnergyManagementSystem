import httpx
import pytest

from ems.sources.indevolt import IndevoltClusterReader, IndevoltReadClient
from ems.sources.submeter import inspect


def test_read_only_submeter():
    def simulate(request):
        assert request.method == "GET"
        if request.url.path == "/api":
            return httpx.Response(200, json={"product_type": "HWE-KWH3", "serial": "test-serial"})
        assert request.url.path == "/api/v1/data"
        return httpx.Response(200, json={"active_power_w": 0})

    transport = httpx.MockTransport(simulate)
    key, _, watts = inspect("192.168.0.4", transport=transport)
    assert key.startswith("device:homewizard:") and "test-serial" not in key and watts == 0
    for target in ("localhost", "127.0.0.1", "1.1.1.1", "192.168.0.4/path", None):
        with pytest.raises(ValueError):
            inspect(target, transport=transport)


def test_towers_do_not_infer_usable_capacity_or_reuse_stale_data():
    master = {
        "142": "5.4",
        "606": "1000",
        "6002": "0",
        "11009": "1800",
        "114": 2000,
        "11032": 2100,
        "6105": 10,
        "7120": 1000,
    }
    slave = {"142": 5.4, "606": 1001, "6002": 50}
    clients = [
        IndevoltReadClient("192.168.0." + str(i + 1), rpc_post=lambda keys, data=data: data)
        for i, data in enumerate((master, slave))
    ]
    reader = IndevoltClusterReader(clients)
    result = reader.read_installation()
    assert result["total_kwh"] == 10.8
    first, second = result["towers"]
    assert first["ac_limit_w"] == 1800 and first["backup_soc"] == 10 and first["meter_connected"]
    assert first["charge_w"] == 2000 and first["output_w"] == 2100 and first["soc_pct"] == 0
    assert second["meter_connected"] is None
    for invalid in ("nan", True, "5400", 0, None):
        slave["142"] = invalid
        assert reader.read_installation()["total_kwh"] is None
    slave.clear()
    assert reader.read_installation()["total_kwh"] is None
    assert IndevoltClusterReader([clients[0]]).read_installation()["total_kwh"] is None
    master["606"] = 1002
    assert IndevoltClusterReader([clients[0]]).read_installation()["total_kwh"] == 5.4


def test_charger_discovery_is_opt_in(monkeypatch):
    import asyncio

    from ems import discovery

    async def open_port(ip, port):
        return ip.endswith(".1") and port == 80

    async def not_hw(ip, port):
        return None

    async def charger(ip):
        return discovery.FoundDevice("charger", ip, "Peblar", "REST API")

    monkeypatch.setattr(discovery, "_charger", charger)

    def run(house):
        return asyncio.run(
            discovery.discover(["192.168.10.0/30"], house=house, port_open=open_port, probe=not_hw)
        )["devices"]

    assert run(False) == []
    assert run(True)[0]["kind"] == "charger"
