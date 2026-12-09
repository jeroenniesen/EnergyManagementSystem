"""End-to-end test of the relay image with a real frpc and a fake Mini (#499 acceptance).

    cd relay && uv run python integration/run_integration.py --image ems-relay:dev

Proves, against the real container (nginx + Caddy + frps + app):
1. a Mini enrols with an invite code and its own Ed25519 key;
2. its frpc logs in and claims its own subdomain;
3. TLS passes through unopened: the client sees the **Mini's** certificate, which the relay never
   had, so the relay cannot decrypt the traffic;
4. another Mini cannot claim that subdomain; a wrong key cannot log in;
5. an unknown name is dropped; the relay's own name serves /health over its own TLS;
6. revoking the Mini takes its name off the router.

Needs Docker. Downloads the pinned frpc for this machine and checks its SHA-256.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import platform
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ems_relay import crypto  # noqa: E402

FRP_VERSION = "0.72.0"
FRP_SHA256 = {
    "darwin_arm64": "6e8576c5b6b9914a86850f6ff4fb81c5a09e706f91f70f64d5f398558bdc9db8",
    "linux_amd64": "daf719b32ca2778770bb92955e231a07414d754378b9af328aa2642862479804",
    "linux_arm64": "02180b857480302fd934e9ddbd50fe2f73229f99062f88756abc6de9df5e95cf",
}
RELAY = "relay.example.test"
ZONE = "home.example.test"
HTTPS_PORT = int(os.environ.get("RELAY_IT_HTTPS_PORT", "18443"))
FRP_PORT = int(os.environ.get("RELAY_IT_FRP_PORT", "17000"))
NAME = "ems-relay-it"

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


# --------------------------------------------------------------------------- frpc


def frpc_binary(workdir: Path) -> Path:
    system = platform.system().lower()
    machine = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}[
        platform.machine().lower()]
    target = f"{system}_{machine}"
    name = f"frp_{FRP_VERSION}_{target}"
    url = f"https://github.com/fatedier/frp/releases/download/v{FRP_VERSION}/{name}.tar.gz"
    for attempt in range(4):
        try:
            data = urllib.request.urlopen(url, timeout=60).read()  # noqa: S310
            break
        except OSError:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    if hashlib.sha256(data).hexdigest() != FRP_SHA256[target]:
        raise RuntimeError("frpc checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        member = tar.getmember(f"{name}/frpc")
        out = workdir / "frpc"
        out.write_bytes(tar.extractfile(member).read())
    out.chmod(0o755)
    return out


class Frpc:
    def __init__(self, binary: Path, workdir: Path, label: str, *, mini_id: str, key,
                 token: str, ca: Path, subdomain: str, local_port: int):
        ts = int(time.time())
        nonce = secrets.token_urlsafe(16)
        sig = crypto.b64url(key.sign(crypto.signing_message("frp-login", mini_id, ts, nonce)))
        self.config = workdir / f"frpc-{label}.toml"
        self.config.write_text(f'''
serverAddr = "127.0.0.1"
serverPort = {FRP_PORT}
user = "{mini_id}"
loginFailExit = true
auth.method = "token"
auth.token = "{token}"
transport.tls.enable = true
transport.tls.serverName = "{RELAY}"
transport.tls.trustedCaFile = "{ca}"
log.level = "info"
metadatas.mini_id = "{mini_id}"
metadatas.ts = "{ts}"
metadatas.nonce = "{nonce}"
metadatas.sig = "{sig}"

[[proxies]]
name = "ems"
type = "https"
subdomain = "{subdomain}"
localIP = "127.0.0.1"
localPort = {local_port}
''')
        self.proc = subprocess.Popen([str(binary), "-c", str(self.config)],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.lines: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.lines.append(line.rstrip())

    def wait_for(self, pattern: str, timeout: float = 20) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if any(re.search(pattern, line) for line in self.lines):
                return True
            if self.proc.poll() is not None and not self.proc.stdout.readable():
                break
            time.sleep(0.2)
        return any(re.search(pattern, line) for line in self.lines)

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)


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
       "-v", f"{NAME}-data:/data", "-p", f"{HTTPS_PORT}:8443", "-p", f"{FRP_PORT}:7000",
       "-e", f"RELAY_HOSTNAME={RELAY}", "-e", f"RELAY_MINI_ZONE={ZONE}",
       "-e", "RELAY_STORE=sqlite:///data/relay.db",
       "-e", f"RELAY_FRP_TOKEN={secrets.token_hex(24)}",
       "-e", "RELAY_TLS_MODE=internal", args.image)
    frpcs: list[Frpc] = []
    try:
        for _ in range(60):
            if subprocess.run(["docker", "exec", NAME, "ems-relay", "healthcheck"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError("container never became healthy:\n" + sh("docker", "logs", NAME))
        # Healthy is not ready: wait for Caddy's CA, the relay certificate and frps.
        ca = work / "ca.crt"
        for _ in range(60):
            root = subprocess.run(["docker", "exec", NAME, "cat",
                                   "/data/caddy/pki/authorities/local/root.crt"],
                                  capture_output=True, text=True)
            if root.returncode == 0:
                ca.write_text(root.stdout)
                try:
                    tls_get(RELAY, "/health", ca)
                    with socket.create_connection(("127.0.0.1", FRP_PORT), timeout=2):
                        break
                except (OSError, ssl.SSLError):
                    pass
            time.sleep(2)
        else:
            raise RuntimeError("relay never became ready:\n" + sh("docker", "logs", NAME))
        frpc = frpc_binary(work)

        _, data, status = tls_get(RELAY, "/health", ca)
        check(" 200 " in status and b'"ok"' in data, "relay name serves /health over its own TLS")
        _, _, status = tls_get(RELAY, "/frp/handler", ca, "POST", b"{}")
        check(" 404 " in status, "plugin endpoint is not reachable from outside")

        a, key_a = enroll(invite(), ca)
        mid_a, host_a = a["mini_id"], a["hostname"]
        check(host_a == f"{mid_a}.{ZONE}", "enrolment returns the Mini's hostname")
        ts, nonce = int(time.time()), secrets.token_urlsafe(16)
        sig = crypto.b64url(key_a.sign(crypto.signing_message("session", mid_a, ts, nonce)))
        body = json.dumps({"mini_id": mid_a, "ts": ts, "nonce": nonce, "signature": sig}).encode()
        _, data, status = tls_get(RELAY, "/v1/session", ca, "POST", body)
        sess = json.loads(data.split(b"\r\n\r\n", 1)[1]) if " 200 " in status else {}
        check(sess.get("relay", {}).get("frp_token") == a["relay"]["frp_token"],
              "a signed session request returns the current frp token")
        mini_a = FakeMini(host_a)
        fa = Frpc(frpc, work, "a", mini_id=mid_a, key=key_a, token=a["relay"]["frp_token"],
                  ca=ca, subdomain=mid_a, local_port=mini_a.port)
        frpcs.append(fa)
        check(fa.wait_for(r"start proxy success"), "frpc of Mini A logs in and claims its name")

        fp, data, status = tls_get(host_a, "/", None)
        check(fp == mini_a.fingerprint, "client sees the Mini's own certificate (TLS unopened)")
        check(f"hello from mini {host_a}".encode() in data, "request reaches Mini A")

        b, key_b = enroll(invite(), ca)
        fb = Frpc(frpc, work, "b", mini_id=b["mini_id"], key=key_b,
                  token=b["relay"]["frp_token"], ca=ca, subdomain=mid_a, local_port=1)
        frpcs.append(fb)
        check(fb.wait_for(r"start error|proxy.*error|unauthorized") and
              not fb.wait_for(r"start proxy success", timeout=2),
              "Mini B cannot claim Mini A's subdomain")
        fp, _, _ = tls_get(host_a, "/", None)
        check(fp == mini_a.fingerprint, "Mini A's name still reaches Mini A")

        fw = Frpc(frpc, work, "wrongkey", mini_id=mid_a, key=Ed25519PrivateKey.generate(),
                  token=a["relay"]["frp_token"], ca=ca, subdomain=mid_a, local_port=1)
        frpcs.append(fw)
        check(fw.wait_for(r"unauthorized|login to the server failed|login to server failed"),
              "a wrong key cannot log in as Mini A")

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
    finally:
        for f in frpcs:
            f.stop()
        if failures:
            print(sh("docker", "logs", NAME, check_rc=False)[-4000:])
        sh("docker", "rm", "-f", NAME, check_rc=False)
        sh("docker", "volume", "rm", "-f", f"{NAME}-data", check_rc=False)
    print(f"\n{'FAILED' if failures else 'OK'}: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
