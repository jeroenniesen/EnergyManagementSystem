"""Docker operations for the offline copy and pre-commit health trial."""

from __future__ import annotations

import time
from dataclasses import replace

from .docker import ID, LABEL, Blocked, Docker, Installation
from .releases import Release


def drain(docker: Docker, cid: str) -> bool:
    engine = docker.engine
    task = engine.request(
        "POST",
        f"/containers/{cid}/exec",
        {
            "Cmd": ["/app/.venv/bin/python", "-m", "ems.runtime.maintenance"],
            "User": "65532:65532",
        },
    )["Id"]
    if not ID.fullmatch(task):
        raise Blocked("invalid_identity")
    engine.request("POST", f"/exec/{task}/start", {"Detach": True})
    for _ in range(25):
        time.sleep(0.15)
        result = engine.request("GET", f"/exec/{task}/json")
        if not result["Running"]:
            return result["ExitCode"] == 0
    return False


def candidate(old: Docker, key: str, target: Release) -> Docker:
    return Docker(
        old.engine, Installation(key, target.image, old.install.profile, old.install.daemon)
    )


def create_trial(old: Docker, new: Docker, release: Release, cid: str) -> str:
    new.verify_image(trial=True)
    new.provision()
    item = old.inspect(cid)
    if not item or item["State"]["Status"] != "exited":
        raise Blocked("old_not_stopped")
    spec = replace(new.install, profile="isolated").spec()
    spec.pop("Healthcheck")
    spec["Entrypoint"] = [
        "/app/.venv/bin/python",
        "-m",
        "ems.runtime.update_trial",
        release.version,
    ]
    spec["HostConfig"]["Mounts"].append(
        {
            "Type": "volume",
            "Source": old.install.volume,
            "Target": "/source",
            "ReadOnly": True,
        }
    )
    spec["HostConfig"]["Tmpfs"]["/tmp"] = "rw,nosuid,nodev,size=256m,mode=1777"
    spec["Labels"]["org.ems.job"] = "trial"
    task = new.engine.request(
        "POST", "/containers/create?name=" + new.install.name + "-trial", spec
    )
    if not ID.fullmatch(task["Id"]):
        raise Blocked("invalid_identity")
    return task["Id"]


def finish_trial(old: Docker, new: Docker, expected: str | None) -> str:
    """The source cannot be restarted until the offline reader has exited."""
    engine = new.engine
    if engine.request("GET", "/info")["ID"] != old.install.daemon:
        raise Blocked("engine_changed")
    name = new.install.name + "-trial"
    item = engine.request("GET", f"/containers/{name}/json", missing=True)
    if not item:
        return "missing"
    labels = item["Config"]["Labels"]
    if (
        item["Image"] != new.install.image
        or not ID.fullmatch(item["Id"])
        or (expected is not None and item["Id"] != expected)
        or item["HostConfig"]["NetworkMode"] != "none"
        or not item["HostConfig"]["ReadonlyRootfs"]
        or item["HostConfig"]["Privileged"]
        or item["Config"]["Entrypoint"][:3]
        != ["/app/.venv/bin/python", "-m", "ems.runtime.update_trial"]
        or not any(
            m.get("Name") == old.install.volume and not m["RW"] and m["Destination"] == "/source"
            for m in item["Mounts"]
        )
        or labels.get(LABEL) != new.install.key
        or labels.get("org.ems.job") != "trial"
    ):
        raise Blocked("trial_conflict")
    state = item["State"]
    if state["Status"] not in ("created", "exited"):
        return "running"
    engine.request("DELETE", "/containers/" + item["Id"])
    return (
        "passed"
        if expected and state["Status"] == "exited" and state["ExitCode"] == 0
        else "failed"
    )
