"""Announce EMS on the home network (DNS-SD ``_hems._tcp``) so the iPhone app can find it.

We don't run our own mDNS responder: the operating system already has one, and it is the
sanctioned way to publish a service. On macOS that is mDNSResponder via ``dns-sd -R``; on Linux
it is Avahi via ``avahi-publish -s``. Either keeps the registration alive while the child process
runs, and drops it when EMS exits. Hosts with neither (a container, a minimal image) simply don't
advertise; the app's QR code and manual address keep working.

What is published is deliberately bare: a service name, the web port and ``path=/`` — no version,
no user data, no tokens. EMS only advertises when it listens on the LAN (not loopback-only during
first-run onboarding) and the admin hasn't switched ``network.advertise`` off.
"""
from __future__ import annotations

import atexit
import logging
import shutil
import subprocess
import sys

_log = logging.getLogger("ems.advertise")

SERVICE_TYPE = "_hems._tcp"
DEFAULT_NAME = "EMS"
TXT = ("path=/",)


def advertise_command(
    *, name: str, port: int, platform: str = sys.platform, which=shutil.which
) -> list[str] | None:
    """The OS command that publishes EMS, or None when this host has no mDNS publisher."""
    if not 0 < port < 65536:
        return None
    clean = "".join(ch for ch in name if ch.isprintable()).strip()[:63] or DEFAULT_NAME
    if platform == "darwin":
        tool = which("dns-sd")
        if tool:
            return [tool, "-R", clean, SERVICE_TYPE, "local", str(port), *TXT]
    elif platform.startswith("linux"):
        tool = which("avahi-publish")
        if tool:
            return [tool, "-s", clean, SERVICE_TYPE, str(port), *TXT]
    return None


def should_advertise(*, enabled: bool, bind_host: str) -> bool:
    """Only when switched on AND reachable from the LAN (a loopback bind can't be used)."""
    return bool(enabled) and bind_host not in ("127.0.0.1", "::1", "localhost")


def start(*, name: str, port: int, popen=subprocess.Popen, **kw) -> object | None:
    """Start publishing; returns the child process (stopped automatically at exit) or None.
    Never raises: failing to advertise must not stop EMS from starting."""
    cmd = advertise_command(name=name, port=port, **kw)
    if cmd is None:
        _log.info("not announcing EMS on the network: no dns-sd/avahi-publish on this host")
        return None
    try:
        proc = popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    except OSError as exc:
        _log.info("not announcing EMS on the network: %s", exc)
        return None

    def _stop() -> None:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001 — best effort at interpreter exit
            pass

    atexit.register(_stop)
    _log.info("announcing EMS on the network as %r (%s, port %d)", name, SERVICE_TYPE, port)
    return proc
