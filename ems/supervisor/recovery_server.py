"""One local operator, one ephemeral loopback port. No account or Core dependency."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from . import container, recovery
from . import recovery_view as view
from .docker import Blocked

LIFE = 15 * 60


def report(home: Path) -> dict:
    result = {
        "available": False,
        "idle": False,
        "stopped": False,
        "label": "Status onbekend",
        "hint": "Controleer of Docker en de lokale Supervisor bereikbaar zijn.",
    }
    try:
        state = container.status(home)
        update = state.get("updates") or {}
        result["idle"] = update.get("phase", "idle") == "idle"
        result["last_check"] = state["last_check_unix"]
        result["starts"] = state["epoch"]
        result["profile"] = state["profile"]
        result["phase"] = update.get("phase", "idle")
        with closing(container.database(home)) as db:
            cid = db.execute("SELECT cid FROM controller").fetchone()[0]
            current, prior = db.execute("SELECT current_key,previous FROM updates").fetchone()
            result["rollback_available"] = bool(
                current and prior and json.loads(prior).get("successor") == current
            )
        item = container.runtime(home).inspect(cid)
        if not item:
            raise Blocked("container_missing")
        status = item["State"]["Status"]
        if (
            state["last_event"] == "start_limit"
            and status == "exited"
            and state["desired"] == "running"
        ):
            result.update(
                label="Opstarten gepauzeerd",
                can_stop=True,
                hint=(
                    "De startlimiet is bereikt. Kies EMS stoppen, bewaar de gegevens "
                    "en controleer de oorzaak op deze computer. Start geen tweede installatie."
                ),
            )
            return result
        result["available"] = True
        result["initialized"] = status != "created"
        if result["phase"] in ("committed", "returning"):
            result.update(
                can_stop=state["desired"] != "stopped",
                label="Opstart nog niet bevestigd",
                hint=(
                    "Stop EMS voor herstel. De Supervisor controleert eerst of Core gestopt is."
                    if state["desired"] != "stopped"
                    else "Wacht op de Supervisor en vernieuw de status."
                ),
            )
        elif not result["idle"]:
            result.update(
                label="Onderhoud gepland of bezig",
                hint=(
                    "Wacht tot de updateproef is afgesloten. Start geen tweede EMS."
                    if result["phase"] in ("draining", "trial", "rollback")
                    else "Rond de update af of annuleer de planning in de Supervisor."
                ),
            )
        elif state["desired"] == "stopped" and status in ("exited", "created"):
            result.update(
                stopped=True, label="Gestopt" if status == "exited" else "Nieuwe installatie"
            )
        elif status == "running":
            result.update(
                label="Actief"
                if item["State"].get("Health", {}).get("Status") == "healthy"
                else "Nog niet gereed",
                hint="Stop EMS vóór een back-up of herstel. De metingen pauzeren dan.",
            )
        else:
            result.update(
                label="Wacht op de Supervisor",
                hint="Kies EMS stoppen om automatisch herstarten te pauzeren.",
            )
    except Exception:
        result.update(available=False, label="Installatie niet bereikbaar")
    return result


class Portal(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, home: Path, folder: Path, terminal):
        self.home = home
        self.upload = folder / "import.emsbackup"
        self.terminal = terminal
        self.serial = threading.Lock()
        self.until = time.monotonic() + LIFE
        self.login = secrets.token_urlsafe(18)
        self.session = ""
        self.code = ""
        self.fails = 0
        self.approved: dict | None = None
        self.download: Path | None = None
        self.key: bytes | None = None
        self.challenge_until = 0.0
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def handle_error(self, request, client_address):
        # Never log a submitted URL, file, exception payload or credential.
        pass

    def challenge(self, action: str):
        self.code = secrets.token_urlsafe(12)
        self.challenge_until = time.monotonic() + 180
        self.terminal(action + " · Bevestigingscode (3 minuten geldig) " + self.code)

    def clear(self):
        self.code = ""
        self.key = None
        self.approved = None
        self.upload.unlink(missing_ok=True)

    def authorized(self, value: str) -> bool:
        return bool(self.session and secrets.compare_digest(value.encode(), self.session.encode()))

    def reject(self):
        self.fails += 1
        if self.fails >= 5:
            self.until = 0
        raise Blocked("denied")


class Handler(BaseHTTPRequestHandler):
    server: Portal

    def setup(self):
        self.request.settimeout(12)
        super().setup()

    def log_message(self, *args):
        pass

    def headers_for(self, status: int, kind: str, length: int, nonce: str = ""):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; script-src 'nonce-{nonce}'; "
            f"style-src 'nonce-{nonce}'; frame-ancestors 'none'; form-action 'self'; "
            "connect-src 'self'; base-uri 'none'",
        )

    def page(self, body: str, status: int = 200):
        nonce = secrets.token_urlsafe(18)
        data = view.page(body, nonce)
        self.headers_for(status, "text/html; charset=utf-8", len(data), nonce)
        self.end_headers()
        self.wfile.write(data)

    def valid(self):
        return (
            self.headers.get_all("Host") == [self.server.host]
            and time.monotonic() < self.server.until
        )

    def do_GET(self):
        if self.path != "/" or not self.valid():
            self.send_error(404)
            return
        self.page(view.login())

    def do_POST(self):
        portal = self.server
        if (
            not self.valid()
            or self.headers.get_all("Origin") != [portal.origin]
            or self.headers.get("Transfer-Encoding")
            or len(self.headers.get_all("Content-Length", [])) != 1
        ):
            self.send_error(403)
            return
        with portal.serial:
            fields: dict[str, str] = {}
            try:
                if not self.valid():
                    raise Blocked("denied")
                length = int(self.headers["Content-Length"])
                if self.path == "/upload":
                    if (
                        not portal.authorized(self.headers.get("X-EMS-Session", ""))
                        or self.headers.get_content_type() != "application/octet-stream"
                        or not 1 <= length <= recovery.MAX_FILE
                    ):
                        raise Blocked("denied")
                    portal.clear()
                    if shutil.disk_usage(portal.upload.parent).free < length + 64 * 1024**2:
                        raise Blocked("disk")
                    with portal.upload.open("xb") as file:
                        while length:
                            chunk = self.rfile.read(min(length, 1024**2))
                            if not chunk:
                                raise Blocked("upload")
                            file.write(chunk)
                            length -= len(chunk)
                    self.send_response(204)
                    self.end_headers()
                    return
                if (
                    self.headers.get_content_type() != "application/x-www-form-urlencoded"
                    or not 0 <= length <= 2048
                ):
                    raise Blocked("denied")
                form = parse_qs(self.rfile.read(length).decode(), max_num_fields=6)
                fields = {key: values[0] for key, values in form.items() if len(values) == 1}
                if self.path == "/login":
                    if not portal.login or not secrets.compare_digest(
                        fields.get("code", "").encode(), portal.login.encode()
                    ):
                        portal.reject()
                    portal.session = secrets.token_urlsafe(32)
                    portal.login = ""
                elif not portal.authorized(fields.get("session", "")):
                    raise Blocked("denied")
                self.action(fields)
            except Exception:
                if self.path == "/login":
                    self.page(view.notice("Ongeldige of verlopen code.", True) + view.login(), 403)
                elif portal.authorized(fields.get("session", "")):
                    portal.clear()
                    self.overview(
                        "Niet gelukt. Controleer de code, het bestand en de vrije ruimte. "
                        "Controleer ook of EMS volledig is gestopt.",
                        True,
                    )
                else:
                    self.send_error(403)

    def overview(self, message="", error=False):
        portal = self.server
        self.page(
            (view.notice(message, error) if message else "")
            + view.overview(portal.session, report(portal.home), bool(portal.download))
        )

    def action(self, fields):
        p = self.server
        if self.path in ("/login", "/refresh"):
            p.clear()
            self.overview()
        elif self.path == "/logout":
            p.clear()
            p.session = ""
            p.until = 0
            self.page("<h1>Herstel afgesloten</h1><p>Je kunt dit venster sluiten.</p>")
        elif self.path == "/diagnostics":
            data = json.dumps(report(p.home), ensure_ascii=False, indent=2).encode()
            self.headers_for(200, "application/json", len(data))
            self.send_header("Content-Disposition", 'attachment; filename="ems-diagnose.json"')
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/download" and p.download:
            with p.download.open("rb") as file:
                self.headers_for(200, "application/octet-stream", os.fstat(file.fileno()).st_size)
                self.send_header("Content-Disposition", f'attachment; filename="{p.download.name}"')
                self.end_headers()
                shutil.copyfileobj(file, self.wfile)
        elif self.path in ("/start", "/stop"):
            p.clear()
            state = report(p.home)
            if (
                not state["available"]
                or not (state["idle"] or (self.path == "/stop" and state.get("can_stop")))
                or state["stopped"] != (self.path == "/start")
            ):
                raise Blocked("refresh_required")
            container.command(p.home, self.path[1:])
            self.overview("Verzoek opgeslagen. Vernieuw de status zodra de Supervisor draait.")
        elif self.path == "/export-code":
            p.clear()
            p.challenge("Back-up maken")
            self.page(view.confirm(p.session, None))
        elif self.path == "/rollback":
            p.clear()
            key = secrets.token_bytes(32)
            p.approved = recovery.preview_rollback(p.home, p.upload, key)
            p.key = key
            p.challenge("Vorige EMS-versie terugzetten")
            self.page(view.confirm(p.session, p.approved["info"]))
        elif self.path == "/preview":
            raw = fields.get("key", "")
            if not re.fullmatch("[a-zA-Z0-9_-]{43}", raw):
                raise Blocked("bad_key")
            key = base64.urlsafe_b64decode(raw + "=")
            if base64.urlsafe_b64encode(key).decode().rstrip("=") != raw:
                raise Blocked("bad_key")
            p.approved = recovery.preview(p.home, p.upload, key)
            p.key = key
            p.challenge("Gegevens herstellen")
            self.page(view.confirm(p.session, p.approved["info"]))
        elif self.path == "/apply":
            if (
                not p.code
                or time.monotonic() >= p.challenge_until
                or not secrets.compare_digest(p.code.encode(), fields.get("code", "").encode())
            ):
                p.reject()
            p.code = ""
            if p.approved and p.key:
                rollback = "previous" in p.approved
                if fields.get("confirm") != ("TERUG" if rollback else "HERSTEL"):
                    raise Blocked("confirmation_required")
                recovery.restore(p.home, p.upload, p.key, p.approved)
                p.clear()
                self.overview(
                    "Herstel voltooid. Start EMS wanneer je klaar bent. "
                    "De regeling blijft in meekijkmodus."
                )
            else:
                key = secrets.token_bytes(32)
                p.download = recovery.export(p.home, key)
                p.terminal(
                    f"Herstelsleutel voor {p.download.name} (bewaar apart) "
                    + base64.urlsafe_b64encode(key).decode().rstrip("=")
                )
                self.overview(
                    "Back-up gecontroleerd. Bewaar de sleutel uit de terminal apart "
                    "en download het bestand naar een andere schijf."
                )
        else:
            self.send_error(404)


def run(home: Path):
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        raise Blocked("interactive_terminal_required")
    with tempfile.TemporaryDirectory(dir=home) as tmp, Portal(home, Path(tmp), print) as portal:
        print("Open lokaal", portal.origin)
        print("Eenmalige toegangscode (15 minuten geldig)", portal.login)
        portal.timeout = 0.5
        try:
            while time.monotonic() < portal.until:
                portal.handle_request()
        except KeyboardInterrupt:
            pass
