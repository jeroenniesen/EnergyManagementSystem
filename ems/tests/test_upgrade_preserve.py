"""Unit tests for scripts/upgrade_preserve.py (config-preserving upgrades).

The shell orchestrator (scripts/upgrade.sh) is smoke-tested via --dry-run by operators;
arming snapshot / verify / merge-missing are exercised here so CI catches drift logic.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
from datetime import UTC, datetime, timedelta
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


def _make_db(path: Path, *, version: int = 1, note: str = "before") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE t (note TEXT)")
    db.execute("INSERT INTO t VALUES (?)", (note,))
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()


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
    _make_db(sentinel)
    before = sentinel.read_bytes()

    (install / "scripts" / "upgrade.sh").write_text(dirty_local, encoding="utf-8")
    _git(install, "add", "scripts/upgrade.sh")
    porcelain = _git(install, "status", "--porcelain", "--untracked-files=no")
    assert "scripts/upgrade.sh" in porcelain.stdout

    # Run tip upgrade.sh from the repo under test; EMS_DIR selects the clone.
    tip_script = REPO / "scripts" / "upgrade.sh"
    proc = subprocess.run(
        ["bash", str(tip_script), "--no-restart", "--branch", "main"],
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
    assert sentinel.read_bytes() == before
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


def _seed_tagged_remote(
    tmp_path: Path, *, install_body: str | None = None, dates: dict[str, str | None] | None = None,
) -> tuple[Path, dict[str, str]]:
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
    if install_body is not None:
        (work / "scripts" / "install.sh").write_text(install_body, encoding="utf-8")
    shas: dict[str, str] = {}
    for name, tag in (("c1", "v0.1.0"), ("c2", "v0.2.0"), ("c3", "v0.3.0-rc.1")):
        (work / "VERSION.txt").write_text(f"{name}\n", encoding="utf-8")
        _git(work, "add", "-A")
        at = (dates or {}).get(name)
        subprocess.run(
            ["git", "commit", "-qm", name], cwd=work, check=True,
            env={**os.environ, **({"GIT_COMMITTER_DATE": at} if at else {})})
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


def _published_api(tmp_path: Path) -> str:
    root = tmp_path / "api"
    (root / "tags").mkdir(parents=True, exist_ok=True)
    for tag in ("v0.1.0", "v0.2.0"):
        data = json.dumps(dict(tag_name=tag, draft=False, prerelease=False,
                               published_at="2024-01-01T00:00:00Z"))
        (root / "tags" / tag).write_text(data)
        (root / "latest").write_text(data)
    return root.as_uri()


def _run_upgrade(install: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**_UPGRADE_ENV, "EMS_DIR": str(install),
           "EMS_RELEASES_API": _published_api(install.parent)}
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


# --- a failed upgrade puts the previous version back ---------------------------------------------
_FAILING_INSTALL = """#!/usr/bin/env bash
if [ "$(cat VERSION.txt)" = "c2" ]; then
  {extra}
  echo "new version does not start" >&2; exit 1
