"""Run the actual entry point in a networkless worker on a disposable database snapshot."""

from __future__ import annotations

import http.client
import json
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path


def _health(path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=2)
    try:
        conn.request("GET", "/health/" + path)
        response = conn.getresponse()
        if response.status != 200:
            return {}
        return json.loads(response.read(16384))
    finally:
        conn.close()


def full_boot(data: Path) -> None:
    # Docker supplies a private network namespace with only loopback. Keep the
    # migrated data pristine: even a watch-only boot could rotate stored grants.
    # The worker owns this writable generation. Its /tmp is intentionally small.
    # Only copy the migrated database and its settings key. No grant files.
    database = data / "ems.sqlite"
    if shutil.disk_usage(data).free < database.stat().st_size + 64 * 1024**2:
        raise RuntimeError("insufficient trial space")
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        trial = Path(tmp) / "ems.sqlite"
        with (
            closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(trial)) as dst,
        ):
            src.backup(dst)
        key = Path("secrets/settings.key")
        if (data / key).is_file():
            (trial.parent / key.parent).mkdir(mode=0o700)
            shutil.copyfile(data / key, trial.parent / key)
        env = {
            "EMS_CONFIG_PATH": "/app/scripts/pilot.yaml",
            "EMS_DB_PATH": str(trial),
            "EMS_CONTAINER_MANAGED": "1",
            "EMS_SUPERVISED": "1",
            "EMS_REMOTE_PORT": "off",
            "EMS_SUPPLIER_PRESETS_OFFLINE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": "/app/.venv/bin:/usr/bin:/bin",
        }
        with subprocess.Popen(
            [sys.executable, "-m", "ems.main"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                until = time.monotonic() + 90
                previous = None
                while time.monotonic() < until:
                    if child.poll() is not None:
                        raise RuntimeError("Core exited during trial")
                    try:
                        boot = _health("live").get("boot_id")
                        ready = _health("ready").get("status") == "ready"
                    except (OSError, http.client.HTTPException):
                        boot, ready = None, False
                    if boot and ready and previous == boot and child.poll() is None:
                        break
                    previous = boot if ready else None
                    time.sleep(1)
                else:
                    raise TimeoutError("Core readiness")
                child.terminate()
                if child.wait(timeout=30) not in (0, -signal.SIGTERM):
                    raise RuntimeError("unclean trial exit")
            finally:
                # Only this disposable child may be killed. Never signal the live controller.
                if child.poll() is None:
                    child.kill()
                    child.wait()
