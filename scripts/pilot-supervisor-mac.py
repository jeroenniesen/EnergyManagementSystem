"""Exercise a LaunchAgent in a disposable HOME without loading it into launchd."""

# ruff: noqa: E402
import asyncio
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

# Run with the project's venv after building the frontend. Never point at a real login.
if sys.platform != "darwin" or sys.prefix == sys.base_prefix:
    raise SystemExit("use the project's macOS venv")
if not Path("ems/web/static/dist/index.html").is_file():
    raise SystemExit("build the dashboard first")
sys.path.insert(0, str(Path.cwd()))
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.supervisor.mac import LABEL
from ems.supervisor.service import read_status

with tempfile.TemporaryDirectory() as td:
    home = Path(td).resolve()
    root = home / "EMS pilot"
    root.mkdir()
    assert root.is_relative_to(home)
    shutil.copytree(
        Path.cwd() / "ems",
        root / "ems",
        ignore=shutil.ignore_patterns(
            "frontend",
            "__pycache__",
            "tests",
            "data",
            "*.pyc",
            "node_modules",
            "*.sqlite*",
            "secrets",
            "*.local.yaml",
            ".env",
        ),
    )
    shutil.copytree(
        Path(sys.prefix),
        root / ".venv",
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pth"),
    )
    data = root / "ems/data"
    data.mkdir()
    db = str(data / "ems.sqlite")

    async def seed():
        store = HistoryStore(db)
        await store.init()
        await store.close()
        settings = SettingsStore(db)
        await settings.init()
        await settings.set_many(
            {"ev.circuit_a": 16, "ev.tibber_smart_charging": True, "prices.tibber_token": "test"}
        )
        await settings.close()

    asyncio.run(seed())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (root / "config.yaml").write_text(
        "dev: {mode: mock}\ncontrol: {dry_run: true}\nweb: {bind: 127.0.0.1, port: "
        + str(port)
        + "}\n"
    )
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    folder = home / "Library/Application Support/EMS/Supervisor"
    agent = agents / (LABEL + ".plist")
    old = plistlib.dumps(
        {
            "Label": LABEL,
            "WorkingDirectory": str(root),
            "ProgramArguments": ["uv", "run", "python", "-m", "ems.main"],
            "KeepAlive": True,
            "EnvironmentVariables": {"EMS_SUPERVISED": "1"},
        }
    )
    agent.write_bytes(old)
    (agents / (LABEL + ".watchdog.plist")).write_bytes(
        plistlib.dumps(
            {
                "Label": LABEL + ".watchdog",
                "WorkingDirectory": str(root),
                "ProgramArguments": [
                    "uv",
                    "run",
                    "--no-sync",
                    "--frozen",
                    "python",
                    "-m",
                    "ems.watchdog",
                    "--once",
                ],
            }
        )
    )
    env = {
        "PATH": os.defpath,
        "HOME": str(home),
        "EMS_SUPPLIER_PRESETS_OFFLINE": "1",
        "EMS_REMOTE_PORT": "off",
    }

    def cmd(action):
        subprocess.run(
            [str(root / ".venv/bin/python"), "-m", "ems.supervisor", action],
            cwd=root,
            check=True,
            env=env,
            timeout=140,
        )

    cmd("prepare")
    for index in (1, 2, 3):
        if index == 3:
            # Damage only the disposable staged dashboard. The original must still boot.
            html = folder / "core/ems/web/static/dist/index.html"
            html.chmod(0o600)
            html.write_text("changed")

        child = subprocess.Popen(
            plistlib.loads(agent.read_bytes())["ProgramArguments"], cwd=root, env=env
        )
        try:
            for _ in range(240):
                assert child.poll() is None, read_status(folder)
                try:
                    status = json.load(
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=3)
                    )
                except OSError:
                    time.sleep(0.25)
                    continue
                if status.get("status") == "ready":
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError(read_status(folder))
            time.sleep(0.8)
            state = read_status(folder)
            print(state, flush=True)
            assert (
                state["epoch"] == index
                and state["last_event"] == "core_started"
                and state["slot"] == ("legacy" if index == 3 else "native")
            )
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=45)
    assert (folder / "checkpoint/ems.sqlite").is_file()
    cmd("status")
    cmd("revert")
    assert agent.read_bytes() == old
    print("PASS: isolated conversion, 2 staged boots, verified original fallback, restore launcher")
