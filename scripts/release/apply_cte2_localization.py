"""Apply the CTE2 2.1.4 Russian text corrections before signing the pack."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from launcher.releases import inside
from omk.shared.profiles import PROJECT_ROOT

TRANSLATIONS = PROJECT_ROOT / "profiles/locale-overlays/cte2-2.1.4"
QUESTS = "config/ftbquests/quests"
TITLE = re.compile(
    r'(?m)^([ \t]*(?:title|subtitle):[ \t]*)("(?:[^"\\\r\n]|\\[^\r\n])*")'
)
BOOK_PAGE = re.compile(
    r'(?m)^([ \t]*)("\{\\"text\\"(?:[^"\\\r\n]|\\[^\r\n])*")(?=[ \t]*,?[ \t\r]*$)'
)
MOWZIE_JAR = "mods/mowziesmobs-1.8.2.jar"
MOWZIE_RUSSIAN = "assets/mowziesmobs/lang/ru_ru.json"
MOWZIE_HASH = "e702623145df58d884ff25d1640c7d5d8407aa8fea202b297738b40a62e6d104"
LANGUAGE_ENTRY = re.compile(
    r'^\s*("(?:[^"\\]|\\.)+")\s*:\s*("(?:[^"\\]|\\.)*")\s*,?\s*$'
)


def quest_text_replacements() -> tuple[dict[str, str], dict[str, str]]:
    """Load translations for literal quest titles and authored book pages."""
    titles = json.loads((TRANSLATIONS / "quest-titles.json").read_bytes())
    pages = json.loads((TRANSLATIONS / "quest-book-pages.json").read_bytes())
    return {
        json.dumps(english): json.dumps(russian, ensure_ascii=False)
        for english, russian in titles.items()
    }, pages


def localize_quest_text(
    source: str, titles: dict[str, str], pages: dict[str, str]
) -> str:
    """Replace known player-facing literals while preserving the quest structure."""

    def book_page(match: re.Match[str]) -> str:
        # Some pack books store an unescaped line break in the inner JSON text.
        page = json.loads(json.loads(match[2]), strict=False)
        original = page.get("text")
        if not isinstance(original, str) or original not in pages:
            return match[0]
        page["text"] = pages[original]
        data = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
        return match[1] + json.dumps(data, ensure_ascii=False)

    translated_titles = TITLE.sub(
        lambda match: match[1] + titles.get(match[2], match[2]), source
    )
    return BOOK_PAGE.sub(book_page, translated_titles)


def apply_quest_text(root: Path) -> int:
    """Apply the literal text translations to prepared chapters and rewards."""
    titles, pages = quest_text_replacements()
    changed = 0
    for name in ("chapters", "reward_tables"):
        folder = inside(root, f"{QUESTS}/{name}")
        if not folder.is_dir():
            raise ValueError(f"Missing CTE2 quest folder {name}")
        for entry in sorted(folder.glob("*.snbt")):
            path = inside(root, entry.relative_to(root).as_posix())
            text = path.read_bytes().decode("utf-8")
            localized = localize_quest_text(text, titles, pages)
            if localized != text:
                path.write_bytes(localized.encode("utf-8"))
                changed += 1
    return changed


def recover_mowzie_russian(root: Path) -> int:
    """Restore complete entries from the malformed upstream Russian file."""
    with ZipFile(inside(root, MOWZIE_JAR)) as jar:
        raw = jar.read(MOWZIE_RUSSIAN)
        english = json.loads(jar.read("assets/mowziesmobs/lang/en_us.json"))
    if hashlib.sha256(raw).hexdigest() != MOWZIE_HASH:
        raise ValueError("Unexpected Mowzie's Mobs language input")
    russian: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        if match := LANGUAGE_ENTRY.fullmatch(line):
            key, value = json.loads(match[1]), json.loads(match[2])
            if key in english and value.strip():
                russian[key] = value
    destination = inside(root, "kubejs/" + MOWZIE_RUSSIAN)
    previous = json.loads(destination.read_bytes()) if destination.is_file() else {}
    destination.parent.mkdir(parents=True, exist_ok=True)
    localized = {**russian, **previous}
    destination.write_text(
        json.dumps(localized, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return len(localized)


def main() -> None:
    """Apply both corrections to a prepared distribution directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_client", type=Path)
    root = parser.parse_args().prepared_client.resolve(strict=True)
    quests = apply_quest_text(root)
    entries = recover_mowzie_russian(root)
    print(f"Quest files changed: {quests}. Mowzie's Mobs Russian entries: {entries}.")


if __name__ == "__main__":
    main()
