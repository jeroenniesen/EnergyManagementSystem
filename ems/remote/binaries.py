"""frpc and Caddy for the Mini, downloaded by EMS itself (#501, "zero config").

Pinned versions, verified against the upstream checksums recorded here before anything is
extracted. Only the one binary is taken from each archive. Stored in
``<data dir>/remote/bin/<name>-<version>``; a binary already there is checked again by its own
SHA-256 (recorded at install) before every start.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import tarfile
from dataclasses import dataclass
from pathlib import Path

import httpx

FRP_VERSION = "0.72.0"
CADDY_VERSION = "2.11.9"


@dataclass(frozen=True)
class Artifact:
    name: str
    version: str
    url: str
    digest: str  # "sha256:<hex>" or "sha512:<hex>" of the archive
    member: str  # path of the binary inside the archive


def _platform() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(machine)
    if system not in ("darwin", "linux") or arch is None or (system, arch) == ("darwin", "amd64"):
        raise UnsupportedPlatform(f"{system}/{machine}")
    return system, arch


class UnsupportedPlatform(RuntimeError):
    pass


class VerificationError(RuntimeError):
    pass


_FRP = {
    ("darwin", "arm64"): "6e8576c5b6b9914a86850f6ff4fb81c5a09e706f91f70f64d5f398558bdc9db8",
    ("linux", "amd64"): "daf719b32ca2778770bb92955e231a07414d754378b9af328aa2642862479804",
    ("linux", "arm64"): "02180b857480302fd934e9ddbd50fe2f73229f99062f88756abc6de9df5e95cf",
}
_CADDY = {
    ("darwin", "arm64"): "166a8fdd183dc597ebe3a12d71e2e8eb313ab673ae8d3e286cb92bb0078d04233c23347"
                         "543f7d7e8285b44136416e6718b0d106afe973de8ede4d81b6809c6bb",
    ("linux", "amd64"): "0e85544340290a16ce4bfb76fe7d65e9de1bf3a6e67f5ccfff30b30d27ea4c73e078077b"
                        "7bf3e58ae60b6b12e44327705287059c775bca5782e8ee85ea7edd75",
    ("linux", "arm64"): "9e5e76d7888542924de2c25353ae87c5f77e2a22c5b1198633cae13688922282e05383d1"
                        "42599205c88d8d80eee5e967d291214d7abce4835329a191b20dd6e0",
}


def artifacts() -> dict[str, Artifact]:
    system, arch = _platform()
    frp = f"frp_{FRP_VERSION}_{system}_{arch}"
    caddy_os = "mac" if system == "darwin" else "linux"
    return {
        "frpc": Artifact(
            "frpc", FRP_VERSION,
            f"https://github.com/fatedier/frp/releases/download/v{FRP_VERSION}/{frp}.tar.gz",
            "sha256:" + _FRP[(system, arch)], f"{frp}/frpc"),
        "caddy": Artifact(
            "caddy", CADDY_VERSION,
            f"https://github.com/caddyserver/caddy/releases/download/v{CADDY_VERSION}/"
            f"caddy_{CADDY_VERSION}_{caddy_os}_{arch}.tar.gz",
            "sha512:" + _CADDY[(system, arch)], "caddy"),
    }


def _check(data: bytes, digest: str) -> None:
    algo, _, want = digest.partition(":")
    if hashlib.new(algo, data).hexdigest() != want:
        raise VerificationError("checksum mismatch")


def _extract(archive: bytes, member: str) -> bytes:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        info = tar.getmember(member)
        if not info.isfile():
            raise VerificationError(f"{member} is not a file")
        f = tar.extractfile(info)
        if f is None:
            raise VerificationError(f"cannot read {member}")
        return f.read()


class Binaries:
    def __init__(self, data_dir: str | Path, fetch=None):
        self.dir = Path(data_dir) / "remote" / "bin"
        self._fetch = fetch or _download

    def path(self, a: Artifact) -> Path:
        return self.dir / f"{a.name}-{a.version}"

    def _installed_ok(self, a: Artifact) -> bool:
        p, sig = self.path(a), self.path(a).with_suffix(".sha256")
        try:
            return hashlib.sha256(p.read_bytes()).hexdigest() == sig.read_text().strip()
        except OSError:
            return False

    def ensure(self, a: Artifact) -> Path:
        """Return a verified binary, downloading it when missing or altered. Blocking."""
        if self._installed_ok(a):
            return self.path(a)
        archive = self._fetch(a.url)
        _check(archive, a.digest)
        binary = _extract(archive, a.member)
        self.dir.mkdir(parents=True, exist_ok=True)
        target = self.path(a)
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(binary)
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
        target.with_suffix(".sha256").write_text(hashlib.sha256(binary).hexdigest())
        for old in self.dir.glob(f"{a.name}-*"):  # previous versions
            if old.name not in (target.name, target.with_suffix(".sha256").name):
                old.unlink(missing_ok=True)
        return target


def _download(url: str) -> bytes:
    with httpx.Client(timeout=120, follow_redirects=True) as c:
        r = c.get(url)
        r.raise_for_status()
        if len(r.content) > 200 * 1024 * 1024:
            raise VerificationError("download too large")
        return r.content
