"""Check Horizon's signed release catalog and record a nightly for staging."""

import argparse
import json
import re
from base64 import b64decode
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from omk.shared.profiles import PROJECT_ROOT

CATALOG = "https://dl.playhorizon.dev/dist/releases.json"
LOCK = PROJECT_ROOT / "deploy/game/horizon/upstream.json"
# Catalog role key from Horizon's packaging/server/install.sh, separate from launcher TUF keys.
RELEASES_KEY = b64decode("m++JJAsVOqwwVfOArWR4yvwctB7mxJbeapvFs2ZcUfw=")
SIGNATURE_DOMAIN = b"horizon dist v2 releases\n"
NIGHTLY = re.compile(r"nightly-(\d{4}-\d{2}-\d{2})-([a-f0-9]{7})")
REVISION = re.compile(r"horizon@([a-f0-9]{40})")
SHA256 = re.compile(r"[a-f0-9]{64}")
ARTIFACTS = (
    "horizon-server-linux-x86_64.tar.gz",
    "horizon-windows-x64.zip",
    "horizon-linux-x86_64.tar.gz",
    "horizon-source.tar.gz",
    "sdk.json",
)
MAX_CATALOG = 2 * 1024**2


def verified_catalog(envelope: bytes, public_key: bytes = RELEASES_KEY) -> dict:
    """Verify the upstream releases role before interpreting its payload."""
    if len(envelope) > MAX_CATALOG:
        raise ValueError("Oversized Horizon release catalog")
    document = json.loads(envelope)
    payload = b64decode(document["payload"], validate=True)
    signatures = document["signatures"]
    if not isinstance(signatures, list) or not 1 <= len(signatures) <= 8:
        raise ValueError("Missing Horizon release catalog signature")
    key = Ed25519PublicKey.from_public_bytes(public_key)
    for signature in signatures:
        try:
            key.verify(b64decode(signature, validate=True), SIGNATURE_DOMAIN + payload)
        except InvalidSignature:
            continue
        catalog = json.loads(payload)
        if catalog.get("format") == 2 and catalog.get("role") == "releases":
            return catalog
        break
    raise ValueError("Horizon release catalog verification failed")


def _nightlies(catalog: dict) -> list[tuple[date, str, dict]]:
    nightlies = []
    for entry in catalog["tags"]:
        if match := NIGHTLY.fullmatch(entry["tag"]):
            nightlies.append((date.fromisoformat(match[1]), match[2], entry))
    return nightlies


def _artifacts(entry: dict, names: tuple[str, ...]) -> dict:
    output = {}
    for name in names:
        matches = [file for file in entry["files"] if file["name"] == name]
        if len(matches) != 1:
            raise ValueError(f"Missing unique Horizon artifact {name}")
        digest, size = matches[0]["sha256"], matches[0]["size"]
        if (
            not SHA256.fullmatch(digest)
            or type(size) is not int
            or not 0 < size <= 2**31
        ):
            raise ValueError(f"Invalid Horizon artifact metadata for {name}")
        output[name] = {"sha256": digest, "bytes": size}
    return output


def candidate(catalog: dict, pinned: dict) -> dict | None:
    """Recognize a newer signed nightly and retain the metadata needed to test it."""
    epoch, sequence = catalog["epoch"], catalog["seq"]
    if (
        type(epoch) is not int
        or epoch != pinned["catalog"]["epoch"]
        or type(sequence) is not int
        or sequence < pinned["catalog"]["sequence"]
    ):
        raise ValueError("Horizon catalog epoch or sequence requires review")
    entries = _nightlies(catalog)
    for _, _, entry in entries:
        if (
            entry["tag"] == pinned["tag"]
            and _artifacts(entry, tuple(pinned["assets"])) != pinned["assets"]
        ):
            raise ValueError("Horizon artifacts changed behind the pinned nightly")
    published, short, latest = max(entries, key=lambda row: row[0])
    pinned_build = NIGHTLY.fullmatch(pinned["tag"])
    if pinned_build is None or published < date.fromisoformat(pinned_build[1]):
        raise ValueError("Horizon catalog is older than the pinned nightly")
    tag = latest["tag"]
    if tag == pinned["tag"]:
        return None
    revisions = [
        match[1]
        for name in catalog["objects"]
        if (match := REVISION.fullmatch(name)) and match[1].startswith(short)
    ]
    if sequence == pinned["catalog"]["sequence"] or len(revisions) != 1:
        raise ValueError("Cannot bind the new Horizon nightly to the signed revision")
    return {
        "tag": tag,
        "revision": revisions[0],
        "catalog": {"url": CATALOG, "epoch": epoch, "sequence": sequence},
        "assets": _artifacts(latest, ARTIFACTS),
    }


def main() -> None:
    """Report a newer verified build without downloading or installing it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args()
    pinned = json.loads(LOCK.read_bytes())
    request = Request(
        CATALOG, headers={"User-Agent": "OmkalityCraft", "Accept": "application/json"}
    )
    with urlopen(request, timeout=20) as response:
        if response.geturl() != CATALOG:
            raise ValueError("Unexpected Horizon catalog origin")
        catalog = verified_catalog(response.read(MAX_CATALOG + 1))
    pending = candidate(catalog, pinned)
    if pending is None:
        print(f"Horizon {pinned['tag']} совпадает с закреплённой сборкой.")
        return
    args.candidate.write_text(json.dumps(pending, indent=2) + "\n", encoding="utf-8")
    print(
        f"Horizon {pending['tag']} прошёл проверку каталога. Готов к приёмке на стенде."
    )


if __name__ == "__main__":
    main()
