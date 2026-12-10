from __future__ import annotations

from ems_relay import container
from ems_relay.nginx_map import render

HOST = "relay.example.test"


def test_children_never_get_relay_settings(monkeypatch):
    monkeypatch.setenv("RELAY_STORE", "azure-tables:https://x")
    monkeypatch.setenv("RELAY_HOSTNAME", HOST)
    env = container._child_env()
    assert "RELAY_STORE" not in env
    assert env["RELAY_HOSTNAME"] == HOST


def test_nginx_map_is_fixed():
    lines = [line for line in render(HOST, "home.example.test").splitlines()
             if not line.startswith("#")]
    assert lines == [f"{HOST} relay;", "*.home.example.test minis;"]


def test_nginx_routes_minis_to_the_sni_listener():
    from pathlib import Path

    conf = (Path(container.__file__).parents[1] / "container" / "nginx.conf").read_text()
    assert "upstream minis { server 127.0.0.1:8445; }" in conf
    assert "frps" not in conf and "8446" not in conf
