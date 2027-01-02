"""One local administrator, one read-only Tibber car. No OAuth secrets in responses."""

import asyncio
import base64
import hashlib
import ipaddress
import json
import re
import secrets
import time
from contextlib import suppress
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import HTTPException, Request, Response

from ems.remote.relay_client import DEFAULT_RELAY, RelayError
from ems.sources.tibber_inventory import inventory
from ems.sources.vehicle import read_client
from ems.sources.vehicle_tibber import (
    SCOPES,
    TOKEN,
    USER_AGENT,
    TibberVehicle,
    check_scope,
    observation,
    vehicle_get,
)
from ems.vehicles import failure
from ems.web.authz import Tier, effective_rank

CALLBACK = "http://localhost:8080/tibber-return.html"


RELAY = f"https://{DEFAULT_RELAY}/v1/tibber"
RELAY_CALLBACK = RELAY + "/return"
PICKUP_INTERVAL = 3
PICKUP_BACKOFF = 30


def enrolled(manager):
    if manager:
        try:
            entry = manager.state.load()
        except (ValueError, RuntimeError, OSError):
            return None
        if entry and entry.enabled and entry.relay_hostname == DEFAULT_RELAY:
            return entry
    return None


async def handoff(manager, data):
    entry = enrolled(manager)
    require(entry, "relay_unavailable", 409)
    try:
        async with asyncio.timeout(8):
            return await manager.client(entry.relay_hostname).tibber_handoff(
                data, mini_id=entry.mini_id, key=manager.state.relay_key()
            )
    except RelayError as exc:
        if exc.code == "gone":
            raise HTTPException(409, "expired") from None
        if exc.code == "rate_limited":
            raise HTTPException(429, "relay_limited") from None
        raise HTTPException(503, "relay_unavailable") from None
    except (TimeoutError, OSError, ValueError):
        raise HTTPException(503, "relay_unavailable") from None


def token():
    return secrets.token_urlsafe(32)


def require(ok, message="invalid_request", code=422):
    if not ok:
        raise HTTPException(code, message)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_:-]{1,256}", value))
    return value


async def get(client, suffix, grant):
    response = await vehicle_get(client, suffix, grant["access_token"])
    return response.raise_for_status().json()


def can_submit_secret(request):
    # The original permission is only for TLS or direct loopback. Older clients
    # must not silently opt into the separate LAN HTTP flow.
    if request.url.scheme == "https":
        return True
    if not request.client or request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
        return False
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        return False


