"""Unit tests for scripts/upgrade_preserve.py (config-preserving upgrades).

The shell orchestrator (scripts/upgrade.sh) is smoke-tested via --dry-run by operators;
arming snapshot / verify / merge-missing are exercised here so CI catches drift logic.
"""
from __future__ import annotations

import importlib.util
import json
import os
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


# upgrade.sh refuses to run as root; dev containers often are root, so tests opt in explicitly.
_UPGRADE_ENV = {**os.environ, "EMS_ALLOW_ROOT": "1"}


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
        env=_UPGRADE_ENV,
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


def test_upgrade_sh_declares_dirty_tree_helpers():
    """Guard: dirty/staged handling must stay wired (Mini tip 1037a6a regression)."""
    text = (REPO / "scripts" / "upgrade.sh").read_text(encoding="utf-8")
    for needle in (
        "DIRTY_STASH_CREATED=0",
        "stash_or_backup_dirty_tree",
        "restore_dirty_tree_after_merge",
        "tracked_dirty_status",
        "--untracked-files=no",
    ):
        assert needle in text, f"missing dirty-tree helper/wiring: {needle}"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=check,
    )


def _seed_minimal_install(root: Path, *, upgrade_body: str, config_body: str) -> None:
    """Bare-bones tree that upgrade.sh's git path can drive (stub install.sh)."""
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "ems" / "data").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "upgrade.sh").write_text(upgrade_body, encoding="utf-8")
    # Stub preserve helper — avoids needing PyYAML in a bare fixture tree.
    (root / "scripts" / "upgrade_preserve.py").write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "cmd = sys.argv[1] if len(sys.argv) > 1 else ''\n"
        "if cmd == 'snapshot':\n"
        "    print(json.dumps({'dev.mode': 'live', 'control.dry_run': False}))\n"
        "    raise SystemExit(0)\n"
        "if cmd in ('verify', 'merge-missing'):\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    (root / "scripts" / "install.sh").write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\necho stub-install ok\n",
        encoding="utf-8",
    )
    (root / "scripts" / "install.sh").chmod(0o755)
    (root / "config.yaml").write_text(config_body, encoding="utf-8")
    (root / "VERSION.txt").write_text("v1\n", encoding="utf-8")


