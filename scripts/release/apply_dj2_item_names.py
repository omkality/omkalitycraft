"""Apply reviewed item spellings to staged DJ2 2.23.4 client resources."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from launcher.files import atomic_write
from omk.localization.locale_overlay import MAX_LANG_BYTES, parse_lang, render_lang

REVIEW = (
    Path(__file__).resolve().parents[2]
    / "profiles/locale-overlays/dj2-2.23.4/item-spelling.json"
)


def _path(files: Path, relative: str) -> Path:
    path = files / relative
    if path.resolve() != path or not path.is_relative_to(files) or ".." in path.parts:
        raise ValueError(f"Unsafe staging path: {relative}")
    return path


def _selected(raw: bytes, keys: set[str]) -> bytes:
    # Some bundled mod locales contain malformed lines unrelated to these keys.
    if len(raw) > MAX_LANG_BYTES:
        raise ValueError("Oversized source locale")
    return "\n".join(
        line
        for line in raw.decode("utf-8-sig").splitlines()
        if line.partition("=")[0].strip() in keys
    ).encode()


def _sources(
    files: Path, mod: str, plan: dict, missing: set[str]
) -> tuple[bytes, dict]:
    keys = set(plan["entries"])
    if "jar" not in plan:
        # ContentTweaker supplies the English original in resources.
        path = _path(files, f"resources/{mod}/lang/en_us.lang")
        return _selected(path.read_bytes(), keys), {}
    jar = _path(files, "mods/" + plan["jar"])
    with ZipFile(jar) as archive:

        def read(locale: str) -> bytes:
            name = f"assets/{mod}/lang/{plan[locale]}"
            if archive.getinfo(name).file_size > MAX_LANG_BYTES:
                raise ValueError(f"Oversized locale: {name}")
            return archive.read(name)

        english = _selected(read("en"), keys)
        fallback = {}
        if missing and "ru" in plan:
            fallback = parse_lang(_selected(read("ru"), missing))
        return english, fallback


def _corrected(files: Path, mod: str, plan: dict, base: bytes) -> bytes:
    current = parse_lang(base)
    entries = plan["entries"]
    missing = entries.keys() - current.keys()
    english, fallback = _sources(files, mod, plan, missing)
    updates, additions, pins = {}, {}, {}
    for key, entry in entries.items():
        previous = current.get(key, fallback.get(key))
        text = entry["text"]
        already_applied = key in current and previous == text
        if previous is None or (
            not already_applied
            and sha256(previous.encode()).hexdigest() != entry["ru_sha256"]
        ):
            raise ValueError(f"Unreviewed Russian name: {mod}/{key}")
        pins[key] = entry["en_sha256"]
        (additions if key in missing else updates)[key] = text
    return render_lang(
        base,
        english,
        updates=updates,
        additions=additions,
        expected_source_sha256=pins,
    )


def apply_review(files: Path, review: dict) -> list[Path]:
    """Validate all source strings before writing any changed staging files."""
    files = files.resolve(strict=True)
    pending = {}
    for mod, plan in review.items():
        if not re.fullmatch(r"[a-z0-9_]+", mod):
            raise ValueError("Invalid resource domain")
        path = _path(files, f"resources/{mod}/lang/ru_ru.lang")
        base = path.read_bytes() if path.exists() else b""
        result = _corrected(files, mod, plan, base)
        if result != base:
            pending[path] = result
    for path, data in pending.items():
        atomic_write(path, data)
    return list(pending)


def main() -> None:
    """Patch the explicit staging directory before signing the pack."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=Path, required=True)
    args = parser.parse_args()
    review = json.loads(REVIEW.read_text(encoding="utf-8"))
    changed = apply_review(args.files, review)
    print(f"DJ2: checked {len(review)} locales, updated {len(changed)} files")


if __name__ == "__main__":
    main()