_LAN_NETWORKS = tuple(
    ipaddress.ip_network(block)
    for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def _lan_address(ip):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_link_local or any(ip in block for block in _LAN_NETWORKS)


def allow_http_secret(request):
    # Use the socket peer, never forwarding headers. A local name alone is
    # insufficient. The route has already excluded remote and device sessions.
    if request.url.scheme != "http" or not request.client:
        return False
    try:
        peer = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    if not (_lan_address(peer) or peer.is_loopback):
        return False
    host = (request.url.hostname or "").rstrip(".")
    try:
        return _lan_address(ipaddress.ip_address(host))
    except ValueError:
        return host.endswith(".local")


def token_failure(response, *, sent_secret):
    # Only expose known categories. OAuth error descriptions can echo credentials.
    if response.status_code == 429:
        return "exchange_limited"
    if response.status_code not in (400, 401, 403):
        return "exchange_failed"
    with suppress(ValueError, RecursionError):
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if error == "invalid_client":
                return "client_rejected" if sent_secret else "client_without_secret"
            if error == "unauthorized_client":
                return "client_not_allowed"
            if error == "invalid_scope":
                return "permission_missing"
            if error == "invalid_grant":
                return "invalid_grant"
    return "consent_failed"


class Pairing:
    """One-use transaction. The handle never travels to Tibber, the verifier stays here."""

    def __init__(self, owner, client_id, monitor, client_secret=None):
        self.owner = owner
        self.client_id = identifier(client_id)
        self.client_secret = client_secret
        self.revision = monitor.revision
        self.handle = token()
        self.state = token()
        self.verifier = token()
        self.expiry = time.monotonic() + 600
        self.choices = {}
        self.grant = None
        self.redirect = CALLBACK
        self.check = None
        self.pickup = None
        self.issue = None
        self.challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )

    async def begin_relay(self, manager):
        session = await handoff(
            manager,
            {
                "action": "start",
                "challenge": self.challenge,
                "client_id": self.client_id,
            },
        )
        require(
            isinstance(session, dict)
            and all(
                isinstance(session.get(k), str) and re.fullmatch(r"[a-zA-Z0-9_-]{43}", session[k])
                for k in ("state", "ticket")
            ),
            "relay_unavailable",
            503,
        )
        require(
            isinstance(session.get("check"), str) and re.fullmatch(r"[0-9]{6}", session["check"]),
            "relay_unavailable",
            503,
        )
        self.redirect = RELAY_CALLBACK
        self.state = session["state"]
        self.check = session["check"]
        return {
            "flow": self.handle,
            "relay": True,
            "check": session["check"],
            "url": RELAY + "/start?" + urlencode({k: session[k] for k in ("state", "ticket")}),
        }

    def begin(self):
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "scope": SCOPES,
                "redirect_uri": CALLBACK,
                "state": self.state,
                "code_challenge": self.challenge,
                "code_challenge_method": "S256",
            }
        )
        return {"flow": self.handle, "url": "https://thewall.tibber.com/connect/authorize?" + query}

    async def exchange(self, client, callback):
        require(self.redirect == CALLBACK and isinstance(callback, str))
        require(self.state, "consent_failed")
        try:
            url = urlsplit(callback.strip())
            params = parse_qs(url.query, max_num_fields=12, keep_blank_values=True)
        except ValueError:
            raise HTTPException(422, "invalid_callback") from None
        require(url._replace(query="").geturl() == CALLBACK and params, "invalid_callback")
        require(params.get("state") == [self.state], "wrong_session")
        if "error" in params:
            self.state = None
            raise HTTPException(409, "denied")
        require(len(params.get("code", [])) == 1 and params["code"][0], "invalid_callback")
        return await self.redeem(client, params["code"][0])

    async def release(self, manager, state):
        with suppress(HTTPException, TimeoutError):
            async with asyncio.timeout(2):
                await handoff(manager, {"action": "cancel", "state": state})

    def stop(self):
        if self.pickup and not self.pickup.done():
            self.pickup.cancel()

    async def watch(self, manager, monitor):
        # The browser can be suspended during consent. Only this Mini task may
        # collect a code. It never saves a grant or chooses a car.
        receipt = token()
        delay = PICKUP_INTERVAL
        while self.state and time.monotonic() < self.expiry:
            await asyncio.sleep(delay)
            if monitor.revision != self.revision or monitor.selection() != "tibber":
                self.issue = (409, "changed")
                await self.release(manager, self.state)
                return
            state = self.state
            try:
                reply = await handoff(
                    manager, {"action": "poll", "state": state, "receipt": receipt}
                )
                delay = PICKUP_INTERVAL
                if reply.get("waiting") is True:
                    continue
                try:
                    if reply.get("denied") is True:
                        self.state = None
                        raise HTTPException(409, "denied")
                    require(isinstance(reply.get("code"), str) and reply["code"], "expired", 409)
                    require(
                        time.monotonic() < self.expiry and monitor.revision == self.revision,
                        "expired",
                        409,
                    )
                    async with asyncio.timeout(18), read_client() as client:
                        await self.redeem(client, reply["code"])
                finally:
                    await self.release(manager, state)
                return
            except HTTPException as exc:
                if self.state and exc.detail in ("relay_unavailable", "relay_limited"):
                    delay = PICKUP_BACKOFF if exc.detail == "relay_limited" else min(delay * 2, 15)
                    continue
                self.issue = (exc.status_code, exc.detail)
                return
            except Exception as exc:
                self.issue = (502, self.discovery_error(exc))
                return

    def discovery_error(self, exc):
        if not self.grant:
            return "exchange_failed"
        reason = failure(exc)
        if reason == "authorization":
            return "permission_missing"
        return "discovery_" + (reason if reason in ("limited", "offline") else "invalid")

    def poll(self):
        # UI checks never trigger a relay request or wait for Tibber.
        require(self.pickup, "expired", 409)
        if self.issue:
            raise HTTPException(*self.issue)
        if not self.pickup.done():
            return {"waiting": True, "flow": self.handle, "relay": True, "check": self.check}
        require(self.choices, "expired", 409)
        return self.options()

    async def redeem(self, client, code):
        self.state = None
        credentials = {"client_secret": self.client_secret} if self.client_secret else {}
        self.client_secret = None
        response = await client.post(
            TOKEN,
            headers={"User-Agent": USER_AGENT},
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": self.client_id,
                "redirect_uri": self.redirect,
                "code_verifier": self.verifier,
                **credentials,
            },
        )
        if not response.is_success:
            raise HTTPException(
                409 if response.status_code in (400, 401, 403) else 502,
                token_failure(response, sent_secret=bool(credentials)),
            )
        tokens = response.json()
        try:
            check_scope(tokens)
        except ValueError:
            raise HTTPException(502, "permission_missing") from None
        require(
            tokens.get("refresh_token") and tokens.get("access_token"), "permission_missing", 502
        )
        # Keep consent through temporary discovery errors. Never redeem the code twice.
        self.grant = {
            "client_id": self.client_id,
            "pkce": True,
            **credentials,
            "access_token": tokens["access_token"],
            "refresh_token": tokens["refresh_token"],
        }
        return await self.discover(client)

    async def discover(self, client):
        grant = self.grant
        require(grant, "expired", 409)
        if self.choices:
            return self.options()
        choices = {}
        # Vehicles are shared across the user's homes. Only request the vehicle scope.
        homes = (await get(client, "/homes", grant))["homes"]
        require(homes, "no_home", 409)
        try:
            home = identifier(homes[0]["id"])
        except HTTPException:
            raise HTTPException(502, "discovery_invalid") from None
        devices = (await get(client, f"/homes/{home}/devices", grant))["devices"]
        for item in devices:
            info = item.get("info") or {}
            try:
                device = identifier(item.get("id"))
            except HTTPException:
                continue
            label = info.get("name") or info.get("model") or info.get("brand")
            choices[token()] = (
                device,
                str(label or f"Tibber · {len(choices) + 1}")[:100],
            )
        require(choices, "no_car", 409)
        self.choices = choices
        self.grant = dict(grant, home_id=home)
        return self.options()

    def options(self):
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
        return grant, level, inventory(data)


