"""One local administrator, one read-only Tibber car. No OAuth secrets in responses."""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import HTTPException, Request, Response

from ems.link_vehicle import SCOPES
from ems.sources.vehicle import read_client
from ems.sources.vehicle_tibber import API, TOKEN, TibberVehicle, check_scope, observation
from ems.vehicles import failure
from ems.web.authz import Tier, effective_rank

CALLBACK = "http://localhost:8080/tibber-return.html"


def token():
    return secrets.token_urlsafe(32)


def require(ok, message="invalid_request", code=422):
    if not ok:
        raise HTTPException(code, message)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_:-]{1,256}", value))
    return value


async def get(client, suffix, grant):
    response = await client.get(
        API + suffix, headers={"Authorization": "Bearer " + grant["access_token"]}
    )
    return response.raise_for_status().json()


class Pairing:
    """One-use transaction. The handle never travels to Tibber, the verifier stays here."""

    def __init__(self, owner, client_id, monitor):
        self.owner = owner
        self.client_id = identifier(client_id)
        self.revision = monitor.revision
        self.handle = token()
        self.state = token()
        self.verifier = token()
        self.expiry = time.monotonic() + 600
        self.choices = {}
        self.grant = None

    def begin(self):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "scope": SCOPES,
                "redirect_uri": CALLBACK,
                "state": self.state,
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
            }
        )
        return {"flow": self.handle, "url": "https://thewall.tibber.com/connect/authorize?" + query}

    async def exchange(self, client, callback):
        require(isinstance(callback, str) and self.state)
        url = urlsplit(callback)
        require(url._replace(query="").geturl() == CALLBACK)
        params = parse_qs(url.query, max_num_fields=12)
        require(params.get("state") == [self.state], "wrong_session")
        self.state = None
        require("error" not in params, "denied", 409)
        require(len(params.get("code", [])) == 1)
        response = await client.post(
            TOKEN,
            data={
                "grant_type": "authorization_code",
                "code": params["code"][0],
                "client_id": self.client_id,
                "redirect_uri": CALLBACK,
                "code_verifier": self.verifier,
            },
        )
        tokens = response.raise_for_status().json()
        check_scope(tokens)
        grant = {
            "client_id": self.client_id,
            "pkce": True,
            "access_token": tokens["access_token"],
            "refresh_token": tokens["refresh_token"],
        }
        # Vehicles are shared across the user's homes. Only request the vehicle scope.
        homes = (await get(client, "/homes", grant))["homes"]
        require(homes, "no_home", 409)
        home = identifier(homes[0]["id"])
        devices = (await get(client, f"/homes/{home}/devices", grant))["devices"]
        for item in devices:
            info = item.get("info") or {}
            try:
                device = identifier(item.get("id"))
            except HTTPException:
                continue
            label = info.get("name") or info.get("model") or info.get("brand")
            self.choices[token()] = (
                device,
                str(label or f"Tibber · {len(self.choices) + 1}")[:100],
            )
        require(self.choices, "no_car", 409)
        self.grant = dict(grant, home_id=home)
        return {
            "flow": self.handle,
            "cars": [{"key": k, "name": label} for k, (_, label) in self.choices.items()],
        }

    async def select(self, client, choice, model):
        require(isinstance(choice, str) and choice in self.choices and self.grant)
        device, label = self.choices[choice]
        grant = dict(self.grant, device_id=device, name=label, car=model)
        TibberVehicle.validate(grant)
        data = await get(client, f"/homes/{grant['home_id']}/devices/{device}", grant)
        require(data.get("id") == device, "wrong_car", 409)
        try:
            level = observation(data, device)
        except (KeyError, ValueError, TypeError):
            raise HTTPException(409, "no_reading") from None
        require(level.reported_at <= datetime.now(UTC), "no_reading", 409)
        grant["reading"] = [level.pct, level.reported_at.isoformat()]
        return grant, level