fi
echo "started $(cat VERSION.txt) $*" >> ems/data/starts.txt
"""


def _release_that_fails(tmp_path: Path, *, extra: str = ":") -> tuple[Path, dict[str, str]]:
    remote, shas = _seed_tagged_remote(
        tmp_path, install_body=_FAILING_INSTALL.replace("{extra}", extra))
    return _clone_install_at(tmp_path, remote, shas["c1"]), shas


def _upgrade(install: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(REPO / "scripts" / "upgrade.sh"), *args], cwd=str(install),
        env={**_UPGRADE_ENV, "EMS_DIR": str(install),
           "EMS_RELEASES_API": _published_api(install.parent), **env},
        capture_output=True, text=True, check=False)


def _note(path: Path) -> str:
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT note FROM t").fetchone()[0]
    finally:
        db.close()


def test_failed_upgrade_restores_code_config_dashboard_and_local_changes(tmp_path: Path):
    install, shas = _release_that_fails(
        tmp_path, extra="echo broken > ems/web/static/dist/index.html")
    dist = install / "ems" / "web" / "static" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("old dashboard")
    _make_db(install / "ems" / "data" / "ems.sqlite")
    script = install / "scripts" / "upgrade.sh"
    script.write_text(script.read_text() + "# mine\n")
    config = (install / "config.yaml").read_text()

    proc = _upgrade(install)

    assert proc.returncode == 1
    assert "The previous version is back" in proc.stderr
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]
    assert _git(install, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert (install / "config.yaml").read_text() == config
    assert (dist / "index.html").read_text() == "old dashboard"
    assert script.read_text().endswith("# mine\n")
    assert (install / "ems/data/starts.txt").read_text() == "started c1 \n"


@pytest.mark.parametrize("migrated", [True, False])
def test_failed_upgrade_restores_the_database_only_after_a_schema_change(tmp_path, migrated):
    change = "UPDATE t SET note='after'" + ("; PRAGMA user_version = 2" if migrated else "")
    install, _ = _release_that_fails(tmp_path, extra=(
        f'{sys.executable} -c "import sqlite3; d=sqlite3.connect(\'ems/data/ems.sqlite\'); '
        f'd.executescript(\\"{change}\\"); d.commit()"'))
    db = install / "ems" / "data" / "ems.sqlite"
    _make_db(db)

    assert _upgrade(install).returncode == 1
    assert _note(db) == ("before" if migrated else "after")
    if migrated:
        kept = next((install / "ems/data/upgrade-backups").glob("*/ems.after-failed-*.sqlite"))
        assert _note(kept) == "after"


def test_a_database_that_cannot_be_copied_stops_the_upgrade(tmp_path: Path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    (install / "ems" / "data").mkdir(parents=True, exist_ok=True)
    (install / "ems" / "data" / "ems.sqlite").write_bytes(b"not a database" * 100)

    proc = _upgrade(install)
    assert proc.returncode == 1 and "Nothing was changed" in proc.stderr
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]
    assert _upgrade(install, "--no-db-backup").returncode == 0


def test_only_the_two_newest_database_copies_stay(tmp_path: Path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    _make_db(install / "ems" / "data" / "ems.sqlite")
    root = install / "ems" / "data" / "upgrade-backups"
    for stamp in ("20250101T000000Z", "20250201T000000Z", "20250301T000000Z"):
        _make_db(root / stamp / "ems.sqlite")
    assert _upgrade(install).returncode == 0
    left = sorted(p.parent.name for p in root.glob("*/ems.sqlite"))
    assert len(left) == 2 and left[0] == "20250301T000000Z"


# --- channels ------------------------------------------------------------------------------------
def _releases(tmp_path: Path, *rows: tuple[str, int, bool]) -> str:
    """A `file://` copy of GitHub's release list: (tag, days out, pre-release)."""
    now = datetime.now(UTC)
    body = json.dumps([
        {"tag_name": tag, "draft": False, "prerelease": pre,
         "published_at": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        for tag, days, pre in rows])
    (tmp_path / "releases.json?per_page=100").write_text(body)
    (tmp_path / "releases.json").write_text(body)
    return (tmp_path / "releases.json").as_uri()


def test_quiet_channel_waits_a_week_and_is_remembered(tmp_path: Path):
    # The commits are old; only the release list tells that v0.2.0 came out two days ago.
    old = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    remote, shas = _seed_tagged_remote(tmp_path, dates={"c1": old, "c2": old, "c3": old})
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    api = _releases(tmp_path, ("v0.2.0", 2, False), ("v0.1.0", 9, False))

    proc = _upgrade(install, "--channel", "quiet", EMS_RELEASES_API=api)
    assert proc.returncode == 0, proc.stderr
    assert "Already on v0.1.0" in proc.stdout
    assert "channel quiet" in _upgrade(install, EMS_RELEASES_API=api).stdout
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]
    assert _upgrade(install, "--channel=direct").returncode == 0
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c2"]
    assert _upgrade(install, "--channel", "nightly").returncode == 1


