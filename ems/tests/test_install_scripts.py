"""Linux install/upgrade shell scripts: heredoc hygiene + reaching `systemctl --user`.

Regression for a `make upgrade` on Linux that failed with
    install.sh: line 188: enable: --: invalid option
    Failed to connect to user scope bus via local transport: $DBUS_SESSION_BUS_ADDRESS and
    $XDG_RUNTIME_DIR not defined
The first line came from backticks inside an unquoted heredoc (bash ran the builtin `enable`);
the second from a shell without a login session. No real systemd is needed: a stub `systemctl`
only answers when XDG_RUNTIME_DIR points at the fake runtime dir.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
HELPER = SCRIPTS / "systemd-user.sh"

_HEREDOC_START = re.compile(r"<<-?\s*([A-Za-z_][A-Za-z0-9_]*)\s*$")


def _unquoted_heredoc_bodies(text: str):
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _HEREDOC_START.search(lines[i])
        if m:
            tag = m.group(1)
            start = i + 1
            j = start
            while j < len(lines) and lines[j].strip() != tag:
                j += 1
            yield tag, start + 1, lines[start:j]
            i = j
        i += 1


@pytest.mark.parametrize("script", sorted(SCRIPTS.glob("*.sh")), ids=lambda p: p.name)
def test_no_backticks_in_unquoted_heredocs(script: Path):
    """Backticks in an unquoted heredoc are command substitution: they run, they don't print."""
    for tag, first_line, body in _unquoted_heredoc_bodies(script.read_text()):
        for off, line in enumerate(body):
            where = f"{script.name}:{first_line + off}"
            assert "`" not in line, f"{where} backtick inside <<{tag} heredoc"


def _stub_systemctl(bin_dir: Path, runtime_root: Path) -> None:
    bin_dir.mkdir()
    stub = bin_dir / "systemctl"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        f'[ "${{XDG_RUNTIME_DIR:-}}" = "{runtime_root}/$(id -u)" ] && exit 0\n'
        'echo "Failed to connect to user scope bus via local transport" >&2\n'
        "exit 1\n"
    )
    stub.chmod(0o755)


def _run_helper(tmp_path: Path, *, make_run_dir: bool, call: str):
    runtime_root = tmp_path / "run-user"
    if make_run_dir:
        (runtime_root / str(os.getuid())).mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    _stub_systemctl(bin_dir, runtime_root)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "EMS_RUNTIME_DIR_ROOT": str(runtime_root),
    }
    script = f'set -euo pipefail\n. "{HELPER}"\n{call}\n'
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


def test_helper_finds_user_manager_without_login_env(tmp_path: Path):
    proc = _run_helper(
        tmp_path,
        make_run_dir=True,
        call='ems_systemd_user_ready && echo "XDG=$XDG_RUNTIME_DIR"',
    )
    assert proc.returncode == 0, proc.stderr
    assert f"XDG={tmp_path}/run-user/{os.getuid()}" in proc.stdout


def test_helper_explains_linger_when_no_user_manager(tmp_path: Path):
    proc = _run_helper(
        tmp_path,
        make_run_dir=False,
        call="ems_systemd_user_ready || { ems_systemd_user_help; exit 3; }",
    )
    assert proc.returncode == 3
    if os.getuid() != 0:
        assert "loginctl enable-linger" in proc.stderr
    else:
        assert "without sudo" in proc.stderr


def test_linux_scripts_use_the_helper():
    for name in ("install.sh", "restart.sh", "uninstall.sh"):
        assert "systemd-user.sh" in (SCRIPTS / name).read_text(), name


def test_install_restarts_linux_unit_not_only_enable_now():
    """enable --now is a no-op when the unit is already active; upgrade must bounce it."""
    text = (SCRIPTS / "install.sh").read_text()
    assert 'systemctl --user restart "$SERVICE_NAME"' in text
    # Still enable the unit so first install starts after reboot; do not rely on enable --now alone.
    assert 'systemctl --user enable "$SERVICE_NAME"' in text


# --- preflight: refuse root, catch files left behind by an earlier sudo run ---------------------
PREFLIGHT = SCRIPTS / "preflight.sh"


def _stub_id(bin_dir: Path, *, uid: int, name: str = "jack") -> None:
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "id"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1" in\n'
        f"  -u) echo {uid} ;;\n"
        f"  -un) echo {name} ;;\n"
        f"  -gn) echo {name} ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    stub.chmod(0o755)


def _run_preflight(tmp_path: Path, *, uid: int, call: str, extra_env: dict | None = None):
    bin_dir = tmp_path / "bin"
    _stub_id(bin_dir, uid=uid)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), **(extra_env or {})}
    script = f'set -euo pipefail\n. "{PREFLIGHT}"\n{call}\necho PASSED\n'
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


def test_preflight_refuses_root_and_names_the_sudo_user(tmp_path: Path):
    proc = _run_preflight(tmp_path, uid=0, call="ems_refuse_root", extra_env={"SUDO_USER": "jack"})
    assert proc.returncode == 1
    assert "PASSED" not in proc.stdout
    assert "Run it again as jack, without sudo" in proc.stderr


def test_preflight_root_override_for_containers(tmp_path: Path):
    proc = _run_preflight(
        tmp_path, uid=0, call="ems_refuse_root", extra_env={"EMS_ALLOW_ROOT": "1"}
    )
    assert proc.returncode == 0, proc.stderr
    assert "PASSED" in proc.stdout


def test_preflight_passes_when_everything_is_ours(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "node_modules" / ".bin").mkdir(parents=True)
    proc = _run_preflight(tmp_path, uid=os.getuid(), call=f'ems_check_ownership "{repo}"')
    assert proc.returncode == 0, proc.stderr


def test_preflight_lists_foreign_files_with_the_chown_fix(tmp_path: Path):
    # Pretend to be another uid: every file in the tree is then "someone else's".
    repo = tmp_path / "repo"
    (repo / "node_modules" / ".bin").mkdir(parents=True)
    (repo / "node_modules" / ".bin" / "baseline-browser-mapping").write_text("x")
    other = os.getuid() + 4242
    proc = _run_preflight(
        tmp_path, uid=other, call=f'ems_check_ownership "{repo}" "{tmp_path}/no-npm-cache"'
    )
    assert proc.returncode == 1
    assert "PASSED" not in proc.stdout
    assert "owned by another user" in proc.stderr
    assert f"sudo chown -R jack:jack {repo}" in proc.stderr
    assert "no-npm-cache" not in proc.stderr  # missing dirs are skipped, not chowned


def test_install_and_upgrade_run_the_preflight():
    for name in ("install.sh", "upgrade.sh"):
        text = (SCRIPTS / name).read_text()
        assert "ems_refuse_root" in text and "ems_check_ownership" in text, name
