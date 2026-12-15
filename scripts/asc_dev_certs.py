#!/usr/bin/env python3
"""Keep TestFlight runs from piling up development certificates (App Store Connect API).

Each CI archive signs automatically with an App Store Connect API key. The runner's keychain is
empty, so Xcode creates a new "Apple Development" certificate ("Created via API") on every run,
and Apple stops at a small maximum ("Your account has reached the maximum number of
certificates"). This script lets the workflow revoke exactly the development certificates that
appeared during its own run:

    asc_dev_certs.py snapshot  <state-file>   # before the archive: remember existing ids
    asc_dev_certs.py revoke-new <state-file>  # after the upload: revoke ids not in the snapshot

Only development certificates are listed; distribution certificates are never touched, nor any
certificate that existed before the run. Standard library + the openssl CLI (ES256 JWT), so the
macOS runner needs nothing installed. Env: ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_PATH.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

API = "https://api.appstoreconnect.apple.com/v1/certificates"
DEV_TYPES = "DEVELOPMENT,IOS_DEVELOPMENT"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _der_to_raw(der: bytes) -> bytes:
    """ECDSA DER signature (SEQUENCE of two INTEGERs) -> 64-byte r||s for ES256."""
    if der[0] != 0x30:
        raise ValueError("not a DER sequence")
    i = 2 if der[1] < 0x80 else 2 + (der[1] & 0x7F)
    parts = []
    for _ in range(2):
        if der[i] != 0x02:
            raise ValueError("not a DER integer")
        n = der[i + 1]
        parts.append(der[i + 2:i + 2 + n].lstrip(b"\x00").rjust(32, b"\x00"))
        i += 2 + n
    return parts[0] + parts[1]


def _token() -> str:
    header = {"alg": "ES256", "kid": os.environ["ASC_KEY_ID"], "typ": "JWT"}
    now = int(time.time())
    claims = {"iss": os.environ["ASC_ISSUER_ID"], "iat": now, "exp": now + 600,
              "aud": "appstoreconnect-v1"}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    der = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", os.environ["ASC_KEY_PATH"]],
        input=signing_input.encode(), capture_output=True, check=True,
    ).stdout
    return f"{signing_input}.{_b64(_der_to_raw(der))}"


def _request(method: str, url: str) -> dict:
    req = urllib.request.Request(url, method=method,
                                 headers={"Authorization": f"Bearer {_token()}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read()
    return json.loads(body) if body else {}


def dev_cert_ids() -> dict[str, str]:
    ids: dict[str, str] = {}
    url = f"{API}?filter[certificateType]={DEV_TYPES}&limit=200"
    while url:
        page = _request("GET", url)
        for cert in page.get("data", []):
            ids[cert["id"]] = cert.get("attributes", {}).get("displayName") or cert["id"]
        url = page.get("links", {}).get("next")
    return ids


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("snapshot", "revoke-new"):
        print(__doc__, file=sys.stderr)
        return 2
    command, state = argv[1], argv[2]
    current = dev_cert_ids()
    if command == "snapshot":
        with open(state, "w") as f:
            json.dump(sorted(current), f)
        print(f"{len(current)} development certificate(s) before the build")
        return 0
    with open(state) as f:
        before = set(json.load(f))
    new = [cid for cid in current if cid not in before]
    for cid in new:
        _request("DELETE", f"{API}/{cid}")
        print(f"revoked development certificate {current[cid]} ({cid}) created by this run")
    if not new:
        print("no new development certificate to revoke")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
