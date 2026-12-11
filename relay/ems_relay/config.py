"""Relay configuration from environment variables. It holds no secrets: Minis sign with their own
keys, and the APNs key stays in Key Vault. The one exception is the admin portal's one-time setup
token (``RELAY_ADMIN_SETUP_TOKEN`` or ``…_FILE``), which only works while no admin exists.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import Path

_APNS_ID_RE = re.compile(r"^[A-Z0-9]{10}$")
_TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{2,154}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class ConfigError(ValueError):
    """Invalid or missing relay configuration."""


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
    public_bind: tuple[str, int] = ("127.0.0.1", 8000)
    tunnel_bind: tuple[str, int] = ("127.0.0.1", 8002)  # WebSockets, behind Caddy
    sni_bind: tuple[str, int] = ("127.0.0.1", 8445)  # Mini traffic, behind nginx
    nginx_map_path: Path | None = None
    invite_ttl_hours: int = 24
    max_minis: int = 100
    tunnel_rate_bps: int = 1_000_000  # per Mini, sustained; bursts up to 4×
    # #502 push (docs/relay-push.md). Without a team id and key id push stays off (503).
    apns_team_id: str = ""
    apns_key_id: str = ""
    keyvault_url: str = ""  # production: sign the provider token in Key Vault
    apns_key_name: str = "apns-signing"
    apns_key_file: Path | None = None  # development only, instead of Key Vault
    push_topics: tuple[str, ...] = ("com.jeroenniesen.emscontrol",
                                    "com.jeroenniesen.emscontrol.dev")
    offline_after_s: int = 20 * 60
    online_after_s: int = 10 * 60
    # Portal (accounts, self sign-up, admin). "off": no sign-up page; "approval": an admin
    # approves each new account; "open": accounts are active at once.
    signup_mode: str = "approval"
    minis_per_account: int = 2  # homes (enrolled Minis plus open codes) per household account
    admin_setup_token: str = ""
    admin_allow: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = ()  # () = any IP

    @property
    def push_configured(self) -> bool:
        return bool(self.apns_team_id and self.apns_key_id
                    and (self.keyvault_url or self.apns_key_file))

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
        map_path = env.get("RELAY_NGINX_MAP")
        ttl = int(env.get("RELAY_INVITE_TTL_HOURS", "24"))
        if not 1 <= ttl <= 168:
            raise ConfigError("RELAY_INVITE_TTL_HOURS must be 1..168")
        rate = int(env.get("RELAY_TUNNEL_RATE_BPS", "1000000"))
        if not 65_536 <= rate <= 1_000_000_000:
            raise ConfigError("RELAY_TUNNEL_RATE_BPS must be 65536..1000000000 (bytes/s)")
        apns_ids = [env.get(k, "").strip().upper() for k in ("RELAY_APNS_TEAM_ID",
                                                               "RELAY_APNS_KEY_ID")]
        if any(apns_ids) and not all(_APNS_ID_RE.match(v) for v in apns_ids):
            raise ConfigError("RELAY_APNS_TEAM_ID and RELAY_APNS_KEY_ID must both be 10 characters")
        topics = tuple(t.strip() for t in env.get("RELAY_PUSH_TOPICS", "").split(",") if t.strip())
        if any(not _TOPIC_RE.match(t) for t in topics):
            raise ConfigError("RELAY_PUSH_TOPICS must be bundle ids, comma separated")
        offline_after = int(env.get("RELAY_OFFLINE_AFTER_S", str(20 * 60)))
        online_after = int(env.get("RELAY_ONLINE_AFTER_S", str(10 * 60)))
        if not 300 <= offline_after <= 86400 or not 60 <= online_after <= 86400:
            raise ConfigError("RELAY_OFFLINE_AFTER_S must be 300..86400, RELAY_ONLINE_AFTER_S"
                              " 60..86400")
        signup = env.get("RELAY_SIGNUP", "approval").strip().lower()
        if signup not in ("off", "approval", "open"):
            raise ConfigError("RELAY_SIGNUP must be off, approval or open")
        per_account = int(env.get("RELAY_MINIS_PER_ACCOUNT", "2"))
        if not 1 <= per_account <= 20:
            raise ConfigError("RELAY_MINIS_PER_ACCOUNT must be 1..20")
        setup = env.get("RELAY_ADMIN_SETUP_TOKEN", "").strip()
        if not setup and env.get("RELAY_ADMIN_SETUP_TOKEN_FILE"):
            setup = Path(env["RELAY_ADMIN_SETUP_TOKEN_FILE"]).read_text().strip()
        if setup and len(setup) < 32:
            raise ConfigError("RELAY_ADMIN_SETUP_TOKEN must be at least 32 characters")
        try:
            allow = tuple(ipaddress.ip_network(n.strip(), strict=False)
                          for n in env.get("RELAY_ADMIN_ALLOW", "").split(",") if n.strip())
        except ValueError:
            raise ConfigError("RELAY_ADMIN_ALLOW must be comma-separated IPs or CIDRs") from None
        key_file = env.get("RELAY_APNS_KEY_FILE")
        extra: dict = {}
        if topics:
            extra["push_topics"] = topics
        return cls(
            apns_team_id=apns_ids[0],
            apns_key_id=apns_ids[1],
            keyvault_url=env.get("RELAY_KEYVAULT_URL", "").strip(),
            apns_key_name=env.get("RELAY_APNS_KEY_NAME", "apns-signing").strip(),
            apns_key_file=Path(key_file) if key_file else None,
            offline_after_s=offline_after,
            online_after_s=online_after,
            signup_mode=signup,
            minis_per_account=per_account,
            admin_setup_token=setup,
            admin_allow=allow,
            **extra,
            relay_hostname=relay_hostname,
            mini_zone=mini_zone,
            store_url=store_url,
            public_bind=_bind(env.get("RELAY_PUBLIC_BIND", "127.0.0.1:8000"), "RELAY_PUBLIC_BIND"),
            tunnel_bind=_bind(env.get("RELAY_TUNNEL_BIND", "127.0.0.1:8002"), "RELAY_TUNNEL_BIND"),
            sni_bind=_bind(env.get("RELAY_SNI_BIND", "127.0.0.1:8445"), "RELAY_SNI_BIND"),
            nginx_map_path=Path(map_path) if map_path else None,
            invite_ttl_hours=ttl,
            max_minis=int(env.get("RELAY_MAX_MINIS", "100")),
            tunnel_rate_bps=rate,
        )