# --- without git: the release package, checked ----------------------------------------------------
def _published(tmp_path: Path, *, version: str = "v0.2.0", install_body: str = "echo ok\n") -> str:
    """A `file://` copy of the GitHub release downloads."""
    name = f"ems-{version}"
    tree = tmp_path / "pkg" / name
    _seed_minimal_install(tree, upgrade_body="echo new\n", config_body="dev:\n  mode: mock\n")
    (tree / "VERSION.txt").write_text("c2\n")
    (tree / "RELEASE").write_text(version + "\n")
    (tree / "scripts" / "install.sh").write_text("#!/usr/bin/env bash\n" + install_body)
    out = tmp_path / "repo" / "releases" / "download" / version
    out.mkdir(parents=True)
    with tarfile.open(out / f"{name}.tar.gz", "w:gz") as tar:
        tar.add(tree, arcname=name)
    digest = hashlib.sha256((out / f"{name}.tar.gz").read_bytes()).hexdigest()
    (out / "SHA256SUMS").write_text(f"{digest}  {name}.tar.gz\n")
    return (tmp_path / "repo").as_uri()


def _install_without_git(tmp_path: Path) -> Path:
    install = tmp_path / "install"
    _seed_minimal_install(install, upgrade_body="echo old\n", config_body="dev:\n  mode: live\n")
    (install / "RELEASE").write_text("v0.1.0\n")
    return install


def test_release_package_is_checked_and_installed_without_git(tmp_path: Path):
    url, install = _published(tmp_path), _install_without_git(tmp_path)
    proc = _upgrade(install, "--ref", "v0.2.0", EMS_REPO_URL=url)
    assert proc.returncode == 0, proc.stderr
    assert (install / "RELEASE").read_text() == "v0.2.0\n"
    assert "mode: live" in (install / "config.yaml").read_text()


def test_a_wrong_checksum_changes_nothing(tmp_path: Path):
    url, install = _published(tmp_path), _install_without_git(tmp_path)
    sums = tmp_path / "repo/releases/download/v0.2.0/SHA256SUMS"
    sums.write_text("0" * 64 + "  ems-v0.2.0.tar.gz\n")
    proc = _upgrade(install, "--ref", "v0.2.0", EMS_REPO_URL=url)
    assert proc.returncode == 1 and "does not match its checksum" in proc.stderr
    assert (install / "RELEASE").read_text() == "v0.1.0\n"
    assert "mode: live" in (install / "config.yaml").read_text()


def test_failed_package_upgrade_goes_back_without_git(tmp_path: Path):
    url = _published(tmp_path, install_body="exit 1\n")
    install = _install_without_git(tmp_path)
    proc = _upgrade(install, "--ref", "v0.2.0", EMS_REPO_URL=url)
    assert proc.returncode == 1 and "The previous version is back" in proc.stderr
    assert (install / "RELEASE").read_text() == "v0.1.0\n"
    assert (install / "VERSION.txt").read_text() == "v1\n"
    assert "mode: live" in (install / "config.yaml").read_text()


def test_quiet_channel_without_git_picks_the_newest_release_of_a_week_old(tmp_path: Path):
    url, install = _published(tmp_path), _install_without_git(tmp_path)

    api = _releases(tmp_path, ("v0.10.0", 2, False), ("v0.2.0", 8, False), ("v0.1.9", 20, False),
                    ("v0.9.0", 30, True))
    proc = _upgrade(install, "--channel", "quiet", EMS_REPO_URL=url, EMS_RELEASES_API=api)
    assert proc.returncode == 0, proc.stderr
    assert (install / "RELEASE").read_text() == "v0.2.0\n", proc.stdout + proc.stderr


@pytest.mark.parametrize("a, b, older", [
    ("v0.3.0-rc.1", "v0.3.0", True), ("v0.3.0", "v0.3.0-rc.1", False), ("v0.9.0", "v0.10.0", True),
    ("v0.10.0", "v0.9.0", False), ("v1.0.0", "v1.0.0", False), ("v0.2.0", "v0.3.0-rc.1", True)])
