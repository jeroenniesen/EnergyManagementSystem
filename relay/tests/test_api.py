from __future__ import annotations

from fastapi.testclient import TestClient

from ems_relay.api import public_app

from .conftest import MiniKey, run


def test_health_and_headers(service):
    r = TestClient(public_app(service)).get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in r.headers["content-security-policy"]


def test_enroll_over_http(service, mini_key):
    code, _ = run(service.create_invite())
    client = TestClient(public_app(service))
    r = client.post("/v1/enroll", json=mini_key.enroll_body(code))
    assert r.status_code == 201
    assert set(r.json()) == {"mini_id", "hostname", "relay"}
    again = client.post("/v1/enroll", json=MiniKey().enroll_body(code))
    assert again.status_code == 403 and again.json() == {"error": "enrollment_failed"}


def test_enroll_rejects_malformed_and_large(service):
    client = TestClient(public_app(service))
    assert client.post("/v1/enroll", content=b"[]").status_code == 400
    assert client.post("/v1/enroll", json={"invite": "x"}).status_code == 400
    big = {"invite": "x" * 5000, "public_key": "", "ts": 1, "nonce": "", "signature": ""}
    assert client.post("/v1/enroll", json=big).status_code == 400


def test_no_docs_or_plugin_on_public_app(service):
    client = TestClient(public_app(service))
    for path in ("/docs", "/openapi.json", "/redoc"):
        assert client.get(path).status_code == 404
    assert client.post("/frp/handler", json={}).status_code == 404  # frp is gone


def test_enroll_chunked_body_is_capped(service):
    def gen():
        for _ in range(10):
            yield b"x" * 1000

    r = TestClient(public_app(service)).post("/v1/enroll", content=gen())
    assert r.status_code == 400


def test_supplier_presets_are_public_and_match_ems(service):
    import json
    from pathlib import Path

    r = TestClient(public_app(service)).get("/v1/supplier-presets")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=3600"
    doc = r.json()
    assert doc["last_checked"] and doc["suppliers"]
    ems_copy = Path(__file__).resolve().parents[2] / "ems" / "presets" / "supplier_presets.json"
    if ems_copy.exists():  # monorepo checkout: the EMS fallback list must equal the relay list
        assert json.loads(ems_copy.read_text("utf-8")) == doc
