"""Small isolated python-tuf worker. No Docker access required. No stdout except the target."""

import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from tuf.api.exceptions import DownloadHTTPError
from tuf.ngclient import Updater
from tuf.ngclient.fetcher import FetcherInterface


class Mirror(FetcherInterface):
    """Read an explicitly enrolled local pilot repository with identical TUF verification."""

    def __init__(self, path: Path):
        self.path = path.resolve(strict=True)

    def _fetch(self, url):
        path = (self.path / unquote(urlsplit(url).path).lstrip("/")).resolve()
        if not path.is_relative_to(self.path):
            raise ValueError("outside mirror")
        try:
            with path.open("rb") as stream:
                while data := stream.read(65536):
                    yield data
        except FileNotFoundError as error:
            raise DownloadHTTPError("not found", 404) from error


def verify(home: Path, arch: str) -> bytes:
    base = json.loads((home / "trust.json").read_bytes())["repository"]
    mirror = None
    if Path(base).is_absolute():
        mirror = Mirror(Path(base))
        base = "https://mirror.invalid"
    elif urlsplit(base).scheme != "https":
        raise ValueError("HTTPS required")
    cache = home / "metadata"
    cache.mkdir(mode=0o700, exist_ok=True)
    client = Updater(
        str(cache),
        base + "/metadata/",
        target_base_url=base + "/targets/",
        bootstrap=(home / "root.json").read_bytes(),
        fetcher=mirror,
    )
    client.refresh()
    info = client.get_targetinfo(f"linux-{arch}.json")
    if info is None or info.length > 4096 or "sha256" not in info.hashes:
        raise ValueError("invalid target")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        target = Path(tmp) / "candidate"
        client.download_target(info, str(target))
        return target.read_bytes()


if __name__ == "__main__":
    sys.stdout.buffer.write(verify(Path(__file__).parent, sys.argv[1]))
