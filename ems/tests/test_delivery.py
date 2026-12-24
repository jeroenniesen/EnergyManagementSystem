"""Compression and browser caching of the web app and the API."""
import gzip

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.testclient import TestClient

from ems.sources.mock import MockSource
from ems.web.api import create_app
from ems.web.delivery import Compression

FOREVER = "public, max-age=31536000, immutable"


@pytest.fixture
def web(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>" + "x" * 5000)
    (tmp_path / "assets" / "index-abc.js").write_text("let a = 1;\n" * 20000)
    (tmp_path / "assets" / "day-abc.webp").write_bytes(b"RIFF" + b"\0" * 5000)
    with TestClient(create_app(MockSource(), dry_run=True, dev_mode="mock",
                               static_dir=tmp_path)) as client:
        yield client


def test_app_files_are_compressed_and_kept(web):
    r = web.get("/assets/index-abc.js")
    assert r.headers["content-encoding"] == "gzip"
    assert int(r.headers.get("content-length", 0)) < 5000
    assert r.text == "let a = 1;\n" * 20000
    assert r.headers["cache-control"] == FOREVER
    assert "content-security-policy" in r.headers


def test_index_is_checked_on_every_visit(web):
    r = web.get("/")
    assert r.headers["cache-control"] == "no-cache"
    again = web.get("/", headers={"if-none-match": r.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-control"] == "no-cache"


def test_images_are_not_compressed_and_missing_files_not_kept(web):
    assert "content-encoding" not in web.get("/assets/day-abc.webp").headers
    r = web.get("/assets/gone-abc.js")
    assert r.status_code == 404
    assert r.headers.get("cache-control") != FOREVER


def test_a_client_without_gzip_gets_the_plain_file(web):
    r = web.get("/assets/index-abc.js", headers={"accept-encoding": "identity"})
    assert "content-encoding" not in r.headers
    assert len(r.content) == 220000


def test_byte_ranges_stay_uncompressed(web):
    r = web.get("/assets/index-abc.js", headers={"range": "bytes=0-1999"})
    assert r.status_code == 206
    assert "content-encoding" not in r.headers and len(r.content) == 2000


def _raw(path):
    app = FastAPI()
    app.add_middleware(Compression)

    @app.get("/big")
    def big():
        return JSONResponse({"x": "a" * 5000})

    @app.get("/small")
    def small():
        return JSONResponse({"token": "a" * 200})

    @app.get("/zip")
    def archive():
        return Response(gzip.compress(b"a" * 5000) * 100, media_type="application/zip")

    @app.get("/events")
    def events():
        return StreamingResponse(iter(["data: 1\n\n"] * 500), media_type="text/event-stream")

    r: httpx.Response = TestClient(app).get(path)
    return r


def test_json_is_compressed_small_answers_archives_and_events_are_not():
    big = _raw("/big")
    assert big.headers["content-encoding"] == "gzip" and len(big.json()["x"]) == 5000
    for path in ("/small", "/zip", "/events"):
        assert "content-encoding" not in _raw(path).headers, path
