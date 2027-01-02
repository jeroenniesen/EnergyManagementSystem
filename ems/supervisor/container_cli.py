"""Local operator interface for the managed container pilot."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import releases, updates
from .container import command, database, prepare, serve, status
from .docker import Blocked, Engine, Offline
from .protocol import lock


def socket_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / ".docker/run/docker.sock"
    user = Path(f"/run/user/{os.getuid()}/docker.sock")
    return user if user.is_socket() else Path("/var/run/docker.sock")


def main(argv: list[str]) -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    enroll = actions.add_parser("prepare")
    enroll.add_argument("--image", required=True, help="Local sha256 image ID")
    enroll.add_argument("--profile", choices=["isolated", "local"], default="isolated")
    for action in ("run", "status", "start", "restart", "stop", "retry", "recreate"):
        actions.add_parser(action)
    trust = actions.add_parser("trust")
    trust.add_argument(
        "--app-updates",
        action="store_true",
        help="Allow local EMS admins to schedule signed versions from Core",
    )
    trust.add_argument("--root", type=Path, required=True)
    trust.add_argument("--repository", required=True)
    trust.add_argument("--python", type=Path, required=True)
    preference = actions.add_parser("app-updates")
    preference.add_argument("permission", choices=("enable", "disable"))
    actions.add_parser("recovery")
    actions.add_parser("check")
    actions.add_parser("cancel")
    schedule = actions.add_parser("schedule")
    schedule.add_argument("--sequence", required=True, type=int)
    schedule.add_argument("--at", type=datetime.fromisoformat, help="Local ISO date and time")
    args = cli.parse_args(argv)
    if os.getuid() == 0 or sys.platform not in ("darwin", "linux"):
        cli.error("Use a non-root macOS or Linux service account")
    os.umask(0o077)
    home = Path.home() / (
        "Library/Application Support/EMS/Container"
        if sys.platform == "darwin"
        else ".local/share/ems/container"
    )
    try:
        if args.action == "prepare":
            prepare(home, Engine(socket_path()), args.image, args.profile)
        elif args.action == "recovery":
            from .recovery_server import run

            run(home)
            return
        elif args.action == "run":
            serve(home)
            return
        elif args.action == "trust":
            fd = lock(home / "supervisor.lock")
            try:
                with closing(database(home)) as db:
                    updates.initialize(db)
                releases.enroll(
                    home, args.repository, args.root, Path("tools/updates/verify.py"), args.python
                )
                if args.app_updates:
                    (home / "updates/app-approval").touch(mode=0o600, exist_ok=True)
            finally:
                os.close(fd)
        elif args.action == "app-updates":
            if not (home / "updates/trust.json").is_file():
                raise Blocked("trust_required")
            fd = lock(home / "maintenance.lock")
            try:
                marker = home / "updates/app-approval"
                if args.permission == "enable":
                    marker.touch(mode=0o600, exist_ok=True)
                else:
                    marker.unlink(missing_ok=True)
            finally:
                os.close(fd)
        elif args.action in ("schedule", "cancel", "check"):
            if not (home / "updates").is_dir():
                raise Blocked("trust_required")
            with closing(database(home)) as db:
                at = getattr(args, "at", None)
                updates.request(
                    db, args.action, getattr(args, "sequence", 0), int(at.timestamp()) if at else 0
                )
        elif args.action != "status":
            command(home, args.action)
        print(json.dumps(status(home)))
    except Blocked as error:
        cli.error(str(error))
    except Offline:
        cli.error("Local Docker Engine unavailable. Check status before retrying.")
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        cli.error(f"Container operation failed ({type(error).__name__})")
