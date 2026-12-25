"""GET /api/dashboard/refresh — one request for everything the web dashboard shows.

An open dashboard used to send more than ten requests every ten seconds. This route asks the same
endpoints inside the process and leaves out what the browser already has: it sends the hashes of
the parts on screen and gets back only the parts that changed. The endpoints themselves stay the
source, unchanged, for the iPhone app and for the first visit.

Each part runs as a request of its own through the whole application, with the caller's headers.
So access rules, response models and timings are exactly those of the endpoint, and a part the
caller may not read fails for them here too. The paths are fixed below; none come from the client.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from fastapi import APIRouter, Query, Request, Response
from starlette.types import Message, Scope

_log = logging.getLogger("ems.web.dashboard_refresh")

_PARTS: dict[str, tuple[str, str]] = {
    "dashboard": ("/api/dashboard", ""),
    "story": ("/api/energy-story", "window=next"),
    "plan": ("/api/battery-plan", ""),
    "strategy": ("/api/strategy", ""),
    "battery": ("/api/battery", ""),
    "decision": ("/api/decision", ""),
    "finance": ("/api/finance", "period=day&date={day}"),
    "charge_need": ("/api/charge-need", ""),
    "reserve": ("/api/advisor/reserve", ""),
    "override": ("/api/override", ""),
    "must_charge": ("/api/override/must-charge", ""),
}
# A part that takes longer, such as a battery that does not answer, comes back as "pending": the
# browser asks its endpoint separately and says so with `part:wait` until that answer is in.
PART_TIMEOUT_S = 1.5
WAIT = "wait"
# Not for a part: it must answer in full and uncompressed.
_SKIP_HEADERS = frozenset({b"accept-encoding", b"if-none-match", b"if-modified-since", b"range"})


async def _ask(request: Request, path: str, query: str) -> tuple[int, bytes]:
    """Run one GET through the application and return its status and body."""
    scope: Scope = {
        **{k: v for k, v in request.scope.items()
           if k in ("type", "asgi", "http_version", "scheme", "server", "client", "root_path",
                    "ems_remote", "ems_remote_control", "ems_device_principal")},
        "method": "GET", "path": path, "raw_path": path.encode(),
        "query_string": query.encode(), "state": {},
        "headers": [h for h in request.scope["headers"] if h[0] not in _SKIP_HEADERS],
    }
    status, body, asked = 500, bytearray(), False

    async def receive() -> Message:
        nonlocal asked
        if asked:  # a listener for a disconnect waits until the part is done
            await asyncio.Event().wait()
        asked = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))

    await request.app(scope, receive, send)
    return status, bytes(body)


async def _part(request: Request, key: str, day: str, have: str | None) -> bytes:
    """The JSON of one part: hash + data, the hash alone when unchanged, or its error status."""
    path, query = _PARTS[key]
    try:
        status, body = await _ask(request, path, query.format(day=day))
    except Exception:  # one broken card must not take the others with it
        _log.warning("dashboard refresh: %s failed", path, exc_info=True)
        status, body = 500, b""
    if status != 200 or not body:
        return b'{"status":%d}' % status
    digest = hashlib.blake2b(body, digest_size=8).hexdigest()
    if digest == have:
        return b'{"hash":"%s"}' % digest.encode()
    return b'{"hash":"%s","data":%s}' % (digest.encode(), body)


def build_router() -> APIRouter:
    router = APIRouter()
    late: set[asyncio.Task[bytes]] = set()

    async def in_time(request: Request, key: str, day: str, have: str | None) -> bytes:
        if have == WAIT:
            return b'{"pending":true}'
        task = asyncio.create_task(_part(request, key, day, have))
        late.add(task)
        task.add_done_callback(late.discard)
        # Not cancelled when late: an endpoint may be in the middle of storing something.
        done, _ = await asyncio.wait({task}, timeout=PART_TIMEOUT_S)
        return task.result() if done else b'{"pending":true}'

    @router.get("/api/dashboard/refresh")
    async def dashboard_refresh(
        request: Request,
        day: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"),
        have: str = Query(default="", max_length=400),
    ) -> Response:
        """All dashboard reads in one answer. `have` is `part:hash,…` of what is on screen;
        an unchanged part comes back without `data`, a failed one without `hash`,
        and one that is still working as `pending`."""
        known = dict(item.split(":", 1) for item in have.split(",") if ":" in item)
        parts = await asyncio.gather(
            *(in_time(request, key, day, known.get(key)) for key in _PARTS))
        # The parts are JSON already; joining them saves parsing and writing everything again.
        body = b",".join(
            json.dumps(key).encode() + b":" + value
            for key, value in zip(_PARTS, parts, strict=True))
        return Response(b'{"parts":{' + body + b"}}", media_type="application/json",
                        headers={"Cache-Control": "no-store"})

    return router
