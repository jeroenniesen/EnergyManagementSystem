"""The tunnel: parsers, and the whole path with the Mini's real client (``ems/remote/tunnel.py``).

    client ──PROXY + TLS──► SNI listener ─┐
    Mini client ──control/data WS──► hub ◄┘ ──► fake Caddy (TLS or plain TCP)
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import importlib.util
import json
import secrets
import ssl
import struct
import sys
import tempfile
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from hypothesis import given, settings
from hypothesis import strategies as st
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from ems_relay import tunnel
from ems_relay.tunnel import (
    NEED_MORE,
    Limits,
    ParseError,
    TunnelHub,
    client_hello_sni,
    parse_proxy_v1,
)

from .conftest import MiniKey, run

ROOT = Path(__file__).resolve().parents[2]
ZONE = "home.example.test"


def load_client():
    path = ROOT / "ems" / "remote" / "tunnel.py"
    spec = importlib.util.spec_from_file_location("ems_tunnel_client", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ems_tunnel_client"] = mod
    spec.loader.exec_module(mod)
    return mod


client_mod = load_client()


def client_hello(sni: str | None) -> bytes:
    """The ClientHello bytes Python's TLS client sends for ``sni``."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    inc, out = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ctx.wrap_bio(inc, out, server_hostname=sni)
    with contextlib.suppress(ssl.SSLWantReadError):
        obj.do_handshake()
    return out.read()


def hello_with_extensions(ext: bytes) -> bytes:
    body = b"\x03\x03" + b"\x00" * 32 + b"\x00" + b"\x00\x02\x13\x01" + b"\x01\x00"
    body += struct.pack(">H", len(ext)) + ext
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack(">H", len(hs)) + hs


def sni_ext(*names: bytes) -> bytes:
    entries = b"".join(b"\x00" + struct.pack(">H", len(n)) + n for n in names)
    data = struct.pack(">H", len(entries)) + entries
    return b"\x00\x00" + struct.pack(">H", len(data)) + data


# --------------------------------------------------------------------------- parsers


def test_sni_from_a_real_client_hello():
    assert client_hello_sni(client_hello("abcdefghjkmn.home.example.test")) \
        == "abcdefghjkmn.home.example.test"
    assert client_hello_sni(client_hello(None)) is None


def test_sni_is_lowercased_and_prefixes_need_more():
    hello = hello_with_extensions(sni_ext(b"ABCdefghjkmn.Home.Example.Test"))
    assert client_hello_sni(hello) == "abcdefghjkmn.home.example.test"
    for cut in (0, 3, 5, 9, len(hello) - 1):
        assert client_hello_sni(hello[:cut]) is NEED_MORE


def test_hello_split_over_records():
    hello = client_hello("abcdefghjkmn.home.example.test")
    hs = hello[5:]
    records = b"".join(b"\x16\x03\x01" + struct.pack(">H", len(hs[i:i + 7])) + hs[i:i + 7]
                       for i in range(0, len(hs), 7))
    assert client_hello_sni(records) == "abcdefghjkmn.home.example.test"


@pytest.mark.parametrize("data", [
    b"GET / HTTP/1.1\r\n\r\n",                                  # not TLS
    b"\x17\x03\x03\x00\x05hello",                               # not a handshake record
    b"\x16\x03\x03\x00\x00",                                    # empty record
    b"\x16\x03\x03\x40\x01" + b"\x00" * 10,                     # record over 16 KiB
    b"\x16\x03\x01\x00\x04\x02\x00\x00\x00",                    # ServerHello, not ClientHello
    b"\x16\x03\x01\x00\x04\x01\x01\x00\x00",                    # hello over 16 KiB
    hello_with_extensions(sni_ext(b"a.example", b"b.example")),  # two names
    hello_with_extensions(sni_ext(b"a.example") + sni_ext(b"a.example")),  # duplicate ext
    hello_with_extensions(sni_ext(b"a/b.example")),             # not a hostname
    hello_with_extensions(sni_ext(b"")),
])
def test_malformed_hellos_are_refused(data):
    with pytest.raises(ParseError):
        client_hello_sni(data)


@settings(max_examples=500, deadline=None)
@given(st.binary(max_size=600))
def test_fuzz_never_raises_anything_else(data):
    try:
        result = client_hello_sni(data)
    except ParseError:
        return
    assert result is NEED_MORE or result is None or isinstance(result, str)


@settings(max_examples=200, deadline=None)
@given(st.lists(st.integers(min_value=1, max_value=60), min_size=1, max_size=40),
       st.binary(max_size=64))
