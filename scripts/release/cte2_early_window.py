"""Style the pinned Forge early window with OmkalityCraft artwork."""

import io
from pathlib import Path
from zipfile import ZipFile

from launcher.files import atomic_write
from launcher.releases import inside, sha256_file
from omk.shared.profiles import PROJECT_ROOT

LIBRARY = (
    "libraries/net/minecraftforge/fmlearlydisplay/1.20.1-47.4.23/"
    "fmlearlydisplay-1.20.1-47.4.23.jar"
)
ORIGINAL_SHA256 = "b940bf3fcf6ed912cdc31273d954ce21b39adf22461d8aed2778cae9c0e7e454"
ART = PROJECT_ROOT / "profiles/pack-overlays/cte2-2.1.4/early-window"


def style_early_window(root: Path) -> None:
    """Replace the two unsigned textures while keeping Forge's display code."""
    path = inside(root, LIBRARY)
    if not path.is_file():
        return
    artwork = {
        name: (ART / name).read_bytes()
        for name in ("forge_logo.png", "forge_anvil.png")
    }
    output = io.BytesIO()
    with ZipFile(path) as source:
        if all(source.read(name) == data for name, data in artwork.items()):
            return
        if sha256_file(path) != ORIGINAL_SHA256:
            raise ValueError("Unexpected Forge early-display library")
        with ZipFile(output, "w") as branded:
            for entry in source.infolist():
                data = artwork.get(entry.filename)
                branded.writestr(entry, source.read(entry) if data is None else data)
    atomic_write(path, output.getvalue())
