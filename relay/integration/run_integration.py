"""End-to-end test of the relay image with the Mini's real tunnel client and a fake Mini.

    cd relay && uv run python integration/run_integration.py --image ems-relay:dev

Proves, against the real container (nginx + Caddy + the relay app and its tunnel):
1. a Mini enrols with an invite code and its own Ed25519 key;
2. its tunnel client (``ems/remote/tunnel.py``) connects over wss on 443 through Caddy;
3. TLS passes through unopened: the client sees the **Mini's** certificate, which the relay never
   had, so the relay cannot decrypt the traffic;
4. another Mini's key cannot connect as this Mini; a second Mini gets only its own name;
5. an unknown name is dropped; the relay's own name serves /health over its own TLS;
6. revoking the Mini closes its tunnel and takes its name off the router, and the Mini is told.

Needs Docker. Downloads nothing: the tunnel client is plain Python.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ems_relay import crypto  # noqa: E402

RELAY = "relay.example.test"
ZONE = "home.example.test"
HTTPS_PORT = int(os.environ.get("RELAY_IT_HTTPS_PORT", "18443"))
NAME = "ems-relay-it"


def _load_tunnel_client():
    path = Path(__file__).resolve().parents[2] / "ems" / "remote" / "tunnel.py"
    spec = importlib.util.spec_from_file_location("ems_tunnel_client", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ems_tunnel_client"] = mod
    spec.loader.exec_module(mod)
    return mod


tunnel_client = _load_tunnel_client()

failures: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        failures.append(what)


def sh(*args: str, check_rc: bool = True) -> str:
    out = subprocess.run(args, capture_output=True, text=True)
    if check_rc and out.returncode != 0:
        raise RuntimeError(f"{args[:3]} failed: {out.stderr[-500:]}")
    return out.stdout


# --------------------------------------------------------------------------- tunnel


class MiniTunnel:
    """The Mini's real tunnel client, in a background thread with its own event loop."""

    def __init__(self, *, mini_id: str, key, ca: Path, local_port: int):
        self.states: list[tuple[str, str]] = []
        ctx = ssl.create_default_context(cafile=str(ca))
        self.client = tunnel_client.TunnelClient(
            url=f"wss://{RELAY}", mini_id=mini_id, key=key, target=("127.0.0.1", local_port),
            ssl_context=ctx, on_state=lambda st, d: self.states.append((st, d)),
            min_backoff_s=0.5, max_backoff_s=2, revoked_recheck_s=2,
            dial=("127.0.0.1", HTTPS_PORT))
        self.loop = asyncio.new_event_loop()
        self.task = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.task = self.loop.create_task(self.client.run())
        try:
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            pass

    def wait_for(self, state: str, timeout: float = 30) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if any(s == state for s, _ in self.states):
                return True
            time.sleep(0.2)
        return False

    def details(self) -> str:
        return "; ".join(f"{s}:{d}" for s, d in self.states[-5:])

    def stop(self) -> None:
        if self.task is not None:
            self.loop.call_soon_threadsafe(self.task.cancel)


# --------------------------------------------------------------------------- fake Mini


class FakeMini:
    """A TLS server with its own key — standing in for Caddy on the Mini."""

    def __init__(self, hostname: str):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
        now = dt.datetime.now(dt.UTC)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(minutes=5))
                .not_valid_after(now + dt.timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), False)
                .sign(key, hashes.SHA256()))
        self.fingerprint = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
        tmp = Path(tempfile.mkdtemp())
        (tmp / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (tmp / "k.pem").write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.hostname = hostname

        def serve() -> None:
            while True:
                conn, _ = self.sock.accept()
                try:
                    with ctx.wrap_socket(conn, server_side=True) as tls:
                        tls.recv(4096)
                        body = f"hello from mini {hostname}".encode()
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: "
                                    + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n"
                                    + body)
                except (OSError, ssl.SSLError):
                    pass

        threading.Thread(target=serve, daemon=True).start()


