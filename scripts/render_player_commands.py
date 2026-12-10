"""Render the native server references from the launcher player guides."""

import argparse
from pathlib import Path

from launcher.pack.player_guides import PACK_GUIDES

ROOT = Path(__file__).resolve().parents[1]
GUIDES = {"horizon": "Horizon", "pumpkin": "Pumpkin"}


def render(pack: str, title: str) -> str:
    guide = PACK_GUIDES[pack]
    lines = [
        f"# Команды и правила {title}",
        "",
        "[Все серверы](README.md)",
        "",
        "Команда `/rghelp` объясняет, как занять чанк и добавить друга.",
        "",
        "## Спавн и участки",
        "",
        guide.claims_intro.replace("/guide", "`/guide`"),
        "",
        "Спавн защищён. Для строительства используйте участок за пределами спавна.",
        "У каждого игрока есть 50 приватов суммарно по всем измерениям этого сервера.",
        "",
    ]
    for heading, commands in guide.commands:
        if heading == "Памятка в чате":
            continue
        lines += [f"## {heading}", "", "| Команда | Действие |", "| --- | --- |"]
        for command, detail in commands:
            lines.append(f"| `{command}` | {detail} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    outdated = []
    for pack, title in GUIDES.items():
        path = ROOT / "docs" / "commands" / f"{pack}.md"
        expected = render(pack, title)
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != expected:
                outdated.append(path.relative_to(ROOT).as_posix())
        else:
            path.write_text(expected, encoding="utf-8", newline="\n")
    if outdated:
        print(
            "Справочники устарели. Запустите python -m scripts.render_player_commands",
            *outdated,
            sep="\n",
        )
    return int(bool(outdated))


if __name__ == "__main__":
    raise SystemExit(main())
