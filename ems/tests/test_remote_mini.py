"""Remote access on the Mini (#501): keys, relay client, binaries, supervisor, manager, routes.

No network and no real Caddy: the relay is an httpx mock transport, downloads are canned
archives, and the tunnel is a stand-in client (the real one is tested against the real relay in
``relay/tests/test_tunnel.py``).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import stat
import tarfile
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ems.remote import binaries as bins
from ems.remote.manager import RemoteError, RemoteManager
from ems.remote.relay_client import (
    RelayClient,
    RelayError,
    invite_hash,
    normalize_invite,
    signing_message,
    valid_invite,
)
from ems.remote.state import Enrolment, RemoteState, spki_sha256
from ems.remote.supervisor import (
    RemoteSupervisor,
    TunnelThread,
    _caddy_error,
    _clean,
    issuer_dir,
    render_caddyfile,
)
from ems.remote.tunnel import TunnelClient
from ems.web import authz
from ems.web.routes.remote import build_router

CODE = "ABCDEFGHJKMNPQRSTUVWXYZ234"
MINI = "abcdefghjkmn"
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"


def details(mini=MINI, **over):
    d = {"mini_id": mini, "hostname": f"{mini}.home.example.test",
         "relay": {"hostname": "relay.example.test"}}
    d.update(over)
    return d


def enrolment(**over) -> Enrolment:
    e = dict(mini_id=MINI, hostname=f"{MINI}.home.example.test",
             relay_hostname="relay.example.test",
             enrolled_at="2026-12-09T00:00:00+00:00", enabled=True)
    e.update(over)
    return Enrolment(**e)


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify(public_b64: str, sig: str, msg: bytes) -> None:
    Ed25519PublicKey.from_public_bytes(b64d(public_b64)).verify(b64d(sig), msg)


@pytest.fixture
def state(tmp_path) -> RemoteState:
    s = RemoteState(tmp_path)
    s.ensure_keys()
    return s


# state ---------------------------------------------------------------------------------------


def test_keys_are_private_and_never_replaced(tmp_path):
    s = RemoteState(tmp_path)
    s.ensure_keys()
    assert stat.S_IMODE(os.stat(s.dir).st_mode) == 0o700
    files = {p.name: p.read_bytes() for p in s.dir.iterdir()}
    assert set(files) == {"relay_ed25519.key", "tls.key", "tls_backup.key"}
    for p in s.dir.iterdir():
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    s.ensure_keys()
    assert {p.name: p.read_bytes() for p in s.dir.iterdir()} == files
    pins = s.pins()
    assert pins["primary"] != pins["backup"]
    assert len(base64.b64decode(pins["primary"])) == 32


def test_leaving_keeps_the_tls_keys_so_pins_survive_re_enrolment(state):
    state.save(enrolment())
    pins, relay_pub = state.pins(), state.relay_public_key()
    assert stat.S_IMODE(os.stat(state.dir / "state.json").st_mode) == 0o600
    state.forget()
    assert state.load() is None
    state.ensure_keys()
    assert state.pins() == pins
    assert state.relay_public_key() != relay_pub  # a new enrolment gets a new identity


def test_damaged_state_reads_as_not_enrolled_but_blocks_a_silent_re_enrolment(tmp_path):
    m, _, _ = manager(tmp_path)
    m.state.ensure_keys()
    (m.state.dir / "state.json").write_text("{not json")
    assert m.state.load() is None and m.state.damaged()
    assert m.status()["state_damaged"] is True
    with pytest.raises(RemoteError) as exc:
        asyncio.run(m.enroll(CODE))
    assert exc.value.code == "state_damaged"
    asyncio.run(m.leave())
    assert asyncio.run(m.enroll(CODE))["enrolled"]


# relay client --------------------------------------------------------------------------------


def test_invite_codes_are_normalised():
    assert normalize_invite("abcd-efgh jkmn\npqrs-tuvw-xyz2-34") == CODE
    assert valid_invite("abcd-efgh-jkmn-pqrs-tuvw-xyz2-34")
    assert not valid_invite(CODE[:-1] + "0")  # 0 is not in the alphabet
    assert invite_hash(CODE.lower()) == hashlib.sha256(CODE.encode()).hexdigest()


def client_with(handler) -> RelayClient:
    return RelayClient("relay.example.test", transport=httpx.MockTransport(handler))


def test_enrol_sends_a_signature_the_relay_can_verify(state):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content), url=str(request.url))
        return httpx.Response(201, json=details())

    out = asyncio.run(client_with(handler).enroll(
        "abcd-efgh-jkmn-pqrs-tuvw-xyz2-34", state.relay_key(), state.relay_public_key()))
    assert seen["url"] == "https://relay.example.test/v1/enroll"
    assert seen["invite"] == CODE and seen["public_key"] == state.relay_public_key()
    verify(seen["public_key"], seen["signature"],
           signing_message("enroll", "-", seen["ts"], seen["nonce"], invite_hash(CODE)))
    assert out == {"mini_id": MINI, "hostname": f"{MINI}.home.example.test",
                   "relay_hostname": "relay.example.test"}


@pytest.mark.parametrize(("status", "code"), [
    (403, "invalid_code"), (429, "rate_limited"), (503, "unavailable"), (500, "bad_response")])
def test_relay_errors_map_to_safe_codes(state, status, code):
    c = client_with(lambda r: httpx.Response(status, json={"detail": "x"}))
    with pytest.raises(RelayError) as exc:
        asyncio.run(c.enroll(CODE, state.relay_key(), state.relay_public_key()))
    assert exc.value.code == code


def test_unreachable_relay(state):
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(RelayError) as exc:
        asyncio.run(client_with(handler).enroll(CODE, state.relay_key(),
                                                state.relay_public_key()))
    assert exc.value.code == "unreachable"


def test_invalid_code_is_refused_before_any_request(state):
    def handler(request):
        raise AssertionError("no request expected")

    with pytest.raises(RelayError) as exc:
        asyncio.run(client_with(handler).enroll("nope", state.relay_key(),
                                                state.relay_public_key()))
    assert exc.value.code == "invalid_code"


@pytest.mark.parametrize("bad", [
    details(hostname="evil.example.test"),                       # not under the mini id
    details(mini="ABC"),                                         # not a mini id
    details(relay={"hostname": "relay example"}),                # not a host name
    details(relay={"hostname": 'relay.example.test"\nevil'}),
    {"mini_id": MINI},
])
def test_relay_answers_are_validated_before_use(state, bad):
    c = client_with(lambda r: httpx.Response(201, json=bad))
    with pytest.raises(RelayError) as exc:
        asyncio.run(c.enroll(CODE, state.relay_key(), state.relay_public_key()))
    assert exc.value.code == "bad_response"


def test_tls_trusts_only_the_lets_encrypt_roots():
    from ems.remote.relay_client import LE_ROOTS, tls_context

    pems = LE_ROOTS.read_text().count("BEGIN CERTIFICATE")
    assert pems == 2
    assert len(tls_context().get_ca_certs()) == 2


# binaries ------------------------------------------------------------------------------------


def archive(member: str, payload: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def test_binaries_are_verified_installed_and_reverified(tmp_path):
    data = archive("tool_x/tool", b"#!/bin/sh\necho tool\n")
    a = bins.Artifact("tool", "9.9", "https://example.test/tool.tgz",
                      "sha256:" + hashlib.sha256(data).hexdigest(), "tool_x/tool")
    calls = []
    b = bins.Binaries(tmp_path, fetch=lambda url: calls.append(url) or data)
    path = b.ensure(a)
    assert path.read_bytes() == b"#!/bin/sh\necho tool\n" and os.access(path, os.X_OK)
    b.ensure(a)
    assert len(calls) == 1  # verified copy reused
    path.write_bytes(b"tampered")
    assert b.ensure(a).read_bytes() == b"#!/bin/sh\necho tool\n"
    assert len(calls) == 2


def test_checksum_mismatch_installs_nothing(tmp_path):
    data = archive("caddy", b"binary")
    a = bins.Artifact("caddy", "1", "u", "sha512:" + "0" * 128, "caddy")
    with pytest.raises(bins.VerificationError):
        bins.Binaries(tmp_path, fetch=lambda url: data).ensure(a)
    assert not (tmp_path / "remote" / "bin" / "caddy-1").exists()


def test_pinned_artifacts_for_this_platform():
    arts = bins.artifacts()
    assert set(arts) == {"caddy"}  # no third-party tunnel binary
    assert arts["caddy"].digest.startswith("sha512:") and len(arts["caddy"].digest) == 7 + 128
    assert f"v{bins.CADDY_VERSION}/" in arts["caddy"].url


# caddy config --------------------------------------------------------------------------------


def test_caddyfile_is_loopback_tls_alpn_only_and_reuses_the_key(tmp_path):
    conf = render_caddyfile(hostname="h.example.test", caddy_port=18444, remote_port=8081,
                            storage=tmp_path, acme_ca=STAGING)
    for line in ("admin off", "bind 127.0.0.1", "disable_http_challenge", "reuse_private_keys",
                 "reverse_proxy 127.0.0.1:8081", f"dir {STAGING}", "h.example.test:18444 {"):
        assert line in conf
    assert "email" not in conf
    assert f'storage file_system "{tmp_path}"' in conf
    with pytest.raises(ValueError):
        render_caddyfile(hostname="h", caddy_port=1, remote_port=2, storage=Path('/a"b'),
                         acme_ca=STAGING)


def test_tls_key_is_pre_seeded_for_caddy_and_never_overwritten(tmp_path, state):
    e = enrolment()
    sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081, acme_ca=STAGING)
    sup._prepare_caddy(e)
    key = (tmp_path / "remote" / "caddy" / "certificates" /
           "acme-staging-v02.api.letsencrypt.org-directory" / e.hostname / f"{e.hostname}.key")
    assert key.read_text() == state.tls_key_path().read_text()
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    key.write_text("renewed by caddy")
    sup._prepare_caddy(e)
    assert key.read_text() == "renewed by caddy"
    assert issuer_dir("https://acme-v02.api.letsencrypt.org/directory") == \
        "acme-v02.api.letsencrypt.org-directory"


def test_certificate_status_compares_with_the_pin(tmp_path, state):
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID

    e = enrolment()
    sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081, acme_ca=STAGING)
    key = serialization.load_pem_private_key(state.tls_key_path().read_bytes(), None)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, e.hostname)])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1).not_valid_before(now)
            .not_valid_after(now + dt.timedelta(days=90)).sign(key, hashes.SHA256()))
    path = sup.cert_path(e.hostname)
    path.parent.mkdir(parents=True)
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    assert sup.certificate(e.hostname)["spki_sha256"] == spki_sha256(key)


def test_caddy_error_lines():
    assert _caddy_error('{"level":"error","msg":"could not get certificate","error":"HTTP 400"}') \
        == "could not get certificate: HTTP 400"
    assert _caddy_error('{"level":"info","msg":"fine"}') is None
    assert _caddy_error("not json") is None


# the tunnel thread, with a stand-in client ---------------------------------------------------


class FakeTunnel:
    """Stands in for ``TunnelClient``: reports states, then does what ``behaviour`` says."""

    def __init__(self, on_state, behaviour="stay", states=("connecting", "connected")):
        self.on_state, self.behaviour, self.states = on_state, behaviour, states
        self.thread: int | None = None
        self.cancelled = threading.Event()

    async def run(self):
        self.thread = threading.get_ident()
        for st in self.states:
            self.on_state(st, "")
        if self.behaviour == "crash":
            raise RuntimeError("boom")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


def run_tunnel_loop(tmp_path, state, *, until, behaviour="stay", states=("connecting",
                    "connected"), timeout=10.0, factory=None, then=None, **kw):
    made: list[FakeTunnel] = []

    def make(e, on_state):
        made.append(FakeTunnel(on_state, behaviour, states))
        return made[-1]

    kw.setdefault("min_backoff_s", 0.05)
    kw.setdefault("tunnel_check_s", 0.02)
    sup = RemoteSupervisor(data_dir=tmp_path / "data", state=state, remote_port=8081,
                           tunnel_factory=factory or make, **kw)
    seen: list[str] = []  # every state the supervisor set, in order
    original = sup._set
    sup._set = lambda st, detail=None: seen.append(st) or original(st, detail)

    async def go():
        task = asyncio.create_task(sup._keep_tunnel(state.load()))
        sup._tasks = [task]
        deadline = asyncio.get_running_loop().time() + timeout
        while not until(sup, made):
            assert asyncio.get_running_loop().time() < deadline, sup.status
            await asyncio.sleep(0.02)
        if then is not None:
            await then(sup)
        thread = sup.tunnel
        await sup.stop()
        assert thread is None or not thread.alive()

    asyncio.run(go())
    return sup, made, seen


def test_the_tunnel_runs_in_its_own_thread_and_reports_its_state(tmp_path, state):
    state.save(enrolment())
    since = []

    async def check(sup):
        since.append(sup.status["connected_since"])

    sup, made, _ = run_tunnel_loop(tmp_path, state, then=check,
                                   until=lambda s, m: s.status["state"] == "connected")
    assert since[0] is not None
    assert len(made) == 1 and made[0].thread not in (None, threading.get_ident())
    assert made[0].cancelled.is_set()  # stop() cancelled the client inside its own loop
    assert sup.status["state"] == "off" and sup.status["connected_since"] is None


def test_revoked_and_clock_states_reach_the_status(tmp_path, state):
    state.save(enrolment())
    for st in ("revoked", "clock_wrong"):
        kept = []

        async def hold(sup, kept=kept):
            await asyncio.sleep(0.2)  # ten liveness checks of the supervisor
            kept.append(sup.status["state"])

        _, made, _ = run_tunnel_loop(tmp_path, state, states=("connecting", st), then=hold,
                                     until=lambda s, m, st=st: s.status["state"] == st)
        assert kept == [st] and len(made) == 1  # not overwritten, not restarted


def test_a_crashed_tunnel_thread_is_started_again_with_backoff(tmp_path, state):
    state.save(enrolment())
    sup, made, seen = run_tunnel_loop(tmp_path, state, behaviour="crash", states=(),
                                      until=lambda s, m: len(m) >= 3)
    assert seen[:4] == ["connecting", "error", "connecting", "error"]


def test_a_crash_reports_why(tmp_path, state):
    state.save(enrolment())
    sup, _, _ = run_tunnel_loop(
        tmp_path, state, behaviour="crash", states=(), min_backoff_s=30,
        until=lambda s, m: s.status["detail"] == "tunnel stopped: RuntimeError")


def test_the_real_tunnel_is_set_up_for_the_relay_and_caddy(tmp_path, state):
    sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081, caddy_port=18444)
    t = sup._default_tunnel(enrolment(), lambda st, detail: None)
    assert isinstance(t, TunnelClient)
    assert t.url == "wss://relay.example.test" and t.mini_id == MINI
    assert t.target == ("127.0.0.1", 18444) and t.dial is None
    assert len(t.ssl_context.get_ca_certs()) == 2  # Let's Encrypt roots only


def test_a_tunnel_that_cannot_be_created_is_retried(tmp_path, state):
    state.save(enrolment())
    calls = []

    def broken(e, on_state):
        calls.append(1)
        raise OSError("key unreadable")

    sup, _, seen = run_tunnel_loop(tmp_path, state, factory=broken,
                                   until=lambda s, m: len(calls) >= 3)
    assert seen[:2] == ["connecting", "error"]


def test_stopping_before_the_thread_runs_never_starts_the_client():
    ran = []

    class Client:
        async def run(self):
            ran.append(1)

    async def go():
        t = TunnelThread(Client())
        await t.stop()  # before start(): nothing to join
        t.start()
        await asyncio.to_thread(t._thread.join, 5)
        assert not t.alive()

    asyncio.run(go())
    assert ran == []


def test_a_late_report_from_the_tunnel_does_not_overwrite_off(tmp_path, state):
    state.save(enrolment())
    reports = []

    def make(e, on_state):
        reports.append(on_state)
        return FakeTunnel(on_state)

    async def go():
        sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081,
                               tunnel_factory=make, tunnel_check_s=0.02)
        sup._tasks = [asyncio.create_task(sup._keep_tunnel(state.load()))]
        while not reports:
            await asyncio.sleep(0.01)
        await sup.stop()
        reports[0]("connected", "")  # e.g. a report that raced the join
        await asyncio.sleep(0.05)
        assert sup.status["state"] == "off"

    asyncio.run(go())


def test_status_details_from_the_relay_are_printable_and_short():
    assert _clean("relay refused (401 bad_signature)") == "relay refused (401 bad_signature)"
    assert _clean("a\x1b[31mb\nc" + "x" * 500) == "a?[31mb?c" + "x" * 191
    assert _clean("") is None


def test_the_frp_versions_leftovers_are_removed(tmp_path, state):
    root = tmp_path / "remote"
    (root / "bin").mkdir(parents=True)
    (root / "frpc.toml").write_text("auth.token = secret")
    (root / "bin" / "frpc-0.72.0").write_text("x")
    (root / "bin" / "frpc-0.72.0.sha256").write_text("x")
    (root / "bin" / "caddy-2.11.9").write_text("x")
    RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081)._reap_stale()
    assert sorted(p.name for p in root.rglob("*")) == ["bin", "caddy-2.11.9"]


def test_an_enrolment_from_the_frp_version_still_loads(state):
    old = {"mini_id": MINI, "hostname": f"{MINI}.home.example.test",
           "relay_hostname": "relay.example.test", "frp_port": 7000, "frp_token": "t" * 44,
           "enrolled_at": "2026-12-09T00:00:00+00:00", "enabled": True}
    (state.dir / "state.json").write_text(json.dumps(old))
    e = state.load()
    assert e is not None and e.enabled and not state.damaged()
    state.save(e)
    assert "frp" not in (state.dir / "state.json").read_text()


def test_caddy_that_ignores_sigterm_is_killed(tmp_path, state):
    state.save(enrolment())
    pid_file = tmp_path / "pid"
    fake = tmp_path / "caddy"
    fake.write_text(f"#!/bin/sh\necho $$ > \"{pid_file}\"\ntrap '' TERM\nexec sleep 30\n")
    fake.chmod(0o755)
    sup = RemoteSupervisor(data_dir=tmp_path / "data", state=state, remote_port=8081,
                           term_grace_s=0.2)

    async def go():
        sup._tasks = [asyncio.create_task(sup._keep_caddy(fake, state.load()))]
        for _ in range(250):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            await asyncio.sleep(0.02)
        await sup.stop()

    asyncio.run(go())
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_a_leftover_process_of_ours_is_stopped(tmp_path, state, monkeypatch):
    import subprocess

    import ems.remote.supervisor as supervisor

    # A real child, but no fake binary under our bin dir: macOS kills a copied system binary
    # (code signing) and a multi-call coreutils (uutils) refuses an unknown argv[0].
    proc = subprocess.Popen(["sleep", "30"])
    monkeypatch.setattr(supervisor, "_is_ours", lambda pid, bin_dir: pid == proc.pid)
    (tmp_path / "remote").mkdir()
    (tmp_path / "remote" / "caddy.pid").write_text(str(proc.pid))
    sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081)
    sup._reap_stale()
    assert proc.wait(timeout=5) == -15


def test_ownership_is_read_from_the_process_command_line(tmp_path):
    import shutil
    import subprocess

    from ems.remote.supervisor import _is_ours

    sleep = Path(shutil.which("sleep"))
    proc = subprocess.Popen([str(sleep), "30"])
    try:
        assert _is_ours(proc.pid, sleep.parent)
        assert not _is_ours(proc.pid, tmp_path / "remote" / "bin")
    finally:
        proc.kill()
        proc.wait()


def test_stale_processes_are_only_reaped_when_they_are_ours(tmp_path, state, monkeypatch):
    killed = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append(pid))
    sup = RemoteSupervisor(data_dir=tmp_path, state=state, remote_port=8081)
    (tmp_path / "remote").mkdir()
    (tmp_path / "remote" / "caddy.pid").write_text(str(os.getpid()))  # pytest: not ours
    sup._reap_stale()
    assert killed == []
    assert not (tmp_path / "remote" / "caddy.pid").exists()
    (tmp_path / "remote" / "caddy.pid").write_text("garbage")
    sup._reap_stale()
    assert killed == []


# manager -------------------------------------------------------------------------------------


class FakeSupervisor:
    def __init__(self):
        self.started = self.stopped = False
        self.status = {"state": "connected", "detail": None}

    def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    def certificate(self, hostname):
        return None


class FakeRelay:
    def __init__(self, error=None):
        self.error = error

    async def enroll(self, code, key, public_key):
        if self.error:
            raise RelayError(self.error)
        return {"mini_id": MINI, "hostname": f"{MINI}.home.example.test",
                "relay_hostname": "relay.example.test"}


def manager(tmp_path, relay=None):
    sups = []
    app_state = SimpleNamespace(remote_enabled=False)

    def factory():
        sups.append(FakeSupervisor())
        return sups[-1]

    m = RemoteManager(app_state, tmp_path, 8081, client=relay or FakeRelay(),
                      supervisor_factory=factory)
    return m, app_state, sups


def test_enrol_then_switch_on_and_off(tmp_path):
    m, app_state, sups = manager(tmp_path)
    st = asyncio.run(m.enroll(CODE))
    assert st["enrolled"] and not st["enabled"] and st["url"] == f"https://{MINI}.home.example.test"
    assert not app_state.remote_enabled and sups == []

    st = asyncio.run(m.set_enabled(True))
    assert st["enabled"] and app_state.remote_enabled and sups[0].started

    st = asyncio.run(m.set_enabled(False))
    assert not st["enabled"] and not app_state.remote_enabled and sups[0].stopped


def test_enrol_twice_and_errors(tmp_path):
    m, _, _ = manager(tmp_path, FakeRelay("invalid_code"))
    with pytest.raises(RemoteError) as exc:
        asyncio.run(m.enroll(CODE))
    assert exc.value.code == "invalid_code"
    assert m.state.load() is None

    m, _, _ = manager(tmp_path)
    asyncio.run(m.enroll(CODE))
    with pytest.raises(RemoteError) as exc:
        asyncio.run(m.enroll(CODE))
    assert exc.value.code == "already_enrolled"


def test_switching_on_needs_an_enrolment(tmp_path):
    m, app_state, _ = manager(tmp_path)
    with pytest.raises(RemoteError) as exc:
        asyncio.run(m.set_enabled(True))
    assert exc.value.code == "not_enrolled" and not app_state.remote_enabled


def test_boot_resumes_only_when_switched_on(tmp_path):
    m, app_state, sups = manager(tmp_path)
    asyncio.run(m.enroll(CODE))
    asyncio.run(m.start())
    assert not app_state.remote_enabled and sups == []

    asyncio.run(m.set_enabled(True))
    m2, app_state2, sups2 = manager(tmp_path)
    asyncio.run(m2.start())
    assert app_state2.remote_enabled and sups2[0].started


def test_leave_closes_the_gate_and_forgets(tmp_path):
    m, app_state, sups = manager(tmp_path)
    asyncio.run(m.enroll(CODE))
    asyncio.run(m.set_enabled(True))
    st = asyncio.run(m.leave())
    assert st == {"enrolled": False, "enabled": False, "relay": m.relay_hostname}
    assert not app_state.remote_enabled and sups[0].stopped


# routes + authorisation ----------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/remote"), ("POST", "/api/remote/enroll"), ("POST", "/api/remote/enabled"),
    ("DELETE", "/api/remote")])
def test_remote_routes_are_admin_and_interactive_session_only(method, path):
    assert authz.required_tier(path, method) == authz.Tier.ADMIN
    assert authz.requires_session(path)


def test_remote_routes_are_never_reachable_through_the_relay():
    from ems.remote.gate import REMOTE_READ_PATHS

    assert not any(p.startswith("/api/remote") for p in REMOTE_READ_PATHS)


@pytest.fixture
def api(tmp_path):
    m, app_state, sups = manager(tmp_path)
    app = FastAPI()
    app.include_router(build_router(None))
    app.state.remote_manager = m
    return TestClient(app), m


def test_routes(api):
    c, m = api
    assert c.get("/api/remote").json()["enrolled"] is False
    assert c.post("/api/remote/enroll", json={"code": 5}).status_code == 400
    assert c.post("/api/remote/enroll", json={"code": "x" * 65}).status_code == 400
    assert c.post("/api/remote/enabled", json={"enabled": True}).status_code == 409
    r = c.post("/api/remote/enroll", json={"code": CODE})
    assert r.status_code == 200 and r.json()["enrolled"]
    assert c.post("/api/remote/enroll", json={"code": CODE}).status_code == 409
    assert c.post("/api/remote/enabled", json={"enabled": "yes"}).status_code == 400
    assert c.post("/api/remote/enabled", json={"enabled": True}).json()["enabled"] is True
    assert c.delete("/api/remote").json()["enrolled"] is False


def test_routes_without_remote_support(tmp_path):
    app = FastAPI()
    app.include_router(build_router(None))
    app.state.remote_manager = None
    c = TestClient(app)
    assert c.get("/api/remote").status_code == 404
    assert c.post("/api/remote/enroll", json={"code": CODE}).status_code == 404


# the real app: middleware + wiring ------------------------------------------------------------


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _real_app(tmp_path, *, with_auth):
    from ems.authn import hash_password
    from ems.sources.mock import MockSource
    from ems.storage.auth import AuthStore
    from ems.storage.settings import SettingsStore
    from ems.web.api import create_app

    db = str(tmp_path / "ems.sqlite")
    tokens = {}
    kwargs = {"auth_store": AuthStore(db)} if with_auth else {"web_auth_token": "legacy"}
    if with_auth:
        async def seed():
            s = AuthStore(db)
            await s.init()
            uid = await s.create_user("admin", hash_password("pw12345678"), "admin")
            tokens["admin"] = await s.create_token(uid, "access", name="a", tier="admin")
            await s.close()

        asyncio.run(seed())
    app = create_app(MockSource(), dry_run=True, dev_mode="mock",
                     settings_store=SettingsStore(db),
                     override_store=SettingsStore(db, table="runtime_state"),
                     remote_port=_free_port(), remote_data_dir=str(tmp_path), **kwargs)
    return app, tokens


def test_legacy_installs_get_no_remote_routes(tmp_path):
    app, _ = _real_app(tmp_path, with_auth=False)
    assert app.state.remote_manager is None
    with TestClient(app) as c:
        assert c.post("/api/remote/enroll", json={"code": CODE}).status_code == 404
        assert c.post("/api/remote/enabled", json={"enabled": True}).status_code == 404


def test_remote_routes_need_an_admin_session(tmp_path):
    app, tokens = _real_app(tmp_path, with_auth=True)
    with TestClient(app) as c:
        assert c.get("/api/remote").status_code == 401
        admin_token = {"Authorization": f"Bearer {tokens['admin']}"}
        assert c.get("/api/remote", headers=admin_token).status_code == 403
        assert c.post("/api/remote/enabled", json={"enabled": True},
                      headers=admin_token).status_code == 403
        login = c.post("/api/auth/login", json={"username": "admin", "password": "pw12345678"})
        session = {"Authorization": f"Bearer {login.json()['token']}"}
        r = c.get("/api/remote", headers=session)
        assert r.status_code == 200 and r.json()["enrolled"] is False
        # and nothing of it through the relay's listener
        app.state.remote_enabled = True
        remote = TestClient(app.state.remote_app)
        assert remote.get("/api/remote", headers=session).status_code == 404
