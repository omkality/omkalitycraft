import json
from base64 import b64encode

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.release import check_horizon


def test_catalog_requires_the_pinned_release_signature_and_role():
    signer = Ed25519PrivateKey.generate()
    verifier = signer.public_key().public_bytes_raw()
    payload = b'{"format":2,"role":"releases"}'
    signature = signer.sign(check_horizon.SIGNATURE_DOMAIN + payload)
    document = {
        "payload": b64encode(payload).decode(),
        "signatures": [b64encode(signature).decode()],
    }
    assert check_horizon.verified_catalog(
        json.dumps(document).encode(), verifier
    ) == json.loads(payload)
    document["payload"] = b64encode(payload.replace(b"releases", b"launchers")).decode()
    with pytest.raises(ValueError, match="verification failed"):
        check_horizon.verified_catalog(json.dumps(document).encode(), verifier)


def test_catalog_compares_the_pinned_release_with_a_newer_signed_build():
    pinned = json.loads(check_horizon.LOCK.read_bytes())
    revision = "abcd012" + "0" * 33
    new_tag = "nightly-2026-12-10-" + revision[:7]
    files = [
        {"name": name, "sha256": entry["sha256"], "size": entry["bytes"]}
        for name, entry in pinned["assets"].items()
    ]
    catalog = {
        "epoch": pinned["catalog"]["epoch"],
        "seq": pinned["catalog"]["sequence"],
        "tags": [{"tag": pinned["tag"], "files": files}],
        "objects": {},
    }
    assert check_horizon.candidate(catalog, pinned) is None
    catalog["seq"] += 1
    catalog["tags"].append({"tag": new_tag, "files": files})
    catalog["objects"][f"horizon@{revision}"] = {}
    assert check_horizon.candidate(catalog, pinned)["revision"] == revision
    catalog["seq"] -= 2
    with pytest.raises(ValueError, match="epoch or sequence"):
        check_horizon.candidate(catalog, pinned)
