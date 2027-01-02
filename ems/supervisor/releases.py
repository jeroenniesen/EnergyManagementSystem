"""Operator enrollment, signed release selection and immutable image staging."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .docker import IMAGE, Blocked, Docker
from .mac import replace
from .protocol import lock

REGISTRY = "ghcr.io/jeroenniesen/ems-core"
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")


@dataclass(frozen=True)
class Release:
    sequence: int
    version: str
    arch: str
    base: str
    image: str
    digest: str
    protocol: int
    notes: str = ""

    def __post_init__(self):
        if (
            type(self.sequence) is not int
            or not 0 < self.sequence < 2**63
            or not isinstance(self.notes, str)
            or len(self.notes) > 600
            or any(not ch.isprintable() and ch != "\n" for ch in self.notes)
            or type(self.protocol) is not int
            or self.protocol != 1
            or self.arch not in ("amd64", "arm64")
            or not VERSION.fullmatch(self.version)
            or not all(IMAGE.fullmatch(x) for x in (self.base, self.image, self.digest))
            or self.base == self.image
        ):
            raise Blocked("invalid_release")


def enroll(home: Path, repository: str, root: Path, verifier: Path, python: Path) -> None:
    """One local trust ceremony. Never take trust material from the publication endpoint."""
    if Path(repository).is_absolute():
        repository = str(Path(repository).resolve(strict=True))
    else:
        url = urlsplit(repository)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.fragment
            or url.query
        ):
            raise Blocked("invalid_repository")
    if not python.is_absolute() or not python.is_file():
        raise Blocked("invalid_verifier")
    trust = home / "updates"
    if trust.exists():
        raise Blocked("already_enrolled")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        directory = Path(tmp)
        replace(directory / "root.json", root.read_bytes())
        replace(directory / "verify.py", verifier.read_bytes())
        replace(
            directory / "trust.json",
            json.dumps({"python": str(python), "repository": repository.rstrip("/")}).encode(),
        )
        os.rename(directory, trust)


def fetch(
    home: Path, docker: Docker, *, selected: Release | None = None, download: bool = False
) -> Release:
    """Run off the control loop. Never run two writers against the trusted metadata cache."""
    i, engine = docker.install, docker.engine
    if engine.request("GET", "/info")["ID"] != i.daemon:
        raise Blocked("engine_changed")
    current = engine.request("GET", f"/images/{i.image}/json")
    if (current["Config"].get("Labels") or {}).get("org.ems.update") != "1":
        raise Blocked("unsupported_source")
    arch = current["Architecture"]
    if arch not in ("amd64", "arm64"):
        raise Blocked("unsupported_platform")
    trust = home / "updates"
    config = json.loads((trust / "trust.json").read_bytes())
    fd = lock(trust / "metadata.lock")
    try:
        result = subprocess.run(
            [config["python"], "-I", str(trust / "verify.py"), arch],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        target = Release(**json.loads(result.stdout))
    finally:
        os.close(fd)
    if target.arch != arch:
        raise Blocked("unsupported_platform")
    if target.image == i.image:
        return target
    if target.base != i.image:
        raise Blocked("incompatible_base")
    if selected == target:
        stage(docker, target, local=Path(config["repository"]).is_absolute(), download=download)
    return target


def stage(docker: Docker, target: Release, *, local: bool, download: bool) -> None:
    engine = docker.engine
    path = f"/images/{target.image}/json"
    candidate = engine.request("GET", path, missing=True)
    ref = REGISTRY + "@" + target.digest
    if not candidate and not local and download:
        binary = "/usr/local/bin/docker" if sys.platform == "darwin" else "/usr/bin/docker"
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                [
                    binary,
                    "--host",
                    "unix://" + str(engine.path),
                    "image",
                    "pull",
                    "--platform",
                    "linux/" + target.arch,
                    ref,
                ],
                env={"DOCKER_CONFIG": tmp, "PATH": "/usr/bin:/bin", "HOME": tmp},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=600,
            )
        candidate = engine.request("GET", path, missing=True)
    if (
        not candidate
        or candidate["Id"] != target.image
        or candidate["Os"] != "linux"
        or candidate["Architecture"] != target.arch
        or (not local and ref not in (candidate.get("RepoDigests") or []))
        or (candidate["Config"].get("Labels") or {}).get("org.ems.update") != "1"
        or (candidate["Config"].get("Labels") or {}).get("org.ems.trial") != "full-1"
        or (candidate["Config"].get("Labels") or {}).get("org.ems.core.protocol") != "1"
    ):
        raise Blocked("incompatible_image")
