"""Install next-login supervision for the existing standard macOS LaunchAgent.

No launchctl unload/kickstart: do not interrupt a running control loop. Both launchers use
the same job label, working directory and persistent data. The watchdog remains independent.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path
from xml.parsers.expat import ExpatError

from .native import Native, digest, exclude, original_id, sync_directory
from .service import initialize

LABEL = "com.jeroenniesen.ems"


def replace(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def build_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "x") as archive:
        for module in Path(__file__).parent.glob("*.py"):
            archive.write(module, f"manager/{module.name}")
        archive.writestr("__main__.py", "from manager.__main__ import main\nmain()\n")


def stage(root: Path, slot: Path, packages: Path) -> None:
    """Snapshot application and dependencies separately from config, DB and keys."""
    slot.mkdir()
    shutil.copytree(
        root / "ems",
        slot / "ems",
        symlinks=True,
        ignore=lambda path, names: exclude(Path(path).relative_to(root / "ems"), names),
    )
    shutil.copytree(
        packages,
        slot / "packages",
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pth"),
    )
    if original_id(root) != original_id(slot):
        raise ValueError("source changed while staging")
    digest(slot)


# Through v0.51.0 install.sh emitted an illegal XML comment immediately before the
# watchdog arguments. Match only that literal block, never strip comments generally.
_LEGACY_ARRAY = (
    b"  <array>\n"
    b"    <!-- --no-sync --frozen: a tick must never (re)install packages "
    b"into the venv EMS runs from,\n"
    b"         nor re-lock uv.lock. -->\n"
)


class InvalidLaunchAgent(ValueError):
    """The service or watchdog plist could not be decoded."""


def _read_agent(data: bytes, *, watchdog: bool = False) -> dict:
    try:
        try:
            agent = plistlib.loads(data)
        except ExpatError:
            if not watchdog or data.count(_LEGACY_ARRAY) != 1:
                raise
            agent = plistlib.loads(data.replace(_LEGACY_ARRAY, b"  <array>\n", 1))
        if not isinstance(agent, dict):
            raise ValueError
        return agent
    except (
        ExpatError,
        plistlib.InvalidFileException,
        ValueError,
        TypeError,
        LookupError,
    ):
        raise InvalidLaunchAgent(
            "invalid_watchdog_plist" if watchdog else "invalid_service_plist"
        ) from None


def validate(root: Path, plist: bytes, watchdog: bytes) -> None:
    service = _read_agent(plist)
    monitor = _read_agent(watchdog, watchdog=True)
    args = service["ProgramArguments"]
    env = service["EnvironmentVariables"]
    if (
        service["Label"] != LABEL
        or not service["KeepAlive"]
        or args[1:] != ["run", "python", "-m", "ems.main"]
        or service["WorkingDirectory"] != str(root)
        or set(env) - {"PATH", "EMS_LOG_FILE", "EMS_SUPERVISED"}
        or env.get("EMS_SUPERVISED") != "1"
        or monitor["Label"] != LABEL + ".watchdog"
        or monitor["WorkingDirectory"] != str(root)
        or monitor["ProgramArguments"][1:]
        != ["run", "--no-sync", "--frozen", "python", "-m", "ems.watchdog", "--once"]
        or set(monitor.get("EnvironmentVariables", {})) - {"PATH"}
    ):
        raise ValueError("nonstandard LaunchAgent")
    from ems.runtime.supervisor_probe import check_copy

    if os.environ.get("EMS_SECRET_KEY") or os.environ.get("EMS_DB_PATH"):
        raise ValueError("custom environment not supported")
    db = root / "ems/data/ems.sqlite"
    if (
        not db.is_file()
        or db.resolve() != db
        or Path(f"{db}.restore").exists()
        or (root / "config.yaml").is_symlink()
    ):
        raise ValueError("invalid paths or pending restore")
    check_copy(db.parent, root / "config.yaml")
    if (root / ".git").exists():
        changes = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=root,
        )
        if any(row not in (b" M config.yaml", b"M  config.yaml") for row in changes.splitlines()):
            raise ValueError("local code modifications")


def prepare(root: Path, home: Path, agent: Path, *, install: bool) -> None:
    if Path(sys.prefix) != root / ".venv":
        raise RuntimeError("run with the installation's .venv/bin/python")
    if home.exists():
        raise ValueError("already prepared")
    previous = agent.read_bytes()
    watchdog = agent.with_name(LABEL + ".watchdog.plist").read_bytes()
    validate(root, previous, watchdog)
    home.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=home.parent) as temp:
        work = Path(temp) / "manager"
        work.mkdir(mode=0o700)
        build_zip(work / "supervisor.pyz")
        slot = work / "core"
        stage(root, slot, Path(sysconfig.get_path("purelib")))
        host = Native(root, slot)
        host.probe()
        # Verify the runtime used by launchd independently of the Core venv.
        python = str(Path(sys.executable).resolve())
        subprocess.run(
            [python, "-I", "-S", str(work / "supervisor.pyz"), "self-test"], check=True, timeout=15
        )
        if not install:
            return
        initialize(work, digest(slot))
        replace(work / "original.id", original_id(slot).encode())
        for item in slot.rglob("*"):
            item.chmod(item.stat().st_mode & 0o555)
        slot.chmod(0o500)
        service = plistlib.loads(previous)
        service["ProgramArguments"] = [python, "-I", "-S", str(home / "supervisor.pyz"), "run"]
        service["ExitTimeOut"] = 180
        # The child retains its owner lock if launchd restarts only the parent.
        service["AbandonProcessGroup"] = True
        service["KeepAlive"] = {"SuccessfulExit": False}
        service["ThrottleInterval"] = 30
        managed = plistlib.dumps(service)
        replace(work / "previous.plist", previous)
        replace(work / "managed.plist", managed)
        replace(work / "root", str(root).encode())
        if agent.read_bytes() != previous:
            raise ValueError("LaunchAgent changed")
        os.rename(work, home)
        sync_directory(home.parent)
        # Last operation. If interrupted before this point the old agent still boots.
        replace(agent, managed)


def revert(home: Path, agent: Path) -> None:
    previous = (home / "previous.plist").read_bytes()
    if agent.read_bytes() not in (previous, (home / "managed.plist").read_bytes()):
        raise ValueError("LaunchAgent changed")
    replace(agent, previous)
