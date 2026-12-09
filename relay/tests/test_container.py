from __future__ import annotations

import datetime as dt

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ems_relay import container

HOST = "relay.example.test"


def _write_cert(base, issuer: str, days: int) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - dt.timedelta(days=100))
            .not_valid_after(now + dt.timedelta(days=days)).sign(key, hashes.SHA256()))
    d = base / "caddy" / "certificates" / issuer / HOST
    d.mkdir(parents=True)
    (d / f"{HOST}.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (d / f"{HOST}.key").write_bytes(b"key")


def test_issuer_dir_follows_config(monkeypatch):
    monkeypatch.delenv("RELAY_ACME_CA", raising=False)
    monkeypatch.setenv("RELAY_TLS_MODE", "acme")
    assert container._issuer_dir() == "acme-v02.api.letsencrypt.org-directory"
    monkeypatch.setenv("RELAY_ACME_CA", "https://acme-staging-v02.api.letsencrypt.org/directory")
    assert container._issuer_dir() == "acme-staging-v02.api.letsencrypt.org-directory"
    monkeypatch.setenv("RELAY_TLS_MODE", "internal")
    assert container._issuer_dir() == "local"


def test_staging_cert_is_not_used_in_production(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("RELAY_TLS_MODE", "acme")
    monkeypatch.delenv("RELAY_ACME_CA", raising=False)
    _write_cert(tmp_path, "acme-staging-v02.api.letsencrypt.org-directory", 30)
    assert container.caddy_cert(HOST) is None
    _write_cert(tmp_path, "acme-v02.api.letsencrypt.org-directory", 30)
    crt, _ = container.caddy_cert(HOST)
    assert crt.parent.parent.name == "acme-v02.api.letsencrypt.org-directory"


def test_expired_cert_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("RELAY_TLS_MODE", "internal")
    _write_cert(tmp_path, "local", -1)
    assert container.caddy_cert(HOST) is None


def test_children_never_get_relay_secrets(monkeypatch):
    monkeypatch.setenv("RELAY_FRP_TOKEN", "s" * 40)
    monkeypatch.setenv("RELAY_STORE", "azure-tables:https://x")
    monkeypatch.setenv("RELAY_HOSTNAME", HOST)
    env = container._child_env()
    assert "RELAY_FRP_TOKEN" not in env and "RELAY_STORE" not in env
    assert env["RELAY_HOSTNAME"] == HOST
