"""On-disk config.yaml watch-only peek (stale-boot vs still-wrong file)."""
from __future__ import annotations

from ems.config import yaml_forces_watch_only


def test_yaml_forces_watch_only_live_false(tmp_path):
    p = tmp_path / "live.yaml"
    p.write_text("dev:\n  mode: live\ncontrol:\n  dry_run: false\n", encoding="utf-8")
    assert yaml_forces_watch_only(p) is False


def test_yaml_forces_watch_only_mock_wins(tmp_path):
    p = tmp_path / "mock.yaml"
    p.write_text("dev:\n  mode: mock\ncontrol:\n  dry_run: false\n", encoding="utf-8")
    assert yaml_forces_watch_only(p) is True


def test_yaml_forces_watch_only_dry_run_true(tmp_path):
    p = tmp_path / "dry.yaml"
    p.write_text("dev:\n  mode: live\ncontrol:\n  dry_run: true\n", encoding="utf-8")
    assert yaml_forces_watch_only(p) is True


def test_yaml_forces_watch_only_missing_file(tmp_path):
    assert yaml_forces_watch_only(tmp_path / "missing.yaml") is None
