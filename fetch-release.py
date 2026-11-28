#!/usr/bin/env python3
"""Fetch and verify a pinned release archive before extraction."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def valid(path, asset):
    if not path.is_file() or path.stat().st_size != asset["size"]:
        return False
    with path.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    return asset["digest"] == f"sha256:{digest}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chain", choices=("sui", "aptos"))
    parser.add_argument("--out", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    pins = Path(__file__).with_name("sources.json")
    asset = json.loads(pins.read_text())[args.chain]["asset"]
    args.out.mkdir(parents=True, exist_ok=True)
    archive = args.out / asset["name"]
    if not valid(archive, asset):
        partial = archive.with_suffix(".partial")
        subprocess.run(
            [
                "curl", "--fail", "--location", "--silent", "--show-error",
                "--connect-timeout", "20", "--max-time", "1800", "--retry", "3",
                "--output", str(partial), asset["browser_download_url"],
            ],
            check=True,
        )
        if not valid(partial, asset):
            partial.unlink()
            raise SystemExit(f"{args.chain} size or digest differs from sources.json")
        partial.replace(archive)
    print(archive.resolve())


if __name__ == "__main__":
    main()
