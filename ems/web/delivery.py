"""How responses travel: compression, and how long a browser may keep the web app's files."""
from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_TEXT = ("text/", "application/json", "application/javascript", "image/svg+xml")
_NOT_TEXT = ("text/event-stream",)  # must reach the browser event by event
# Small answers gain nothing; logins and tokens are small, so they are never compressed either.
_MIN_BYTES = 1024
# JSON is compressed on every poll, on hardware as small as a Pi: most of the gain, little CPU.
_LEVEL = 5


class _TextResponder(GZipResponder):
    _as_is = False

    async def send_with_compression(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            kind = Headers(raw=message["headers"]).get("content-type", "")
            # Images, archives, redirects and 304 go through untouched.
            self._as_is = kind.startswith(_NOT_TEXT) or not kind.startswith(_TEXT)
        if self._as_is:
            await self.send(message)
            return
        await super().send_with_compression(message)


class Compression:
    """gzip for text responses. Pure ASGI, never `BaseHTTPMiddleware` (auth-slice invariant #1)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            # A byte range counts in the file as stored, not in its compressed form.
            if "gzip" in headers.get("accept-encoding", "") and "range" not in headers:
                await _TextResponder(self.app, _MIN_BYTES, _LEVEL)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class AppFiles(StaticFiles):
    """The built web app. Names under `assets/` contain a hash of the content, so a browser may keep
    those for good. Everything else, index.html above all, is checked on every visit: that is how
    an upgrade shows at once."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        fixed = path.startswith("assets/") and response.status_code in (200, 206, 304)
        response.headers["cache-control"] = (
            "public, max-age=31536000, immutable" if fixed else "no-cache")
        return response
