"""Operator-only CLI. Nothing is installed by a normal release or upgrade."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from .mac import LABEL, prepare, revert
from .native import Native
from .service import read_status, serve


def main() -> None:
    if sys.argv[1:2] == ["container"]:
        from .container_cli import main as container_main

        container_main(sys.argv[2:])
        return
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["check", "prepare", "status", "revert", "run", "self-test"])
    action = cli.parse_args().action
    if action == "self-test":
        return
    if sys.platform != "darwin" or os.getuid() == 0:
        cli.error("macOS login user required")
    os.umask(0o077)
    home = Path.home() / "Library/Application Support/EMS/Supervisor"
    agent = Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
    try:
        if action in ("prepare", "check"):
            prepare(Path.cwd(), home, agent, install=action == "prepare")
            print("Scheduled for next login." if action == "prepare" else "Trial passed.")
        elif action == "revert":
            revert(home, agent)
            print("Original service scheduled for next login. Data unchanged.")
        elif action == "status":
            print(json.dumps(read_status(home)))
        else:
            root = Path((home / "root").read_text())
            if root != Path.cwd() or Path(sys.argv[0]) != home / "supervisor.pyz":
                cli.error("only the installed LaunchAgent may run the service")
            serve(home, Native(root, home / "core"))
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        RuntimeError,
        KeyError,
        subprocess.SubprocessError,
    ) as error:
        cli.error(f"supervisor {action} failed ({type(error).__name__})")


if __name__ == "__main__":
    main()