def register(app, ctx, legacy, audit):
    pending = {}
    busy = asyncio.Lock()

    @app.post("/api/settings/tibber-vehicle")
    async def vehicle_link(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        principal = request.scope.get("auth_principal")
        managed = request.scope.get("ems_phone_management") is True
        require(not request.scope.get("ems_remote") or managed, "local_admin", 403)
        if principal is not None:
            require(
                (principal.kind != "device" or managed)
                and effective_rank(principal.role, principal.kind, principal.token_tier)
                >= int(Tier.ADMIN),
                "local_admin",
                403,
            )
            owner = (principal.user_id, principal.device_id if managed else principal.token_id)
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

        manager = getattr(app.state, "remote_manager", None)

        def status():
            # Only the same local admin session can resume. Never reissue a start URL,
            # challenge or authorization code on refresh.
            flow = pending.get(owner)
            resume = {}
            if flow and flow.revision == monitor.revision and flow.expiry > time.monotonic():
                if flow.pickup and not flow.pickup.done():
                    resume = {"resume_flow": flow.handle, "check": flow.check}
                elif flow.grant:
                    resume = {"resume_flow": flow.handle}
                elif flow.issue:
                    resume = {"failed_flow": flow.handle, "resume_error": flow.issue[1]}
            return {
                **resume,
                "can_submit_secret": can_submit_secret(request),
                "allow_http_secret": allow_http_secret(request),
                **monitor.details(datetime.now(UTC)),
                "diagnostics": monitor.tibber_diagnostics(datetime.now(UTC)),
                "name": monitor.name,
                "relay_callback": RELAY_CALLBACK if enrolled(manager) else None,
            }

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
                secret = body.get("client_secret")
                if secret is not None:
                    if not can_submit_secret(request):
                        require(allow_http_secret(request), "secure_connection", 409)
                        require(body.get("confirm_http") is True, "confirm_http", 409)
                    require(
                        isinstance(secret, str) and re.fullmatch(r"[!-~]{1,1024}", secret),
                        "invalid_secret",
                    )
                    require(secret != body.get("client_id"), "invalid_secret")
                flow = Pairing(owner, body.get("client_id"), monitor, secret)
                require(body.get("via", "local") in ("relay", "local"))
                result = (
                    await flow.begin_relay(manager) if body.get("via") == "relay" else flow.begin()
                )
                current(flow.revision)
                previous = pending.get(owner)
                pending[owner] = flow
                if flow.redirect == RELAY_CALLBACK:
                    flow.pickup = asyncio.create_task(flow.watch(manager, monitor))

                # Capture only the opaque handle. Never retain a cancelled grant for ten minutes.
                def expire(handle=flow.handle):
                    if getattr(pending.get(owner), "handle", None) == handle:
                        pending.pop(owner).stop()

                asyncio.get_running_loop().call_later(600, expire)
                if previous:
                    previous.stop()
                    if previous.redirect == RELAY_CALLBACK and previous.state:
                        await previous.release(manager, previous.state)
                return result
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
                    pending.pop(owner).stop()
                    if flow.redirect == RELAY_CALLBACK and flow.state:
                        await flow.release(manager, flow.state)
                    return status()
                if action == "poll":
                    require(flow.redirect == RELAY_CALLBACK)
                    options = flow.poll()
                    current(flow.revision)
                    return options
                if action == "discover" and flow.pickup:
                    require(flow.pickup.done(), "busy", 409)
                try:
                    async with asyncio.timeout(18), read_client() as client:
                        if action in ("exchange", "discover"):
                            if action == "exchange":
                                options = await flow.exchange(client, body.get("callback"))
                            else:
                                options = await flow.discover(client)
                                flow.issue = None
                            require(time.monotonic() < flow.expiry, "expired", 409)
                            current(flow.revision)
                            return options
                        require(action == "select")
                        grant, level, fields = await flow.select(
                            client, body.get("choice"), monitor.model_id
                        )
                except HTTPException:
                    raise
                except Exception as exc:
                    reason = failure(exc)
                    if action in ("exchange", "discover"):
                        reason = flow.discovery_error(exc)
                    raise HTTPException(502, reason) from None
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
                for attempt in pending.values():
                    attempt.stop()
                pending.clear()
                local._pending = None
                monitor.reader = None
                monitor.configure(force=True)
                if grant:
                    monitor.inventory = fields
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