def test_fuzz_fragmentation_and_trailing_junk(sizes, junk):
    hs = client_hello("abcdefghjkmn.home.example.test")[5:]
    out, i = b"", 0
    for n in sizes:
        if i >= len(hs):
            break
        out += b"\x16\x03\x01" + struct.pack(">H", len(hs[i:i + n])) + hs[i:i + n]
        i += n
    if i < len(hs):
        out += b"\x16\x03\x01" + struct.pack(">H", len(hs[i:])) + hs[i:]
    assert client_hello_sni(out + junk) == "abcdefghjkmn.home.example.test"


def test_proxy_header():
    assert parse_proxy_v1(b"PROXY TCP4 203.0.113.7 10.0.0.4 51000 8443\r\n") == "203.0.113.7"
    assert parse_proxy_v1(b"PROXY TCP6 2001:db8::1 2001:db8::2 51000 8443\r\n") == "2001:db8::1"
    assert parse_proxy_v1(b"PROXY UNKNOWN\r\n") == "?"
    for bad in (b"PROXY TCP4 203.0.113.7 10.0.0.4 1 2\n", b"PROXY TCP4 2001:db8::1 x 1 2\r\n",
                b"PROXY TCP4 nonsense 10.0.0.4 1 2\r\n", b"PROXY TCP4 " + b"1" * 120 + b"\r\n",
                b"GET / HTTP/1.1\r\n"):
        with pytest.raises(ParseError):
            parse_proxy_v1(bad)


def test_name_lookup_is_exact():
    class Svc:
        class cfg:  # noqa: N801
            mini_zone = ZONE

    hub = TunnelHub(Svc())
    assert hub.mini_for(f"abcdefghjkmn.{ZONE}") == "abcdefghjkmn"
    for name in (f"abcdefghjkmn.{ZONE}.", f"x.abcdefghjkmn.{ZONE}", f"abcdefghjkm.{ZONE}",
                 "abcdefghjkmn.home.example.test.evil", "relay.example.test", None, ""):
        assert hub.mini_for(name) is None


# --------------------------------------------------------------------------- end to end


def self_signed(hostname: str) -> tuple[ssl.SSLContext, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), False)
            .sign(key, hashes.SHA256()))
    tmp = Path(tempfile.mkdtemp())
    (tmp / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "k.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
    return ctx, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


class Env:
    """Relay (hub, WS server, SNI listener) plus a fake Caddy; the Mini client is optional."""

    def __init__(self, service, mini_key: MiniKey, limits: Limits | None = None,
                 backend: str = "tls"):
        self.service, self.key = service, mini_key
        self.limits = limits or Limits(wait_for_mini_s=3, linger_s=1, idle_s=30)
        self.backend_kind = backend
        self.states: list[tuple[str, str]] = []
        self.client_task: asyncio.Task | None = None
        self.backend_conns: list[asyncio.StreamWriter] = []

    async def __aenter__(self) -> Env:
        code, _ = await self.service.create_invite()
        b = self.key.enroll_body(code)
        out = await self.service.enroll(invite=b["invite"], public_key=b["public_key"],
                                        ts=b["ts"], nonce=b["nonce"], signature=b["signature"],
                                        client_ip="198.51.100.1")
        self.mini_id, self.hostname = out["mini_id"], out["hostname"]
        self.hub = TunnelHub(self.service, self.limits)
        self.service.hub = self.hub
        self.ws_server = await serve(self.hub.ws_handler, "127.0.0.1", 0,
                                     process_request=self.hub.process_request, compression=None,
                                     max_size=tunnel.MAX_FRAME, server_header=None)
        self.ws_port = self.ws_server.sockets[0].getsockname()[1]
        self.sni = await asyncio.start_server(self.hub.handle_client, "127.0.0.1", 0)
        self.sni_port = self.sni.sockets[0].getsockname()[1]
        if self.backend_kind == "tls":
            ctx, self.fingerprint = self_signed(self.hostname)
            self.backend = await asyncio.start_server(self._tls_backend, "127.0.0.1", 0,
                                                      ssl=ctx)
        else:
            self.backend = await asyncio.start_server(self._raw_backend, "127.0.0.1", 0)
        self.backend_port = self.backend.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        if self.client_task:
            self.client_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.client_task
        for w in self.backend_conns:
            w.transport.abort()
        for s in (self.sni, self.backend):
            s.close()
        self.ws_server.close()
        await self.ws_server.wait_closed()

    async def _tls_backend(self, reader, writer) -> None:
        self.backend_conns.append(writer)
        with contextlib.suppress(Exception):
            req = await reader.readuntil(b"\r\n\r\n")
            body = b"hello from " + req.split(b"\r\n")[0]
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode()
                         + b"\r\n\r\n" + body)
            await writer.drain()
            await reader.read()  # keep the connection until the client closes it
        writer.close()

    async def _raw_backend(self, reader, writer) -> None:
        """Reads until EOF, then answers with the byte count and SHA-256 of what it got."""
        self.backend_conns.append(writer)
        data = await reader.read(-1)
        if data.endswith(b"RESET"):
            writer.transport.abort()
            return
        writer.write(f"{len(data)} {hashlib.sha256(data).hexdigest()}".encode())
        await writer.drain()
        writer.close()

    def start_client(self, *, key=None, clock=time.time, **kw) -> None:
        self.client = client_mod.TunnelClient(
            url=f"ws://127.0.0.1:{self.ws_port}", mini_id=self.mini_id, key=key or self.key.key,
            target=("127.0.0.1", self.backend_port), ssl_context=None,
            on_state=lambda s, d: self.states.append((s, d)), clock=clock,
            min_backoff_s=0.05, max_backoff_s=0.2, **kw)
        self.client_task = asyncio.create_task(self.client.run())

    async def until(self, cond, within: float = 5.0) -> None:
        end = asyncio.get_running_loop().time() + within
        while not cond():
            assert asyncio.get_running_loop().time() < end, self.states
            await asyncio.sleep(0.02)

    async def connected(self) -> None:
        await self.until(lambda: self.mini_id in self.hub.controls)

    async def open_raw(self, sni: str | None = None, ip: str = "203.0.113.7"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.sni_port)
        writer.write(f"PROXY TCP4 {ip} 10.0.0.4 51000 8443\r\n".encode())
        return reader, writer

    async def tls_get(self, sni: str | None = None, ip: str = "203.0.113.7"):
        reader, writer = await self.open_raw(ip=ip)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        await writer.start_tls(ctx, server_hostname=sni or self.hostname)
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        writer.write(b"GET /x HTTP/1.1\r\nHost: mini\r\n\r\n")
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        length = int(head.split(b"Content-Length: ")[1].split(b"\r\n")[0])
        body = await reader.readexactly(length)
        return hashlib.sha256(der).hexdigest(), body, writer