def register(app, ctx, legacy, audit):
    pending = {}
    busy = asyncio.Lock()

    @app.post("/api/settings/tibber-vehicle")
    async def vehicle_link(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        principal = request.scope.get("auth_principal")
        require(not request.scope.get("ems_remote"), "local_admin", 403)
        if principal is not None:
            require(
                principal.kind != "device"
                and effective_rank(principal.role, principal.kind, principal.token_tier)
                >= int(Tier.ADMIN),
                "local_admin",
                403,
            )
            owner = (principal.user_id, principal.token_id)
        else:
            require(legacy(request), "local_admin", 403)
            owner = (0, 0)
        monitor = ctx.vehicle
        require(monitor and app.state.installation_live, "demo", 409)
        require(monitor.selection() == "tibber", "inactive", 409)
        try:
            require(request.headers.get("content-type", "").split(";")[0] == "application/json")
            raw = bytearray()
            async for chunk in request.stream():
                require(len(raw) + len(chunk) <= 8192, "too_large", 413)
                raw.extend(chunk)
            body = json.loads(raw)
            require(isinstance(body, dict))
            action = body.get("action")
        except (RecursionError, ValueError):
            raise HTTPException(422, "invalid_request") from None

        def status():
            return {**monitor.details(datetime.now(UTC)), "name": monitor.name}

        def current(revision):
            require(
                monitor.revision == revision
                and monitor.selection() == "tibber"
                and monitor.model_id == monitor.settings.get("ev.car_id"),
                "changed",
                409,
            )

        if action == "status":
            return status()
        current(body.get("revision"))
        require(not busy.locked(), "busy", 409)
        async with busy:
            if action == "check":
                if (
                    not monitor.last_check
                    or (datetime.now(UTC) - monitor.last_check).total_seconds() >= 15
                ):
                    await monitor.poll()
                return status()
            require(monitor.local is not None, "managed", 409)
            if action == "begin":
                flow = Pairing(owner, body.get("client_id"), monitor)
                pending[owner] = flow

                # Capture only the opaque handle. Never retain a cancelled grant for ten minutes.
                def expire(handle=flow.handle):
                    if getattr(pending.get(owner), "handle", None) == handle:
                        pending.pop(owner)

                asyncio.get_running_loop().call_later(600, expire)
                return flow.begin()
            grant = None
            if action != "disconnect":
                flow = pending.get(owner)
                require(
                    flow and flow.handle == body.get("flow") and time.monotonic() < flow.expiry,
                    "expired",
                    409,
                )
                current(flow.revision)
                if action == "cancel":
                    pending.pop(owner)
                    return status()
                try:
                    async with asyncio.timeout(18), read_client() as client:
                        if action == "exchange":
                            options = await flow.exchange(client, body.get("callback"))
                            require(time.monotonic() < flow.expiry, "expired", 409)
                            current(flow.revision)
                            return options
                        require(action == "select")
                        grant, level = await flow.select(
                            client, body.get("choice"), monitor.model_id
                        )
                except HTTPException:
                    raise
                except Exception as exc:
                    raise HTTPException(502, failure(exc)) from None
            async with monitor.lock:
                current(body.get("revision"))
                local = monitor.local
                try:
                    if grant:
                        require(time.monotonic() < flow.expiry, "expired", 409)
                        local.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        local.save(grant)
                    else:
                        local.path.unlink(missing_ok=True)
                except (OSError, ValueError, RuntimeError):
                    raise HTTPException(503, "storage") from None
                pending.clear()
                local._pending = None
                monitor.reader = None
                monitor.configure()
                if grant:
                    monitor.accept(level)
                    monitor.last_check = datetime.now(UTC)
            if audit:
                await audit.append(
                    datetime.now(UTC).isoformat(),
                    "config_change",
                    "Tibber vehicle connected" if grant else "Tibber vehicle disconnected",
                    {"actor": getattr(principal, "username", None)},
                )
            return status()
