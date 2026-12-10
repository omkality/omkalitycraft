"""Export an inventory of public, signed pack files for a download mirror."""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit

from launcher.releases import MAX_MANIFEST_BYTES, read_release
from omk.accounts.drasl import DraslClient

PACKS = ("dj2", "cte2", "horizon", "pumpkin")
PLATFORMS = ("windows-x64", "linux-x64", "macos-arm64")


def catalog(origin: str, keys: dict[str, str]) -> dict:
    """Verify each active pack and deduplicate its artifacts by their SHA-256."""
    transport = DraslClient(origin, timeout=15)
    if urlsplit(transport.base_url).scheme != "https":
        raise ValueError("The distribution origin must use HTTPS")
    objects = {}
    releases = 0
    for pack in PACKS:
        for platform in PLATFORMS:
            path = f"/releases/{pack}/{platform}"
            try:
                with transport._opener.open(
                    transport.base_url + path + "/manifest", timeout=15
                ) as response:
                    release = read_release(response.read(MAX_MANIFEST_BYTES + 1), keys)
            except HTTPError as error:
                status = error.code
                error.close()
                if status == 404:
                    continue
                raise
            if (release.pack_id, release.platform) != (pack, platform):
                raise ValueError("Unexpected pack manifest")
            releases += 1
            for file in release.files:
                entry = objects.setdefault(
                    file.sha256,
                    [file.size, f"{path}/files/{quote(file.path, safe='/')}"],
                )
                if entry[0] != file.size:
                    raise ValueError("Inconsistent lengths for an object")
    if not objects:
        raise ValueError("No signed pack files at the origin")
    return {
        "schema": 1,
        "origin": transport.base_url,
        "releases": releases,
        "objects": objects,
    }


def main() -> None:
    """Write a private deployment inventory to the requested file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--keys", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    document = catalog(args.origin, json.loads(args.keys.read_bytes()))
    args.output.write_text(
        json.dumps(document, separators=(",", ":")), encoding="utf-8"
    )
    print(
        f"{document['releases']} manifests, {len(document['objects'])} distinct files"
    )


if __name__ == "__main__":
    main()