# --------------------------------------------------------------------------- client side


def tls_get(sni: str, path: str, ca: Path | None, method: str = "GET",
            body: bytes = b"") -> tuple[str, bytes, str]:
    """(peer cert SHA-256, response bytes, status line) over 127.0.0.1:HTTPS_PORT with SNI."""
    if ca is None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx = ssl.create_default_context(cafile=str(ca))
    with socket.create_connection(("127.0.0.1", HTTPS_PORT), timeout=10) as raw, \
            ctx.wrap_socket(raw, server_hostname=sni) as tls:
        fp = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
        req = (f"{method} {path} HTTP/1.1\r\nHost: {sni}\r\nConnection: close\r\n"
               f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n")
        tls.sendall(req.encode() + body)
        data = b""
        while chunk := tls.recv(65536):
            data += chunk
    return fp, data, data.split(b"\r\n", 1)[0].decode(errors="replace")


def enroll(code: str, ca: Path) -> tuple[dict, Ed25519PrivateKey]:
    key = Ed25519PrivateKey.generate()
    pub = crypto.b64url(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                      serialization.PublicFormat.Raw))
    ts, nonce = int(time.time()), secrets.token_urlsafe(16)
    sig = key.sign(crypto.signing_message("enroll", "-", ts, nonce, crypto.invite_hash(code)))
    body = json.dumps({"invite": code, "public_key": pub, "ts": ts, "nonce": nonce,
                       "signature": crypto.b64url(sig)}).encode()
    _, data, status = tls_get(RELAY, "/v1/enroll", ca, "POST", body)
    if " 201 " not in status:
        raise RuntimeError(f"enrol failed: {status}")
    return json.loads(data.split(b"\r\n\r\n", 1)[1]), key


def invite() -> str:
    out = sh("docker", "exec", NAME, "ems-relay", "invite", "create", "--note", "it")
    return re.search(r"shown once\): (\S+)", out).group(1)


