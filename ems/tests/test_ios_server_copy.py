"""The iOS app translates a few fixed server texts (ServerCopy in DashboardView.swift) so it can
follow the iPhone language. Keep that table in step with what the server can send."""

import re
from itertools import product
from pathlib import Path

from ems import connection
from ems.readiness import _ACTION_PHRASE, Readiness, home_state

SWIFT = (Path(__file__).resolve().parents[2]
         / "ios/EMSControl/Sources/EMSControlApp/DashboardView.swift")


def _server_copy() -> str:
    text = SWIFT.read_text(encoding="utf-8")
    return text[text.index("enum ServerCopy"):]


def _cases(block: str) -> set[str]:
    return set(re.findall(r'case "([^"]+)"', block))


def test_every_home_state_headline_is_translated_in_the_app():
    block = _server_copy()
    headline_block = block[block.index("static func headline"):]
    mapped = _cases(headline_block)
    seen = set()
    for sensing, override, control, intent in product(
        (True, False), (True, False), (True, False), [*list(_ACTION_PHRASE), None],
    ):
        r = Readiness(alive=True, dashboard_ready=True, sensing_ready=sensing,
                      planning_ready=True, control_ready=control, summary="")
        seen.add(home_state(r, intent=intent, override_active=override)["headline"])
    assert seen <= mapped, f"add to ServerCopy.headline: {sorted(seen - mapped)}"


def test_every_watch_cause_is_translated_in_the_app():
    block = _server_copy()
    reason_block = block[block.index("static func watchReason"):block.index("static func headline")]
    mapped = _cases(reason_block)
    source = Path(connection.__file__).read_text(encoding="utf-8")
    causes = set(re.findall(r'return "([a-z_]+)", [A-Za-z_]+(?:_REASON|_reason\()', source))
    assert causes, "watching_only_primary_reason changed shape"
    assert causes <= mapped, f"add to ServerCopy.watchReason: {sorted(causes - mapped)}"
    assert connection.SETTINGS_STALE_BOOT_WATCH_REASON.startswith("Apply & restart pending")