def test_release_order(a: str, b: str, older: bool):
    text = (REPO / "scripts" / "upgrade.sh").read_text()
    function = text[text.index("older_release() {"):]
    function = function[:function.index("\n}\n") + 3]
    proc = subprocess.run(
        ["bash", "-euc", f"{function}\nif older_release {a} {b}; then echo yes; fi"],
        capture_output=True, text=True, check=True)
    assert (proc.stdout == "yes\n") is older


def test_the_configured_database_is_copied_and_the_backup_is_private(tmp_path: Path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    elsewhere = tmp_path / "my data" / "ems.sqlite"
    _make_db(elsewhere, note="elsewhere")
    with open(install / "config.yaml", "a") as f:
        f.write(f"history:\n  db_path: {elsewhere}   # external drive\n")
    proc = _upgrade(install)
    assert proc.returncode == 0, proc.stderr
    copy = next((install / "ems/data/upgrade-backups").glob("*/ems.sqlite"))
    assert _note(copy) == "elsewhere"
    assert copy.parent.stat().st_mode & 0o077 == 0


def test_unpublished_reservation_is_never_an_upgrade(tmp_path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    _git(install, "tag", "v0.4.0", shas["c3"])
    _git(install, "push", "origin", "refs/tags/v0.4.0")
    result = _run_upgrade(install)
    assert result.returncode == 0, result.stderr
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c2"]
    assert _run_upgrade(install, "--ref", "v0.4.0").returncode != 0


@pytest.mark.parametrize("data", [None, {}, {"draft": True}, {"prerelease": True}])
def test_unverified_release_fails_before_backup(tmp_path, data):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    root = tmp_path / "missing"
    if data is not None:
        root.mkdir()
        (root / "latest").write_text(json.dumps({
            "tag_name":"v0.2.0", "draft":False, "published_at":"2020-01-01T00:00:00Z",
            "prerelease":False, **data}))
        if not data:
            (root / "latest").write_text("bad metadata")
    proc = _upgrade(install, "--channel", "direct", EMS_RELEASES_API=root.as_uri())
    assert proc.returncode != 0
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]
    assert not (install / "ems/data/update-channel").exists()


def test_reject_release_tag_outside_main(tmp_path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    _git(install, "checkout", "-b", "side")
    _git(install, "commit", "--allow-empty", "-m", "unmerged")
    _git(install, "tag", "v0.4.0")
    _git(install, "push", "origin", "refs/tags/v0.4.0")
    root = tmp_path / "outside"
    root.mkdir()
    (root / "latest").write_text(json.dumps({
        "tag_name":"v0.4.0", "draft":False, "published_at":"2020-01-01T00:00:00Z",
        "prerelease":False}))
    proc = _upgrade(install, EMS_RELEASES_API=root.as_uri())
    assert proc.returncode != 0 and "not on main" in proc.stderr


def test_git_release_does_not_follow_lower_version_on_later_commit(tmp_path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    _git(install, "tag", "v1.0.0", shas["c1"])
    result = _run_upgrade(install)
    assert result.returncode == 0, result.stderr
    assert _git(install, "rev-parse", "HEAD").stdout.strip() == shas["c1"]
    assert not (install / "ems/data/upgrade-backups").exists()


def test_quiet_channel_saved_even_when_no_release_is_eligible(tmp_path):
    remote, shas = _seed_tagged_remote(tmp_path)
    install = _clone_install_at(tmp_path, remote, shas["c1"])
    api = _releases(tmp_path, ("v0.2.0", 1, False))
    result = _upgrade(install, "--channel", "quiet", EMS_RELEASES_API=api)
    assert result.returncode == 0, result.stderr
    assert (install / "ems/data/update-channel").read_text().strip() == "quiet"
    assert not (install / "ems/data/upgrade-backups").exists()
