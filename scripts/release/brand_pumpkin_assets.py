"""Derive the Pumpkin profile's Minecraft asset index before signing the pack."""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image

from launcher.files import atomic_write
from launcher.paths import BRANDING_DIR

SIZES = (16, 32, 48, 128, 256)


def prepare(files: Path, index_id: str) -> str:
    """Create a separate asset index using the official Pumpkin game icon."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,40}", index_id):
        raise ValueError("Invalid vanilla asset index identifier")
    assets = files / "assets"
    indexes = assets / "indexes"
    source = json.loads((indexes / f"{index_id}.json").read_bytes())
    objects = source["objects"]
    if any(f"icons/icon_{side}x{side}.png" not in objects for side in SIZES):
        raise ValueError("Unsupported Minecraft window icon layout")
    with Image.open(BRANDING_DIR / "pumpkin.png") as original:
        image = original.convert("RGBA")
        for side in SIZES:
            data = io.BytesIO()
            image.resize((side, side), Image.Resampling.LANCZOS).save(
                data, format="PNG"
            )
            icon = data.getvalue()
            digest = hashlib.sha1(icon, usedforsecurity=False).hexdigest()
            destination = assets / "objects" / digest[:2] / digest
            destination.parent.mkdir(exist_ok=True, parents=True)
            atomic_write(destination, icon)
            for prefix in ("icons/", "icons/snapshot/"):
                name = f"{prefix}icon_{side}x{side}.png"
                if name in objects:
                    objects[name] = {"hash": digest, "size": len(icon)}
    derived = f"{index_id}-pumpkin"
    atomic_write(
        indexes / f"{derived}.json", json.dumps(source, separators=(",", ":")).encode()
    )
    return derived


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path)
    parser.add_argument("index_id")
    args = parser.parse_args()
    print(prepare(args.files, args.index_id))


if __name__ == "__main__":
    main()
