"""Unit tests for scripts/upgrade_preserve.py (config-preserving upgrades).

The shell orchestrator (scripts/upgrade.sh) is smoke-tested via --dry-run by operators;
arming snapshot / verify / merge-missing are exercised here so CI catches drift logic.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
HELPER = REPO / "scripts" / "upgrade_preserve.py"


def _load_helper():
    spec = importlib.util.spec_from_file_location("upgrade_preserve", HELPER)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def preserve():
    return _load_helper()


def _write_cfg(
    path: Path,
    *,
    mode: str = "mock",
    dry_run: bool = True,
    extra: dict | None = None,
) -> Path:
    data = {
        "dev": {"mode": mode},
        "control": {"dry_run": dry_run, "cycle_seconds": 300},
        "sources": {"mode": "mock"},
        "prices": {"provider": "mock"},
    }
    if extra:
        for k, v in extra.items():
            if isinstance(v, dict) and isinstance(data.get(k), dict):
                data[k] = {**data[k], **v}
            else:
                data[k] = v
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_arming_snapshot_reads_live_floor(preserve, tmp_path: Path):
    p = _write_cfg(tmp_path / "config.yaml", mode="live", dry_run=False)
    snap = preserve.arming_snapshot(preserve._load(p))
    assert snap["dev.mode"] == "live"
    assert snap["control.dry_run"] is False


def test_verify_passes_when_arming_unchanged(preserve, tmp_path: Path):
    before = _write_cfg(tmp_path / "before.yaml", mode="live", dry_run=False)
    after = _write_cfg(tmp_path / "after.yaml", mode="live", dry_run=False)
    assert preserve.cmd_verify(before, after) == 0


def test_verify_fails_on_mock_drift(preserve, tmp_path: Path):
    before = _write_cfg(tmp_path / "before.yaml", mode="live", dry_run=False)
    after = _write_cfg(tmp_path / "after.yaml", mode="mock", dry_run=True)
    assert preserve.cmd_verify(before, after) == 1


def test_merge_missing_fills_only_absent_keys(preserve, tmp_path: Path):
    operator = tmp_path / "op.yaml"
    upstream = tmp_path / "up.yaml"
    _write_cfg(operator, mode="live", dry_run=False)
    _write_cfg(
        upstream,
        mode="mock",
        dry_run=True,
        extra={"web": {"port": 8080}, "history": {"backup_keep": 7}},
    )
    assert preserve.cmd_merge_missing(operator, upstream) == 0
    merged = yaml.safe_load(operator.read_text())
    # Operator arming wins
    assert merged["dev"]["mode"] == "live"
    assert merged["control"]["dry_run"] is False
    # New keys filled
    assert merged["web"]["port"] == 8080
    assert merged["history"]["backup_keep"] == 7


def test_cli_snapshot_json(tmp_path: Path):
    p = _write_cfg(tmp_path / "config.yaml", mode="live", dry_run=False)
    proc = subprocess.run(
        [sys.executable, str(HELPER), "snapshot", str(p)],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(proc.stdout)
    assert data["dev.mode"] == "live"
    assert data["control.dry_run"] is False


def _upgrade_backup_entries() -> list[Path]:
    root = REPO / "ems" / "data" / "upgrade-backups"
    return list(root.glob("*")) if root.exists() else []


def test_upgrade_sh_dry_run_smoke():
    """Smoke: upgrade.sh --dry-run exits 0 and does not create a backup dir."""
    script = REPO / "scripts" / "upgrade.sh"
    assert script.is_file()
    before = _upgrade_backup_entries()
    proc = subprocess.run(
        ["bash", str(script), "--dry-run"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "Dry-run complete" in proc.stdout
    after = _upgrade_backup_entries()
    assert after == before, "dry-run must not create upgrade-backups"


def test_upgrade_sh_no_unbraced_var_glued_to_ellipsis():
    """Regression: `$BRANCH…` under `set -u` is unbound on macOS bash (EMS-34).

    Bash may treat U+2026 as part of the parameter name when glued to `$IDENT`.
    Prefer `${BRANCH}...` / `${BRANCH}…`. This scan is shellcheck-friendly CI guard.
    """
    script = REPO / "scripts" / "upgrade.sh"
    text = script.read_text(encoding="utf-8")
    # Unbraced $IDENT immediately followed by Unicode ellipsis (U+2026).
    anti = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)\u2026")
    hits = [
        f"L{i}: {line.rstrip()}"
        for i, line in enumerate(text.splitlines(), 1)
        if anti.search(line)
    ]
    assert not hits, (
        "unbraced $VAR… under set -u breaks macOS bash:\n" + "\n".join(hits)
    )

    # Positive check: braced BRANCH messages expand cleanly with set -u.
    probe = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; BRANCH=main; msg="Fetching origin/${BRANCH}..."; '
            '[[ "$msg" == "Fetching origin/main..." ]]',
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr or probe.stdout
