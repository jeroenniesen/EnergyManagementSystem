"""Offline publication checks with a real Git origin and fixture GitHub metadata."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def _workflow(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text())["jobs"]


def test_promotion_and_signing_gates():
    relay = _workflow("relay-image")
    assert relay["publish"]["needs"] == "test"
    assert relay["promote"]["concurrency"]["group"] == "relay-production"
    deploy = yaml.safe_load((WORKFLOWS / "relay-deploy.yml").read_text())
    assert deploy["concurrency"]["group"] == relay["promote"]["concurrency"]["group"]
    assert any("release-guard.sh newest" in s.get("run", "") for s in relay["promote"]["steps"])
    assert set(relay["promote"]["needs"]) == {"publish", "verify"}
    assert "git tag -l" not in (WORKFLOWS / "relay-image.yml").read_text()
    flight = _workflow("testflight")
    assert flight["testflight"]["needs"] == "checks"
    assert flight["checks"]["uses"] == "./.github/workflows/ios.yml"
    assert flight["checks"]["needs"] == "source"


def test_release_guard(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "-qm", "first", "--allow-empty")
    git("tag", "-a", "v1.0.0", "-m", "release")
    sha = git("rev-parse", "HEAD")
    git("checkout", "-qb", "side")
    git("commit", "-qm", "unmerged", "--allow-empty")
    git("tag", "v2.0.0")
    git("remote", "add", "origin", str(tmp_path))
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\ncat metadata.json\n")
    gh.chmod(0o700)

    def verify(*args, **changes):
        doc = dict(tag_name="v1.0.0", draft=False, prerelease=False, published_at="2027-01-01")
        (tmp_path / "metadata.json").write_text(json.dumps({**doc, **changes}))
        return subprocess.run(
            ["bash", str(ROOT / "scripts/release-guard.sh"), *args],
            cwd=tmp_path,
            env={
                **os.environ,
                "GITHUB_REPOSITORY": "test/test",
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    git("tag", "v2.1.0-rc.1", "main")
    assert verify("newest", "v2.0.0").returncode == 0
    git("tag", "v2.0.10", "main")
    assert verify("newest", "v2.0.9").returncode != 0
    assert verify("newest", "v2.0.11").returncode == 0
    # The latest public release can be behind a reserved but unpublished tag.
    assert verify("newest", "v1.0.0").returncode != 0
    assert verify("latest").stdout.strip() == f"v1.0.0 {sha}"
    assert verify("published", "v1.0.0", sha).returncode == 0
    assert verify("reserved", "v1.0.0", sha).returncode == 0
    assert verify("main").returncode != 0
    assert verify("claim", "v1.0.0", sha).returncode == 0
    assert verify("claim", "v2.0.0", sha).returncode != 0
    # Simulate the POST and then rerun the job. A second POST would fail.
    gh.write_text("#!/bin/sh\ngit tag v1.1.0 main\n")
    assert verify("claim", "v1.1.0", sha).returncode == 0
    assert verify("claim", "v1.1.0", sha).returncode == 0
    gh.write_text("#!/bin/sh\ncat metadata.json\n")
    assert verify("latest", tag_name="v2.0.0").returncode != 0
    assert verify("reserved", "v1.0.0", "0" * 40).returncode != 0
    assert verify("published", "v2.0.0").returncode != 0
    for invalid in (
        dict(prerelease=True),
        dict(draft=True),
        dict(published_at=None),
        dict(tag_name="v1.0.0-rc.1"),
        dict(tag_name="main"),
    ):
        assert verify("latest", **invalid).returncode != 0


@pytest.mark.parametrize(
    "observed,confirmed,success",
    [
        ("failed", True, True),
        ("previous", True, True),
        ("other", True, False),
        ("failed", False, False),
    ],
)
def test_relay_rollback_never_overwrites_an_unrelated_promotion(
    tmp_path, observed, confirmed, success
):
    step = next(
        s
        for s in _workflow("relay-deploy")["rollout"]["steps"]
        if "Restore verified" in s.get("name", "")
    )
    assert "failure()" in step["if"]
    for name, script in {
        "docker": 'if [ "$3" = inspect ]; then echo "$OBSERVED"; else echo "$*" >> writes; fi',
        "az": 'echo "restored=$CONFIRMED"',
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\n" + script + "\n")
        tool.chmod(0o700)
    env = dict(
        os.environ,
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        IMAGE="registry/image",
        PREVIOUS="previous",
        FAILED="failed",
        OBSERVED=json.dumps({"digest": observed}),
        CONFIRMED="previous" if confirmed else "other",
        RG="rg",
        VM="vm",
    )
    result = subprocess.run(["bash", "-c", step["run"]], env=env, cwd=tmp_path, check=False)
    assert (result.returncode == 0) == success
    writes = tmp_path / "writes"
    if observed == "failed":
        assert writes.read_text().strip().endswith("registry/image@previous")
    else:
        assert not writes.exists()


def test_bootstrap_refuses_unpublished_tag_and_missing_latest(tmp_path):
    target = tmp_path / "target"
    repo = tmp_path / "repo"
    repo.mkdir()
    for ref in ("", "v1.0.0"):
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/bootstrap.sh")],
            env={
                **os.environ,
                "EMS_DIR": str(target),
                "EMS_REPO_URL": repo.as_uri(),
                "EMS_REF": ref,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0 and "Cannot verify" in result.stderr
        assert not target.exists()