def test_upgrade_sh_ff_merge_with_dirty_staged_upgrade_sh(tmp_path: Path):
    """Reproduce Mini failure: staged local scripts/upgrade.sh must not block ff-only.

    tip 1037a6a: progress lines ran, then ff-only merge aborted on a dirty staged
    upgrade.sh and the operator fell back to a manual install. After this fix the
    script stashes tracked dirt, merges, restores operator config, and exits 0.
    """
    remote = tmp_path / "remote.git"
    install = tmp_path / "install"
    remote.mkdir()
    _git(remote, "init", "--bare", "-b", "main")

    work = tmp_path / "seed"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "ems-test@example.com")
    _git(work, "config", "user.name", "EMS Test")
    _git(work, "remote", "add", "origin", str(remote))

    starter_cfg = (
        "dev:\n  mode: mock\ncontrol:\n  dry_run: true\n"
        "sources:\n  mode: mock\nprices:\n  provider: mock\n"
    )
    live_cfg = (
        "dev:\n  mode: live\ncontrol:\n  dry_run: false\n"
        "sources:\n  mode: mock\nprices:\n  provider: mock\n"
    )
    upgrade_v1 = (
        "#!/usr/bin/env bash\n# Upgrade a RUNNING install\necho placeholder-v1\n"
    )
    upgrade_v2 = (
        "#!/usr/bin/env bash\n"
        "# Upgrade a RUNNING install (upstream-v2)\n"
        "echo placeholder-v2\n"
    )
    dirty_local = (
        "#!/usr/bin/env bash\n"
        "# Upgrade a RUNNING install (local-staged-dirt)\n"
        "echo placeholder-dirty\n"
    )
    _seed_minimal_install(work, upgrade_body=upgrade_v1, config_body=starter_cfg)
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "seed v1")
    _git(work, "push", "-u", "origin", "main")

    (work / "scripts" / "upgrade.sh").write_text(upgrade_v2, encoding="utf-8")
    (work / "VERSION.txt").write_text("v2\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "upstream v2")
    _git(work, "push", "origin", "main")
    upstream_sha = _git(work, "rev-parse", "HEAD").stdout.strip()

    _git(tmp_path, "clone", str(remote), str(install))
    _git(install, "config", "user.email", "ems-test@example.com")
    _git(install, "config", "user.name", "EMS Test")
    _git(install, "reset", "--hard", "HEAD~1")
    assert (install / "VERSION.txt").read_text(encoding="utf-8") == "v1\n"

    (install / "config.yaml").write_text(live_cfg, encoding="utf-8")
    sentinel = install / "ems" / "data" / "ems.sqlite"
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_bytes(b"sqlite-sentinel")

    (install / "scripts" / "upgrade.sh").write_text(dirty_local, encoding="utf-8")
    _git(install, "add", "scripts/upgrade.sh")
    porcelain = _git(install, "status", "--porcelain", "--untracked-files=no")
    assert "scripts/upgrade.sh" in porcelain.stdout

    # Run tip upgrade.sh from the repo under test; EMS_DIR selects the clone.
    tip_script = REPO / "scripts" / "upgrade.sh"
    proc = subprocess.run(
        ["bash", str(tip_script), "--no-restart"],
        cwd=str(install),
        env={**_UPGRADE_ENV, "EMS_DIR": str(install)},
        capture_output=True,
        text=True,
        check=False,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode == 0, combined
    assert "stub-install ok" in proc.stdout
    assert (
        "Stashed local tracked changes" in combined
        or "dirty-workdir" in combined
    )
    assert (install / "VERSION.txt").read_text(encoding="utf-8") == "v2\n"
    head = _git(install, "rev-parse", "HEAD").stdout.strip()
    assert head == upstream_sha
    restored = yaml.safe_load((install / "config.yaml").read_text(encoding="utf-8"))
    assert restored["dev"]["mode"] == "live"
    assert restored["control"]["dry_run"] is False
    assert sentinel.read_bytes() == b"sqlite-sentinel"
    assert (install / "config.yaml").read_text(encoding="utf-8") == live_cfg

    # Conflicted stash pop must not leave UU / <<<<<<< for install.sh (Grok #453).
    unmerged = _git(install, "diff", "--name-only", "--diff-filter=U")
    assert unmerged.stdout.strip() == "", unmerged.stdout
    merged_upgrade = (install / "scripts" / "upgrade.sh").read_text(encoding="utf-8")
    assert "<<<<<<<" not in merged_upgrade
    assert "upstream-v2" in merged_upgrade
    bash_n = subprocess.run(
        ["bash", "-n", str(install / "scripts" / "upgrade.sh")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bash_n.returncode == 0, bash_n.stderr or bash_n.stdout

    backups = sorted((install / "ems" / "data" / "upgrade-backups").glob("*"))
    assert backups, "expected an upgrade-backups/<ts> directory"
    manifest = (backups[-1] / "MANIFEST.txt").read_text(encoding="utf-8")
    assert "config.yaml" in manifest
    assert "pre_merge_dirty=1" in manifest
    assert (backups[-1] / "pre-merge-dirty-status.txt").is_file()
    assert (
        "dirty_stash_message=" in manifest or "dirty_workdir_backup=" in manifest
    )


def _seed_tagged_remote(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A remote with two releases, one pre-release and unreleased work on main.

    c1 = v0.1.0, c2 = v0.2.0 (newest stable), c3 = main tip tagged v0.3.0-rc.1.
    """
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare", "-b", "main")
    work = tmp_path / "seed"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "ems-test@example.com")
    _git(work, "config", "user.name", "EMS Test")
    _git(work, "remote", "add", "origin", str(remote))
    _seed_minimal_install(
        work,
        upgrade_body="#!/usr/bin/env bash\necho placeholder\n",
        config_body="dev:\n  mode: mock\ncontrol:\n  dry_run: true\n",
    )
    shas: dict[str, str] = {}
    for name, tag in (("c1", "v0.1.0"), ("c2", "v0.2.0"), ("c3", "v0.3.0-rc.1")):
        (work / "VERSION.txt").write_text(f"{name}\n", encoding="utf-8")
        _git(work, "add", "-A")
        _git(work, "commit", "-m", name)
        _git(work, "tag", tag)
        shas[name] = _git(work, "rev-parse", "HEAD").stdout.strip()
    _git(work, "push", "origin", "main", "--tags")
    return remote, shas


def _clone_install_at(tmp_path: Path, remote: Path, sha: str) -> Path:
    install = tmp_path / "install"
    _git(tmp_path, "clone", str(remote), str(install))
    _git(install, "config", "user.email", "ems-test@example.com")
    _git(install, "config", "user.name", "EMS Test")
    _git(install, "reset", "--hard", sha)
    (install / "config.yaml").write_text(
        "dev:\n  mode: live\ncontrol:\n  dry_run: false\n", encoding="utf-8"
    )
    return install


def _run_upgrade(install: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**_UPGRADE_ENV, "EMS_DIR": str(install)}
    env.pop("EMS_REF", None)
    return subprocess.run(
        ["bash", str(REPO / "scripts" / "upgrade.sh"), "--no-restart", *args],
        cwd=str(install),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_upgrade_sh_installs_latest_stable_release_not_main(tmp_path: Path):
    """Default upgrade lands on the newest vX.Y.Z tag — not main, not a pre-release."""
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])

    proc = _run_upgrade(install)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode == 0, combined
    assert "Installed release v0.2.0" in combined
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c2"]
    assert (install / "VERSION.txt").read_text(encoding="utf-8") == "c2\n"
    # Operator arming survives the tag checkout.
    restored = yaml.safe_load((install / "config.yaml").read_text(encoding="utf-8"))
    assert restored["dev"]["mode"] == "live"
    assert restored["control"]["dry_run"] is False


def test_upgrade_sh_never_downgrades_an_install_that_followed_main(tmp_path: Path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c3"])

    proc = _run_upgrade(install)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode == 0, combined
    assert "already newer than v0.2.0" in combined
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c3"]


def test_upgrade_sh_ref_pins_a_release_and_branch_follows_main(tmp_path: Path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])

    proc = _run_upgrade(install, "--ref", "v0.1.0")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]

    proc = _run_upgrade(install, "--ref", "v0.2.0")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c2"]

    # From a detached release checkout, --branch main returns to following main.
    proc = _run_upgrade(install, "--branch", "main")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c3"]
    assert _git(install, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
