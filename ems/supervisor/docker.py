"""Small fixed-operation Docker Engine adapter. Runs on the host, never in Core."""

from __future__ import annotations

import http.client
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

LABEL = "com.jeroenniesen.ems.installation"
DATA = "/var/lib/ems"
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
ID = re.compile(r"[0-9a-f]{64}")
HEALTH = (
    "import json,urllib.request;"
    "r=urllib.request.urlopen('http://127.0.0.1:8080/health/ready',timeout=4);"
    "exit(0 if json.load(r)['status']=='ready' else 1)"
)


class Blocked(Exception):
    """A permanent conflict. No retries which might create or stop another controller."""


class Offline(Exception):
    """A lost reply is ambiguous. Reconcile from Engine state before any further action."""


class Engine:
    """API 1.45 via a local Unix socket. No inherited context, proxy, shell or registry pulls."""

    def __init__(self, path: Path):
        self.path = path

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        missing: bool = False,
        panel_output: bool = False,
    ):
        connection = http.client.HTTPConnection("localhost", timeout=10)
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(10)
                sock.connect(str(self.path))
                connection.sock = sock
                connection.request(
                    method,
                    "/v1.45" + path,
                    None if body is None else json.dumps(body),
                    {"Content-Type": "application/json"},
                )
                response = connection.getresponse()
                if missing and response.status == 404:
                    return None
                if response.status >= 500 or response.status in (408, 429):
                    raise Offline
                if response.status not in (200, 201, 204, 304):
                    raise Blocked("engine_refused")
                if panel_output:
                    frame = response.read(1033)
                    if not frame:
                        return b""
                    if (
                        len(frame) < 8
                        or frame[:4] != bytes([1, 0, 0, 0])
                        or int.from_bytes(frame[4:8], "big") != len(frame) - 8
                        or len(frame) > 1032
                    ):
                        raise Blocked("invalid_panel_reply")
                    return frame[8:]
                data = response.read(4_194_305)
                if len(data) > 4_194_304:
                    raise Blocked("invalid_response")
                return json.loads(data) if data else {}
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise Offline from error
        finally:
            connection.close()


@dataclass(frozen=True)
class Installation:
    key: str
    image: str
    profile: str
    daemon: str

    def __post_init__(self):
        if (
            not re.fullmatch("[0-9a-f]{32}", self.key)
            or not IMAGE.fullmatch(self.image)
            or self.profile not in ("isolated", "local", "mini")
            or not self.daemon
        ):
            raise Blocked("invalid_installation")

    @property
    def name(self) -> str:
        return "ems-core-" + self.key

    @property
    def volume(self) -> str:
        return "ems-data-" + self.key

    def spec(self) -> dict:
        local = self.profile == "local"
        ports = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}]} if local else {}
        mini = self.profile == "mini"
        if mini:
            ports = {"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]}
        config = "container-watch" if local else "pilot"
        return {
            "Image": self.image,
            "User": "65532:65532",
            "Labels": {LABEL: self.key},
            "WorkingDir": "/app",
            "Entrypoint": ["/app/.venv/bin/python", "-m", "ems.main"],
            "Cmd": [],
            "Env": [
                "EMS_CONFIG_PATH=/app/config.yaml"
                if mini
                else f"EMS_CONFIG_PATH=/app/scripts/{config}.yaml",
                f"EMS_DB_PATH={DATA}/ems.sqlite",
                "EMS_SUPERVISED=1",
                "EMS_CONTAINER_MANAGED=1",
                "EMS_REMOTE_PORT=8081" if mini else "EMS_REMOTE_PORT=off",
                "PYTHONDONTWRITEBYTECODE=1",
                "EMS_MINI_HANDOVER=1" if mini else "EMS_SUPPLIER_PRESETS_OFFLINE=1",
            ],
            "Healthcheck": {
                "Test": ["CMD", "/app/.venv/bin/python", "-c", HEALTH],
                "Interval": 10_000_000_000,
                "Timeout": 6_000_000_000,
                "Retries": 6,
            },
            "HostConfig": {
                "Mounts": [{"Source": self.volume, "Target": DATA, "Type": "volume"}],
                "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=128m,mode=1777"},
                "ReadonlyRootfs": True,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "RestartPolicy": {"Name": "no"},
                "NetworkMode": "bridge" if local or mini else "none",
                "PortBindings": ports,
                "LogConfig": {"Type": "local", "Config": {"max-size": "5m", "max-file": "2"}},
            },
        }


