"""Composition root for one optional charger. No dynamic module names from configuration."""

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ems.charger_monitor import Monitor
from ems.sources.charger import ChargerReader
from ems.sources.peblar_rest import PeblarRestReader
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Adapter:
    label: str
    connect: Callable[[Mapping[str, str]], ChargerReader]
    legacy_counter: str | None = None


def _peblar(env: Mapping[str, str]) -> ChargerReader:
    observe = env.get("EMS_PEBLAR_OBSERVE_READWRITE") == "1"
    if observe:
        _log.warning("Peblar GET-only monitoring enabled with potentially write-capable LAN token")
    return PeblarRestReader(
        env.get("EMS_PEBLAR_IP", ""), env.get("EMS_PEBLAR_TOKEN", ""), observe_read_write=observe
    )


ADAPTERS = {"peblar": Adapter("Peblar Business", _peblar, "peblar_wh")}


def configured_monitor(
    mode: str,
    storage: SettingsStore | None,
    history: HistoryStore | None,
    *,
    env: Mapping[str, str] | None = None,
    history_id: str | None = None,
) -> Monitor | None:
    if mode != "live":
        return None
    env = os.environ if env is None else env
    # Keep v0.21 installations working. An explicit selector always wins, including "off".
    selected = env.get("EMS_CHARGER_DRIVER")
    if selected is None:
        selected = "peblar" if env.get("EMS_PEBLAR_IP") or env.get("EMS_PEBLAR_TOKEN") else "off"
    if selected == "off":
        return None
    adapter = ADAPTERS.get(selected)
    if adapter is None:
        _log.warning("Unknown charger driver, monitoring disabled")
        return None
    try:
        reader = adapter.connect(env)
    except Exception:
        # A failing optional adapter must not block startup or log its configuration.
        _log.warning("Read-only charger could not be initialized")
        reader = None
    if isinstance(reader, PeblarRestReader) and history_id and len(history_id) == 64:
        reader.identity = history_id
    return Monitor(
        reader,
        storage,
        history,
        driver=selected,
        history_id=history_id,
        label=adapter.label,
        legacy_counter=adapter.legacy_counter,
    )
