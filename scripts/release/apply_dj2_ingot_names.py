"""Apply the reviewed Ender IO ingot correction to prepared DJ2 client files."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from launcher.files import atomic_write
from omk.localization.locale_overlay import parse_lang, render_lang

TARGET = Path("resources/enderio/lang/ru_ru.lang")
ENDER_IO = Path("mods/EnderIO-1.12.2-5.3.72.jar")
KEY = "item.item_alloy_endergy_ingot_energetic_silver.name"
SOURCE = "8b3ff328b762cbcc46e902466e31a60abdea355cdf72b639f3472cce3e43b20b"
PREVIOUS = "f31f2416186acb8b6b7c008ec87c851234207726a073bb239d137df22e8b0c0d"
NAME = "Слиток энергетического серебра"


def corrected(base: bytes, english: bytes) -> bytes:
    """Keep the other existing translations and check the two reviewed values."""
    previous = parse_lang(base).get(KEY)
    if previous != NAME and (
        previous is None or sha256(previous.encode()).hexdigest() != PREVIOUS
    ):
        raise ValueError(
            "The Energetic Silver translation differs from the reviewed input"
        )
    # The upstream file also contains unrelated legacy entries outside this edit.
    source = "\n".join(
        line
        for line in english.decode("utf-8-sig").splitlines()
        if line.partition("=")[0].strip() == KEY
    ).encode()
    return render_lang(
        base,
        source,
        updates={KEY: NAME},
        expected_source_sha256={KEY: SOURCE},
    )


def main() -> None:
    """Update an explicit client staging directory before the pack is signed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=Path, required=True)
    args = parser.parse_args()
    files = args.files.resolve(strict=True)
    target, jar = files / TARGET, files / ENDER_IO
    if any(not entry.is_file() or entry.resolve() != entry for entry in (target, jar)):
        parser.error("Expected the pinned DJ2 client files in the staging directory")
    with ZipFile(jar) as source:
        english = source.read("assets/enderio/lang/en_us.lang")
    base = target.read_bytes()
    result = corrected(base, english)
    if result != base:
        atomic_write(target, result)
    print(TARGET.as_posix())


if __name__ == "__main__":
    main()
