"""Local operator interface for the managed container pilot."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from .container import command, prepare, serve, status
from .docker import Blocked, Engine, Offline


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
        elif args.action == "run":
            serve(home)
            return
        elif args.action != "status":
            command(home, args.action)
        print(json.dumps(status(home)))
    except Blocked as error:
        cli.error(str(error))
    except Offline:
        cli.error("Local Docker Engine unavailable. Check status before retrying.")
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        cli.error(f"Container operation failed ({type(error).__name__})")
