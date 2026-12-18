"""One-time, local Tibber vehicle authorization. Run python -m ems.link_vehicle --help."""

import argparse
import asyncio
import base64
import hashlib
import secrets
import time
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from ems.sources.vehicle import read_client
from ems.sources.vehicle_tibber import API, SCOPE, TOKEN, check_scope, save_grant

CALLBACK = "http://localhost:8769/callback"
SCOPES = f"openid offline_access data-api-user-read data-api-homes-read {SCOPE}"


def authorize(client_id, verifier):
    state = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    code = None

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The URL contains an authorization code.

        def do_GET(self):
            nonlocal code
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            if (
                self.headers.get("Host") != "localhost:8769"
                or url.path != "/callback"
                or params.get("state") != [state]
                or len(params.get("code", [])) != 1
            ):
                self.send_error(400)
                return
            code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to EMS in your terminal to select your car.")

    with HTTPServer(("127.0.0.1", 8769), Callback) as server:
        server.timeout = 2
        print("Open op deze computer https://thewall.tibber.com/connect/authorize?" + query)
        deadline = time.monotonic() + 300
        while not code and time.monotonic() < deadline:
            server.handle_request()
    if not code:
        raise TimeoutError
    return code


def select(items, label):
    if not items:
        raise ValueError("No matching items")
    for number, item in enumerate(items, 1):
        print(number, ascii(str(label(item))))
    choice = int(input("Kies een nummer "))
    if not 1 <= choice <= len(items):
        raise ValueError("Invalid choice")
    return items[choice - 1]["id"]


async def link(client, path, client_id, secret, code, verifier):
    response = await client.post(
        TOKEN,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": client_id,
            "client_secret": secret,
            "code_verifier": verifier,
        },
    )
    tokens = response.raise_for_status().json()
    check_scope(tokens)
    headers = {"Authorization": "Bearer " + tokens["access_token"]}
    homes = await client.get(API + "/homes", headers=headers)
    home = select(homes.raise_for_status().json()["homes"], lambda h: h["name"])
    devices = await client.get(f"{API}/homes/{home}/devices", headers=headers)
    device = select(devices.raise_for_status().json()["devices"], lambda d: d["info"]["name"])
    grant = {
        "client_id": client_id,
        "client_secret": secret,
        "home_id": home,
        "device_id": device,
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
    }
    save_grant(path, grant)


async def main():
    parser = argparse.ArgumentParser(
        description="Koppel één auto via de Tibber Data API. Redirect " + CALLBACK
    )
    parser.add_argument(
        "grant", type=Path, help="Nieuw bestand in een privémap buiten de EMS-installatie"
    )
    path = parser.parse_args().grant.expanduser().absolute()
    if path.exists() or path.is_symlink() or not path.parent.is_dir():
        parser.error("Kies een nieuw bestand in een bestaande privémap.")
    client_id = input("Tibber Data API client ID ").strip()
    secret = getpass("Client secret ").strip()
    verifier = secrets.token_urlsafe(64)
    try:
        code = authorize(client_id, verifier)
        async with read_client() as client:
            await link(client, path, client_id, secret, code, verifier)
    except (OSError, httpx.HTTPError, ValueError, TypeError, KeyError):
        parser.error("Koppelen mislukt. Controleer de toestemming en of de auto in Tibber staat.")
    print("Gekoppeld. Gebruik EMS_EV_TIBBER_GRANT=" + str(path))


if __name__ == "__main__":
    asyncio.run(main())
