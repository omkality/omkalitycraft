"""Fill missing CTE2 Russian locale keys from the pinned RTF Extension release."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from launcher.releases import inside
from omk.localization.locale_overlay import MAX_LANG_BYTES, format_signature

RTF_SHA256 = "025a8dd0aad829a880e18de94ee5d17a72c5f3a50f9bb816de2751b84a0a2b38"
LANGUAGE = re.compile(r"assets/([a-z0-9_]+)/lang/(en_us|ru_ru)\.json")
RUSSIAN = re.compile("[А-Яа-яЁё]")
NOTICE = """# RTF Extension 2.7.0

Portions of the Russian language files were selected from RTF Extension by Kamas50
and contributors, licensed under GNU AGPL v3.0 only.

Original source distribution: https://modrinth.com/resourcepack/rtf-extension/version/Jc3ynK1l
Project source reference: https://github.com/Kamas50/RTF_Extension

OmkalityCraft filters the original editable JSON to add translations for missing
keys with compatible format arguments in CTE2 2.1.4. The resulting editable
language files are in the adjacent assets directory. The filtering script is
scripts/release/apply_cte2_resource_translations.py in OmkalityCraft.
"""


def language_table(archive: ZipFile, entry: ZipInfo) -> dict[str, str]:
    """Read a bounded JSON language table from a known archive."""
    if entry.file_size > MAX_LANG_BYTES:
        return {}
    try:
        table = json.loads(archive.read(entry).decode("utf-8-sig"))
    except UnicodeError, ValueError:
        return {}
    if not isinstance(table, dict):
        return {}
    return {key: value for key, value in table.items() if isinstance(value, str)}


def mod_languages(root: Path) -> tuple[dict, dict]:
    """Collect loaded mod translation declarations for CTE2's exact versions."""
    english: dict[str, dict[str, str]] = {}
    russian: dict[str, dict[str, str]] = {}
    for entry in sorted(inside(root, "mods").glob("*.jar")):
        path = inside(root, entry.relative_to(root).as_posix())
        with ZipFile(path) as archive:
            for file in archive.infolist():
                if match := LANGUAGE.fullmatch(file.filename):
                    namespace, locale = match.groups()
                    result = english if locale == "en_us" else russian
                    result.setdefault(namespace, {}).update(
                        language_table(archive, file)
                    )
    return english, russian


def apply(root: Path, source: Path, license_file: Path) -> dict[str, int]:
    """Use only keys missing from the installed mod version and player overlay."""
    if source.stat().st_size > 12 * 1024**2:
        raise ValueError("Unexpected locale archive size")
    if hashlib.sha256(source.read_bytes()).hexdigest() != RTF_SHA256:
        raise ValueError("Expected RTF Extension 2.7.0 archive")
    license_text = license_file.read_text(encoding="utf-8")
    if (
        "GNU AFFERO GENERAL PUBLIC LICENSE" not in license_text
        or not 32000 < len(license_text) < 40000
    ):
        raise ValueError("Expected license text for the external translations")
    english, russian = mod_languages(root)
    counts = {}
    with ZipFile(source) as archive:
        for entry in archive.infolist():
            match = LANGUAGE.fullmatch(entry.filename)
            if not match or match[2] != "ru_ru" or match[1] not in english:
                continue
            namespace = match[1]
            current = inside(root, "kubejs/" + entry.filename)
            override = json.loads(current.read_bytes()) if current.is_file() else {}
            existing = {**russian.get(namespace, {}), **override}
            original = english[namespace]
            localized = {
                key: value
                for key, value in language_table(archive, entry).items()
                if key in original
                and not (existing.get(key) or "").strip()
                and RUSSIAN.search(value)
                and format_signature(original[key]) == format_signature(value)
            }
            if localized:
                current.parent.mkdir(parents=True, exist_ok=True)
                current.write_text(
                    json.dumps(
                        {**override, **localized},
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                counts[namespace] = len(localized)
    notice = inside(root, "kubejs/NOTICE-RTF-Extension.md")
    notice.write_text(NOTICE, encoding="utf-8", newline="\n")
    inside(root, "kubejs/LICENSE-RTF-Extension.txt").write_text(
        license_text, encoding="utf-8"
    )
    return counts


def main() -> None:
    """Apply the compatible upstream lines to a prepared distribution."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_client", type=Path)
    parser.add_argument("source_zip", type=Path)
    parser.add_argument("agpl_license", type=Path)
    args = parser.parse_args()
    root = args.prepared_client.resolve(strict=True)
    counts = apply(root, args.source_zip, args.agpl_license)
    print(f"Added {sum(counts.values())} translations across {len(counts)} mods.")


if __name__ == "__main__":
    main()
