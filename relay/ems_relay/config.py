"""Relay configuration from environment variables and secret files.

Every secret can be given as ``NAME`` or as ``NAME_FILE`` (a path, e.g. a mounted secret); the
file wins. Nothing here is logged.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class ConfigError(ValueError):
    """Invalid or missing relay configuration."""


def _secret(env: dict[str, str], name: str) -> str | None:
    path = env.get(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    value = env.get(name)
    return value.strip() if value else None


def _hostname(value: str, name: str) -> str:
    host = value.strip().lower().rstrip(".")
    if not _HOST_RE.match(host):
        raise ConfigError(f"{name} is not a valid hostname")
    return host


def _bind(value: str, name: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit():
        raise ConfigError(f"{name} must be host:port")
    return host, int(port)


@dataclass(frozen=True)
class RelayConfig:
    relay_hostname: str
    mini_zone: str
    store_url: str
    frp_token: str
    frp_public_port: int = 7000
    public_bind: tuple[str, int] = ("127.0.0.1", 8000)
    plugin_bind: tuple[str, int] = ("127.0.0.1", 7400)
    nginx_map_path: Path | None = None
    nginx_reload_cmd: tuple[str, ...] = ()
    invite_ttl_hours: int = 24
    max_minis: int = 100

    def mini_hostname(self, mini_id: str) -> str:
        return f"{mini_id}.{self.mini_zone}"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> RelayConfig:
        env = dict(os.environ if env is None else env)
        try:
            relay_hostname = _hostname(env["RELAY_HOSTNAME"], "RELAY_HOSTNAME")
            mini_zone = _hostname(env["RELAY_MINI_ZONE"], "RELAY_MINI_ZONE")
            store_url = env["RELAY_STORE"].strip()
        except KeyError as exc:
            raise ConfigError(f"{exc.args[0]} is required") from None
        if relay_hostname.endswith("." + mini_zone):
            raise ConfigError("RELAY_HOSTNAME must not be inside RELAY_MINI_ZONE")
        frp_token = _secret(env, "RELAY_FRP_TOKEN")
        if not frp_token or len(frp_token) < 32:
            raise ConfigError("RELAY_FRP_TOKEN (or _FILE) must be at least 32 characters")
        map_path = env.get("RELAY_NGINX_MAP")
        reload_cmd = tuple(env.get("RELAY_NGINX_RELOAD_CMD", "").split())
        ttl = int(env.get("RELAY_INVITE_TTL_HOURS", "24"))
        if not 1 <= ttl <= 168:
            raise ConfigError("RELAY_INVITE_TTL_HOURS must be 1..168")
        return cls(
            relay_hostname=relay_hostname,
            mini_zone=mini_zone,
            store_url=store_url,
            frp_token=frp_token,
            frp_public_port=int(env.get("RELAY_FRP_PUBLIC_PORT", "7000")),
            public_bind=_bind(env.get("RELAY_PUBLIC_BIND", "127.0.0.1:8000"), "RELAY_PUBLIC_BIND"),
            plugin_bind=_bind(env.get("RELAY_PLUGIN_BIND", "127.0.0.1:7400"), "RELAY_PLUGIN_BIND"),
            nginx_map_path=Path(map_path) if map_path else None,
            nginx_reload_cmd=reload_cmd,
            invite_ttl_hours=ttl,
            max_minis=int(env.get("RELAY_MAX_MINIS", "100")),
        )
