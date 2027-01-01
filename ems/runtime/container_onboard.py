"""One-time local admin enrollment through Core's existing loopback-only endpoint."""

import getpass
import http.client
import json
import os
import sys


def main() -> None:
    if (
        not sys.stdin.isatty()
        or os.environ.get("EMS_CONTAINER_MANAGED") != "1"
        or os.environ.get("EMS_CONFIG_PATH") != "/app/scripts/container-watch.yaml"
    ):
        raise SystemExit("Use an interactive terminal inside the local managed Core.")
    name = input("Admin username: ")
    password = getpass.getpass("Password (10+ characters, include a letter and digit): ")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords differ.")
    connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=15)
    try:
        connection.request(
            "POST",
            "/api/auth/onboard",
            json.dumps({"username": name, "password": password}),
            {"Content-Type": "application/json"},
        )
        if connection.getresponse().status not in (200, 201):
            raise SystemExit("Enrollment refused. Check account policy and onboarding status.")
    except (OSError, http.client.HTTPException):
        raise SystemExit("Core unavailable. Check status and try again.") from None
    finally:
        connection.close()
    print("Admin created. Request a container restart to enable the local dashboard.")


if __name__ == "__main__":
    main()
