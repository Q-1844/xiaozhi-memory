"""Verify catalog bytes locally or against a published GitHub commit."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys
from urllib.request import HTTPRedirectHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.media_catalog import COMMIT, RAW_ROOT, ROOT, read_catalog


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", help="Check public raw URLs pinned to this published commit")
    args = parser.parse_args()
    if args.commit and not COMMIT.fullmatch(args.commit):
        parser.error("--commit requires a 40-character lowercase commit SHA")
    opener = build_opener(NoRedirect())
    for item in read_catalog():
        for asset in (item, item["preview"]):
            path, expected_bytes, sha = (asset[key] for key in ("path", "bytes", "sha256"))
            if args.commit:
                with opener.open(f"{RAW_ROOT}/{args.commit}/{path}", timeout=12) as response:
                    if response.status != 200:
                        raise ValueError(f"Unexpected HTTP status for {path}")
                    data = response.read(expected_bytes + 1)
            else:
                with (ROOT / path).open("rb") as stream:
                    data = stream.read(expected_bytes + 1)
            if len(data) != expected_bytes or hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"Size or SHA-256 mismatch: {path}")
            print(f"{path}  {len(data)} bytes  {sha}")


if __name__ == "__main__":
    main()
