"""Integration tests for the separate verifier environment (stdlib unittest runner)."""

import json
import tempfile
import unittest
from pathlib import Path

from publish import pilot_signers, publish
from tuf.api import exceptions
from verify import verify


class TrustTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = Path(tmp.name)
        self.repo = self.client / "mirror"
        self.signers = pilot_signers()
        self.publish(1)
        (self.client / "trust.json").write_text(json.dumps({"repository": str(self.repo)}))
        (self.client / "root.json").write_bytes((self.repo / "metadata/1.root.json").read_bytes())

    def publish(self, sequence):
        publish(self.repo, {"sequence": sequence, "arch": "arm64"}, self.signers)

    def test_signed_refresh(self):
        for number in (1, 2):
            if number > 1:
                self.publish(number)
            self.assertEqual(json.loads(verify(self.client, "arm64"))["sequence"], number)

    def test_wrong_signer(self):
        self.signers = pilot_signers()
        self.publish(2)
        with self.assertRaises(exceptions.UnsignedMetadataError):
            verify(self.client, "arm64")

    def test_damaged_target(self):
        path = next((self.repo / "targets").iterdir())
        path.write_bytes(path.read_bytes().replace(b"1", b"2"))
        with self.assertRaises(exceptions.LengthOrHashMismatchError):
            verify(self.client, "arm64")

    def test_replay(self):
        self.publish(2)
        verify(self.client, "arm64")
        self.publish(1)
        with self.assertRaises(exceptions.BadVersionNumberError):
            verify(self.client, "arm64")

    def test_missing_platform(self):
        with self.assertRaises(ValueError):
            verify(self.client, "amd64")

    def test_expired_timestamp(self):
        from datetime import UTC, datetime, timedelta

        from tuf.api.metadata import Metadata

        path = self.repo / "metadata/timestamp.json"
        envelope = Metadata.from_bytes(path.read_bytes())
        envelope.signed.expires = datetime.now(UTC) - timedelta(hours=1)
        envelope.sign(self.signers["timestamp"])
        path.write_bytes(envelope.to_bytes())
        with self.assertRaises(exceptions.ExpiredMetadataError):
            verify(self.client, "arm64")