# --------------------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="ems-relay:dev")
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="relay-it-"))
    sh("docker", "rm", "-f", NAME, check_rc=False)
    sh("docker", "volume", "rm", "-f", f"{NAME}-data", check_rc=False)
    sh("docker", "run", "-d", "--name", NAME, "--read-only",
       "--tmpfs", "/run/ems-relay:uid=10001,gid=10001", "--tmpfs", "/tmp",
       "-v", f"{NAME}-data:/data", "-p", f"{HTTPS_PORT}:8443",
       "-e", f"RELAY_HOSTNAME={RELAY}", "-e", f"RELAY_MINI_ZONE={ZONE}",
       "-e", "RELAY_STORE=sqlite:///data/relay.db",
       "-e", "RELAY_TLS_MODE=internal", args.image)
    tunnels: list[MiniTunnel] = []
    try:
        for _ in range(60):
            if subprocess.run(["docker", "exec", NAME, "ems-relay", "healthcheck"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError("container never became healthy:\n" + sh("docker", "logs", NAME))
        # Healthy is not ready: wait for Caddy's CA and the relay certificate.
        ca = work / "ca.crt"
        for _ in range(60):
            root = subprocess.run(["docker", "exec", NAME, "cat",
                                   "/data/caddy/pki/authorities/local/root.crt"],
                                  capture_output=True, text=True)
            if root.returncode == 0:
                ca.write_text(root.stdout)
                try:
                    tls_get(RELAY, "/health", ca)
                    break
                except (OSError, ssl.SSLError):
                    pass
            time.sleep(2)
        else:
            raise RuntimeError("relay never became ready:\n" + sh("docker", "logs", NAME))
        _, data, status = tls_get(RELAY, "/health", ca)
        check(" 200 " in status and b'"ok"' in data, "relay name serves /health over its own TLS")
        _, _, status = tls_get(RELAY, "/v1/tunnel", ca)
        check(" 401 " in status, "the tunnel refuses an unsigned connection before any upgrade")

        a, key_a = enroll(invite(), ca)
        mid_a, host_a = a["mini_id"], a["hostname"]
        check(host_a == f"{mid_a}.{ZONE}", "enrolment returns the Mini's hostname")
        mini_a = FakeMini(host_a)
        ta = MiniTunnel(mini_id=mid_a, key=key_a, ca=ca, local_port=mini_a.port)
        tunnels.append(ta)
        check(ta.wait_for("connected"), f"Mini A's tunnel connects over 443 ({ta.details()})")

        fp, data, status = tls_get(host_a, "/", None)
        check(fp == mini_a.fingerprint, "client sees the Mini's own certificate (TLS unopened)")
        check(f"hello from mini {host_a}".encode() in data, "request reaches Mini A")

        b, key_b = enroll(invite(), ca)
        mini_b = FakeMini(b["hostname"])
        tb = MiniTunnel(mini_id=b["mini_id"], key=key_b, ca=ca, local_port=mini_b.port)
        tunnels.append(tb)
        check(tb.wait_for("connected"), "Mini B's tunnel connects")
        fp, _, _ = tls_get(b["hostname"], "/", None)
        check(fp == mini_b.fingerprint, "Mini B's name reaches Mini B")
        fp, _, _ = tls_get(host_a, "/", None)
        check(fp == mini_a.fingerprint, "Mini A's name still reaches Mini A")

        tw = MiniTunnel(mini_id=mid_a, key=key_b, ca=ca, local_port=mini_b.port)
        tunnels.append(tw)
        check(tw.wait_for("error") and not tw.wait_for("connected", timeout=2),
              f"another Mini's key cannot connect as Mini A ({tw.details()})")
        tw.stop()

        try:
            tls_get(f"zzzzzzzzzzzz.{ZONE}", "/", None)
            dropped = False
        except (OSError, ssl.SSLError):
            dropped = True
        check(dropped, "an unknown name is dropped before any TLS")

        bad = json.dumps({"invite": "AAAAA-BBBBB", "public_key": crypto.b64url(b"x" * 32),
                          "ts": int(time.time()), "nonce": secrets.token_urlsafe(16),
                          "signature": crypto.b64url(b"y" * 64)}).encode()
        _, _, status = tls_get(RELAY, "/v1/enroll", ca, "POST", bad)
        time.sleep(0.5)
        ips = []
        logs = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True)
        for line in (logs.stdout + logs.stderr).splitlines():
            if "enroll rejected" in line and line.startswith("{"):
                ips.append(json.loads(line).get("ip"))
        check(" 403 " in status and bool(ips) and ips[-1] != "127.0.0.1",
              f"the relay sees the real client IP via the PROXY protocol ({ips[-1:]})")

        out = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True).stdout
        check(f"sni={host_a}" in out, "nginx access log (IP + SNI) reaches the container log")

        sh("docker", "exec", NAME, "ems-relay", "mini", "revoke", mid_a)
        gone = False
        for _ in range(25):
            try:
                tls_get(host_a, "/", None)
            except (OSError, ssl.SSLError):
                gone = True
                break
            time.sleep(2)
        check(gone, "a revoked Mini is taken off the router (≤ 50 s)")
        check(ta.wait_for("revoked"), f"the revoked Mini is told so ({ta.details()})")
        fp, _, _ = tls_get(b["hostname"], "/", None)
        check(fp == mini_b.fingerprint, "Mini B is unaffected by A's revocation")
    finally:
        for t in tunnels:
            t.stop()
        if failures:
            print(sh("docker", "logs", NAME, check_rc=False)[-4000:])
        sh("docker", "rm", "-f", NAME, check_rc=False)
        sh("docker", "volume", "rm", "-f", f"{NAME}-data", check_rc=False)
    print(f"\n{'FAILED' if failures else 'OK'}: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
