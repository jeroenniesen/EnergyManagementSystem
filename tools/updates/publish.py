"""Publish a single-platform pilot repository. Never copy signing keys to the consumer."""

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from securesystemslib.signer import CryptoSigner
from tuf.api.metadata import Metadata, MetaFile, Root, Snapshot, TargetFile, Targets, Timestamp


def publish(directory, release, signers):
    metadata = directory / "metadata"
    targets = directory / "targets"
    metadata.mkdir(parents=True, exist_ok=True)
    targets.mkdir(exist_ok=True)
    number = release["sequence"]
    now = datetime.now(UTC)
    root = Root(expires=now + timedelta(days=365))
    for role, signer in signers.items():
        root.add_key(signer.public_key, role)

    def signed(role, body):
        envelope = Metadata(body)
        envelope.sign(signers[role])
        return envelope.to_bytes()

    if not (metadata / "1.root.json").exists():
        (metadata / "1.root.json").write_bytes(signed("root", root))
    name = "linux-" + release["arch"] + ".json"
    payload = json.dumps(release, sort_keys=True).encode()
    file = TargetFile.from_data(name, payload)
    (targets / (file.hashes["sha256"] + "." + name)).write_bytes(payload)
    descriptions = signed(
        "targets", Targets(version=number, expires=now + timedelta(days=30), targets={name: file})
    )
    (metadata / f"{number}.targets.json").write_bytes(descriptions)
    snapshot = signed(
        "snapshot",
        Snapshot(
            version=number,
            expires=now + timedelta(days=7),
            meta={"targets.json": MetaFile.from_data(number, descriptions, ["sha256"])},
        ),
    )
    (metadata / f"{number}.snapshot.json").write_bytes(snapshot)
    timestamp = signed(
        "timestamp",
        Timestamp(
            version=number,
            expires=now + timedelta(days=1),
            snapshot_meta=MetaFile.from_data(number, snapshot, ["sha256"]),
        ),
    )
    path = metadata / "timestamp.tmp"
    path.write_bytes(timestamp)
    path.replace(metadata / "timestamp.json")


def pilot_signers():
    return {
        role: CryptoSigner.generate_ed25519()
        for role in ("root", "targets", "snapshot", "timestamp")
    }


if __name__ == "__main__":
    # Disposable mirror only. No private key leaves this process.
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("descriptor", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    args.output.mkdir(mode=0o700, exist_ok=False)
    descriptor = json.loads(args.descriptor.read_bytes())
    if descriptor["arch"] not in ("arm64", "amd64"):
        cli.error("unknown platform")
    publish(args.output, descriptor, pilot_signers())