def test_tls_passes_through_unopened(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            env.start_client()
            await env.connected()
            fp, body, w = await env.tls_get()
            assert fp == env.fingerprint  # the Mini's own certificate: the relay never had it
            assert body == b"hello from GET /x HTTP/1.1"
            w.close()
            assert ("connected", "") in env.states

    run(go())


def test_half_close_still_gets_the_whole_answer(service, mini_key):
    async def go():
        async with Env(service, mini_key, backend="raw") as env:
            env.start_client()
            await env.connected()
            reader, writer = await env.open_raw()
            payload = client_hello(env.hostname) + secrets.token_bytes(300_000)
            writer.write(payload)
            writer.write_eof()  # done sending; still reading
            answer = await asyncio.wait_for(reader.read(-1), 10)
            assert answer == f"{len(payload)} {hashlib.sha256(payload).hexdigest()}".encode()

    run(go())


def test_a_reset_at_the_mini_ends_the_client_connection(service, mini_key):
    async def go():
        async with Env(service, mini_key, backend="raw") as env:
            env.start_client()
            await env.connected()
            reader, writer = await env.open_raw()
            writer.write(client_hello(env.hostname) + b"RESET")
            writer.write_eof()
            with contextlib.suppress(ConnectionError):
                assert await asyncio.wait_for(reader.read(-1), 5) == b""

    run(go())


def test_unknown_and_offline_names_are_dropped(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            for sni in (env.hostname, f"zzzzzzzzzzzz.{ZONE}"):  # offline Mini; unknown Mini
                reader, writer = await env.open_raw()
                writer.write(client_hello(sni))
                assert await asyncio.wait_for(reader.read(-1), 5) == b""
            assert not env.hub.tickets

    run(go())


def test_revocation_closes_streams_and_the_mini_learns_it(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            env.start_client(revoked_recheck_s=0.1)
            await env.connected()
            _, _, w = await env.tls_get()
            await env.service.revoke_mini(env.mini_id)
            await env.until(lambda: not env.hub.tasks.get(env.mini_id))
            await env.until(lambda: any(s == "revoked" for s, _ in env.states))
            # It keeps checking (403 revoked now), and never gets back in.
            n = len(env.states)
            await env.until(lambda: len(env.states) > n + 2)
            assert env.mini_id not in env.hub.controls
            assert {s for s, _ in env.states[n:]} <= {"connecting", "revoked"}
            w.close()

    run(go())


def test_wrong_key_and_wrong_clock(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            env.start_client(key=MiniKey().key)
            await env.until(lambda: any(s == "error" for s, _ in env.states))
            assert any("401" in d for s, d in env.states if s == "error")
            env.client_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await env.client_task
            env.start_client(clock=lambda: time.time() + 3600)
            await env.until(lambda: any(s == "clock_wrong" for s, _ in env.states))
            assert env.mini_id not in env.hub.controls

    run(go())


def test_denials_reach_the_client_as_plain_http(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            url = f"ws://127.0.0.1:{env.ws_port}"
            with pytest.raises(InvalidStatus) as exc:
                async with connect(url + "/v1/tunnel/data", proxy=None,
                                   additional_headers={"Authorization": "EMS-Ticket nope"}):
                    pass
            assert exc.value.response.status_code == 401
            assert json.loads(exc.value.response.body) == {"error": "bad_ticket"}
            await env.service.revoke_mini(env.mini_id)
            with pytest.raises(InvalidStatus) as exc:
                async with connect(url + "/v1/tunnel", proxy=None, additional_headers={
                        "Authorization": mini_key.tunnel_auth(env.mini_id)}):
                    pass
            assert exc.value.response.status_code == 403
            assert json.loads(exc.value.response.body) == {"error": "revoked"}
            with pytest.raises(InvalidStatus) as exc:
                async with connect(url + "/elsewhere", proxy=None):
                    pass
            assert exc.value.response.status_code == 404

    run(go())


def test_a_new_control_connection_replaces_the_old(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            url = f"ws://127.0.0.1:{env.ws_port}/v1/tunnel"

            def auth():
                return {"Authorization": mini_key.tunnel_auth(env.mini_id)}

            async with connect(url, proxy=None, additional_headers=auth()) as first:
                await env.connected()
                old = env.hub.controls[env.mini_id].session
                env.hub.tickets["t" * 22] = tunnel.Parked(
                    env.mini_id, old, time.monotonic() + 5,
                    asyncio.get_running_loop().create_future())
                async with connect(url, proxy=None, additional_headers=auth()):
                    with pytest.raises(ConnectionClosed) as exc:
                        await asyncio.wait_for(first.recv(), 5)
                    assert exc.value.rcvd.code == tunnel.CLOSE_REPLACED
                    assert env.hub.controls[env.mini_id].session != old
                    assert not env.hub.tickets  # the old session's tickets are gone

    run(go())


def test_a_ticket_is_single_use(service, mini_key):
    async def go():
        async with Env(service, mini_key) as env:
            url = f"ws://127.0.0.1:{env.ws_port}"
            async with connect(url + "/v1/tunnel", proxy=None, additional_headers={
                    "Authorization": mini_key.tunnel_auth(env.mini_id)}) as control:
                await env.connected()
                reader, writer = await env.open_raw()
                writer.write(client_hello(env.hostname))
                ticket = json.loads(await asyncio.wait_for(control.recv(), 5))["ticket"]
                hdr = {"Authorization": f"EMS-Ticket {ticket}"}
                async with connect(url + "/v1/tunnel/data", proxy=None, additional_headers=hdr):
                    with pytest.raises(InvalidStatus) as exc:
                        async with connect(url + "/v1/tunnel/data", proxy=None,
                                           additional_headers=hdr):
                            pass
                    assert exc.value.response.status_code == 401
                writer.close()

    run(go())


def test_limits_per_client_ip(service, mini_key):
    async def go():
        limits = Limits(streams_per_ip_per_mini=2, wait_for_mini_s=3, linger_s=1, idle_s=30)
        async with Env(service, mini_key, limits=limits) as env:
            env.start_client()
            await env.connected()
            held = [await env.tls_get(ip="203.0.113.9") for _ in range(2)]
            with pytest.raises((asyncio.IncompleteReadError, ConnectionError, ssl.SSLError,
                                TimeoutError)):
                await env.tls_get(ip="203.0.113.9")
            fp, _, w = await env.tls_get(ip="203.0.113.10")  # another client still gets in
            assert fp == env.fingerprint
            for _, _, writer in [*held, (None, None, w)]:
                writer.close()

    run(go())


def test_bandwidth_bucket_delays_instead_of_buffering():
    async def go():
        clock = [0.0]
        b = tunnel.Bucket(rate=1000, burst=1000, clock=lambda: clock[0])
        await b.take(1000)
        task = asyncio.create_task(b.take(500))
        await asyncio.sleep(0.05)
        assert not task.done()
        clock[0] = 0.6
        await asyncio.wait_for(task, 2)

    run(go())