class Docker:
    def __init__(self, engine: Engine, install: Installation):
        self.engine = engine
        self.install = install

    def verify_volume(self) -> None:
        i = self.install
        vol = self.engine.request("GET", "/volumes/" + i.volume, missing=True)
        if (
            not vol
            or vol.get("Driver") != "local"
            or vol.get("Options")
            or (vol.get("Labels") or {}).get(LABEL) != i.key
        ):
            raise Blocked("volume_mismatch")

    def verify_image(self, *, trial: bool = False) -> None:
        i = self.install
        image = self.engine.request("GET", f"/images/{i.image}/json", missing=True)
        if (
            not image
            or image["Id"] != i.image
            or image["Os"] != "linux"
            or (image["Config"].get("Labels") or {}).get("org.ems.core.protocol") != "1"
        ):
            raise Blocked("unsupported_image")
        if i.profile == "mini" and image["Config"]["Labels"].get("org.ems.mini") != "1":
            raise Blocked("unsupported_handover")
        if trial and image["Config"]["Labels"].get("org.ems.trial") != "full-1":
            raise Blocked("unsupported_trial")

    def provision(self) -> None:
        i = self.install
        if self.engine.request("GET", "/info")["ID"] != i.daemon:
            raise Blocked("engine_changed")
        if self.engine.request("GET", "/volumes/" + i.volume, missing=True):
            raise Blocked("volume_exists")
        self.engine.request(
            "POST",
            "/volumes/create",
            {"Name": i.volume, "Driver": "local", "Labels": {LABEL: i.key}},
        )
        self.verify_volume()

    def inspect(self, expected: str | None) -> dict | None:
        """Reattach only to the exact previously admitted identity and configuration."""
        i = self.install
        if self.engine.request("GET", "/info")["ID"] != i.daemon:
            raise Blocked("engine_changed")
        self.verify_volume()
        item = self.engine.request("GET", f"/containers/{i.name}/json", missing=True)
        query = urlencode({"all": "true", "filters": json.dumps({"volume": [i.volume]})})
        users = self.engine.request("GET", "/containers/json?" + query)
        if not isinstance(users, list):
            raise Blocked("invalid_response")
        if any(not item or c["Id"] != item["Id"] for c in users):
            raise Blocked("volume_conflict")
        if not item:
            return None
        cfg, host = item["Config"], item["HostConfig"]
        mounts = [m for m in item["Mounts"] if m["Type"] != "tmpfs"]
        spec = i.spec()
        if (
            not ID.fullmatch(item["Id"])
            or (expected and item["Id"] != expected)
            or item["Image"] != i.image
            or (cfg["Labels"] or {}).get(LABEL) != i.key
            or cfg["User"] != spec["User"]
            or cfg["Entrypoint"] != spec["Entrypoint"]
            or cfg.get("Cmd")
            or sorted(e for e in cfg["Env"] if e.startswith("EMS_"))
            != sorted(e for e in spec["Env"] if e.startswith("EMS_"))
            or cfg["Healthcheck"]["Test"] != spec["Healthcheck"]["Test"]
            or (
                item["State"]["Status"] == "running"
                and set(item["NetworkSettings"]["Networks"]) != {spec["HostConfig"]["NetworkMode"]}
            )
            or host.get("PublishAllPorts")
            or len(mounts) != 1
            or mounts[0].get("Name") != i.volume
            or mounts[0]["Destination"] != DATA
            or not mounts[0]["RW"]
            or not host["ReadonlyRootfs"]
            or host["Privileged"]
            or host.get("CapAdd")
            or "ALL" not in host["CapDrop"]
            or "no-new-privileges:true" not in host["SecurityOpt"]
            or host["RestartPolicy"]["Name"] != "no"
            or host["NetworkMode"] != spec["HostConfig"]["NetworkMode"]
            or (host["PortBindings"] or {}) != spec["HostConfig"]["PortBindings"]
        ):
            raise Blocked("container_mismatch")
        return item

    def create(self) -> str:
        result = self.engine.request(
            "POST", "/containers/create?name=" + self.install.name, self.install.spec()
        )
        if not ID.fullmatch(result["Id"]):
            raise Blocked("invalid_identity")
        return result["Id"]

    def start(self, identity: str) -> None:
        self.engine.request("POST", f"/containers/{identity}/start")

    def terminate(self, identity: str) -> None:
        # Never use 'docker stop' with its eventual SIGKILL.
        self.engine.request("POST", f"/containers/{identity}/kill?signal=SIGTERM")

    def heartbeat(self, identity: str) -> None:
        # Core only needs a freshness indication. This file grants no host privileges.
        result = self.engine.request(
            "POST",
            f"/containers/{identity}/exec",
            {"Cmd": ["/usr/bin/touch", "/tmp/ems-supervisor"], "User": "65532:65532"},
        )
        if not ID.fullmatch(result["Id"]):
            raise Blocked("invalid_identity")
        self.engine.request("POST", f"/exec/{result['Id']}/start", {"Detach": True})
