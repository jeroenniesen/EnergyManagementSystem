#!/usr/bin/env python3
"""Helpers for config-preserving EMS upgrades.

Used by ``scripts/upgrade.sh``. Operator ``config.yaml`` values always win over the
tracked starter file (``dev.mode: mock``, ``control.dry_run: true``). Runtime settings
live in SQLite under ``ems/data/`` and are never part of a git/tarball update.

Commands (invoked by the shell script):

  snapshot PATH          Print JSON arming keys from a config.yaml
  verify BEFORE AFTER    Exit 0 if AFTER preserves BEFORE's arming posture; else 1
  merge-missing OP UP    Fill keys missing from OP using UP; write OP (operator wins)
  deep-equal A B         Exit 0 if arming keys match

Smoke: ``uv run python scripts/upgrade_preserve.py snapshot config.yaml``
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml


def _load(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    return data if isinstance(data, dict) else {}


def arming_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Critical floor keys that must survive an upgrade (SPEC #136 / live arming)."""
    dev = data.get("dev") if isinstance(data.get("dev"), dict) else {}
    control = data.get("control") if isinstance(data.get("control"), dict) else {}
    sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
    prices = data.get("prices") if isinstance(data.get("prices"), dict) else {}
    # None = key absent. Since the in-app go-live flow an absent dev.mode / control.dry_run means
    # "no host lock" (ems.config._yaml_host_lock), so absent must stay distinguishable from an
    # explicit lock — and losing an explicit value in an upgrade is still drift.
    dry_run = control.get("dry_run") if "dry_run" in control else None
    return {
        "dev.mode": dev.get("mode"),
        "control.dry_run": None if dry_run is None else bool(dry_run),
        "sources.mode": sources.get("mode", "mock"),
        "prices.provider": prices.get("provider", "mock"),
    }


def _deep_merge_missing(operator: Any, upstream: Any) -> Any:
    """Return operator with only *missing* keys filled from upstream. Operator wins ties."""
    if not isinstance(operator, dict) or not isinstance(upstream, dict):
        return operator
    out = dict(operator)
    for key, up_val in upstream.items():
        if key not in out:
            out[key] = up_val
        elif isinstance(out[key], dict) and isinstance(up_val, dict):
            out[key] = _deep_merge_missing(out[key], up_val)
    return out


def cmd_snapshot(path: Path) -> int:
    snap = arming_snapshot(_load(path))
    json.dump(snap, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


def cmd_verify(before: Path, after: Path) -> int:
    b = arming_snapshot(_load(before))
    a = arming_snapshot(_load(after))
    drift = {k: {"before": b[k], "after": a[k]} for k in b if b[k] != a[k]}
    if drift:
        print("ARMING DRIFT — operator config was not preserved:", file=sys.stderr)
        for key, pair in sorted(drift.items()):
            print(f"  {key}: {pair['before']!r} → {pair['after']!r}", file=sys.stderr)
        return 1
    # Extra safety: live + dry_run:false must not become mock/true.
    if b.get("dev.mode") == "live" and a.get("dev.mode") != "live":
        print("ARMING DRIFT — lost dev.mode: live", file=sys.stderr)
        return 1
    if b.get("control.dry_run") is False and a.get("control.dry_run") is not False:
        print("ARMING DRIFT — lost control.dry_run: false", file=sys.stderr)
        return 1
    print("arming keys preserved:", json.dumps(a, sort_keys=True))
    return 0


def cmd_merge_missing(operator: Path, upstream: Path) -> int:
    op = _load(operator)
    up = _load(upstream)
    merged = _deep_merge_missing(op, up)
    # Round-trip through YAML with a stable dump; keep operator comments? — comments
    # are lost on re-serialize. Prefer not rewriting when nothing changed.
    if merged == op:
        print("merge-missing: no new keys from upstream")
        return 0
    operator.write_text(
        yaml.safe_dump(merged, default_flow_style=False, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"merge-missing: filled missing keys into {operator}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "snapshot" and len(argv) == 3:
        return cmd_snapshot(Path(argv[2]))
    if cmd == "verify" and len(argv) == 4:
        return cmd_verify(Path(argv[2]), Path(argv[3]))
    if cmd == "merge-missing" and len(argv) == 4:
        return cmd_merge_missing(Path(argv[2]), Path(argv[3]))
    if cmd == "deep-equal" and len(argv) == 4:
        return 0 if arming_snapshot(_load(Path(argv[2]))) == arming_snapshot(_load(Path(argv[3]))) else 1
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
