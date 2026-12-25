"""Backups from the app: see them, download a fresh one, restore one.

GET  /api/backups                  the daily copies, free disk space, the prepared restore
GET  /api/backups/download         a fresh copy of the database
POST /api/backups/restore          {name} prepare one of the daily copies
DELETE /api/backups/restore        drop a prepared restore
POST /api/backups/restore/upload   prepare an uploaded copy (raw body)

A prepared restore takes effect at the restart after it (`ems/storage/restore.py`), always in
watch-only. ADMIN and interactive session only (ems/web/authz.py), and not on the remote listener:
the file holds the whole history of the household.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask

from ems.storage import restore
from ems.web.context import AppContext

_log = logging.getLogger("ems.web.backups")
_DAILY = re.compile(r"ems-\d{8}\.sqlite")
_TEMP = ".transfer-"
_HEADROOM = 200 * 1024 * 1024  # never fill the disk EMS itself records on


def _refuse(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"detail": reason, "reason": reason}, status_code=status)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    busy = asyncio.Lock()

    def _folder() -> Path:
        folder = Path(ctx.store.db_path).parent / "backups"
        folder.mkdir(exist_ok=True)
        for left in folder.glob(f"{_TEMP}*"):  # an interrupted transfer
            if time.time() - left.stat().st_mtime > 3600:
                left.unlink(missing_ok=True)
        return folder

    def _denied(request: Request) -> JSONResponse | None:
        # The gate enforces ADMIN + session; without an identity system there is no gate, and this
        # file must then not be reachable at all.
        if request.scope.get("auth_principal") is None or ctx.store is None:
            return _refuse(403, "forbidden")
        return None

    def _overview() -> dict:
        folder = _folder()
        return {
            "backups": [
                {"name": p.name, "bytes": p.stat().st_size,
                 "made_at": datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat()}
                for p in sorted(folder.glob("ems-*.sqlite"), reverse=True)
                if _DAILY.fullmatch(p.name)
            ],
            "free_bytes": shutil.disk_usage(folder).free,
            "prepared": restore.prepared(ctx.store.db_path),
        }

    @router.get("/api/backups")
    async def overview(request: Request) -> Response:
        return _denied(request) or JSONResponse(await asyncio.to_thread(_overview))

    @router.get("/api/backups/download")
    async def download(request: Request) -> Response:
        if denied := _denied(request):
            return denied
        folder = await asyncio.to_thread(_folder)
        if shutil.disk_usage(folder).free < os.path.getsize(ctx.store.db_path) + _HEADROOM:
            return _refuse(507, "disk_full")
        copy = folder / f"{_TEMP}{uuid.uuid4().hex}.sqlite"
        try:
            await ctx.store.backup_to(str(copy))
        except Exception:
            _log.warning("backup download failed", exc_info=True)
            copy.unlink(missing_ok=True)
            return _refuse(500, "failed")
        principal = request.scope["auth_principal"]
        await ctx.audit_auth("backup_downloaded", f"Backup downloaded by {principal.username}",
                             actor=principal.username, actor_id=principal.user_id)
        return FileResponse(
            copy, media_type="application/vnd.sqlite3",
            filename=f"ems-{datetime.now(UTC):%Y%m%d}.sqlite",
            headers={"cache-control": "no-store"},
            background=BackgroundTask(copy.unlink, missing_ok=True))

    async def _prepare(request: Request, source: Path) -> Response:
        try:
            await asyncio.to_thread(restore.stage, source, ctx.store.db_path)
        except restore.NotRestorable as exc:
            return _refuse(422, exc.reason)
        except (OSError, sqlite3.Error):
            _log.warning("restore could not be prepared", exc_info=True)
            return _refuse(500, "failed")
        principal = request.scope["auth_principal"]
        await ctx.audit_auth("restore_prepared", f"Restore prepared by {principal.username}",
                             actor=principal.username, actor_id=principal.user_id)
        return JSONResponse({"prepared": True, "supervised": ctx.is_supervised()})

    @router.post("/api/backups/restore")
    async def restore_daily(request: Request) -> Response:
        if denied := _denied(request):
            return denied
        try:
            name = (await request.json())["name"]
        except (ValueError, KeyError, TypeError):
            return _refuse(400, "invalid_request")
        if not isinstance(name, str) or not _DAILY.fullmatch(name):
            return _refuse(400, "invalid_request")
        source = _folder() / name
        if not source.is_file():
            return _refuse(404, "not_found")
        if busy.locked():
            return _refuse(409, "in_progress")
        async with busy:
            return await _prepare(request, source)

    @router.delete("/api/backups/restore")
    async def cancel_restore(request: Request) -> Response:
        if denied := _denied(request):
            return denied
        await asyncio.to_thread(restore.cancel, ctx.store.db_path)
        return JSONResponse({"prepared": False})

    @router.post("/api/backups/restore/upload")
    async def restore_upload(request: Request) -> Response:
        if denied := _denied(request):
            return denied
        if busy.locked():
            return _refuse(409, "in_progress")
        async with busy:
            folder = await asyncio.to_thread(_folder)
            # The upload and the prepared copy exist side by side for a moment.
            room = (shutil.disk_usage(folder).free - _HEADROOM) // 2
            copy = folder / f"{_TEMP}{uuid.uuid4().hex}.sqlite"
            try:
                size = 0
                with open(copy, "wb") as f:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > room:
                            return _refuse(507, "disk_full")
                        await asyncio.to_thread(f.write, chunk)
                return await _prepare(request, copy)
            finally:
                copy.unlink(missing_ok=True)

    return router
