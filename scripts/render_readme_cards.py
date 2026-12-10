"""Render the README cards from the same server profiles as the launcher."""

import argparse
import re
from html import escape
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from launcher.horizon_profile import HORIZON
from launcher.pumpkin_preview import PUMPKIN
from omk.shared.profiles import load_profiles

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "launcher" / "assets"
FONT = ASSETS / "fonts" / "Rubik.ttf"
WIDTH, HEIGHT = 880, 264
ACCENTS = {
    "dj2": "#c4aeff",
    "cte2": "#efbe9b",
    "horizon": "#b6b2fa",
    "pumpkin": "#ffbc80",
}


def rounded_mask(
    bounds: tuple[int, int, int, int], radius: int, outline_width: int = 0
) -> Image.Image:
    scale = 4
    mask = Image.new("L", (WIDTH * scale, HEIGHT * scale))
    draw = ImageDraw.Draw(mask)
    scaled = tuple(coordinate * scale for coordinate in bounds)
    if outline_width:
        draw.rounded_rectangle(
            scaled, radius * scale, outline=255, width=outline_width * scale
        )
    else:
        draw.rounded_rectangle(scaled, radius * scale, fill=255)
    return mask.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


def backdrop() -> Image.Image:
    outer = (1, 1, 879, 263)
    inner = (25, 27, 245, 237)
    mask = rounded_mask(outer, 28)
    diagonal = Image.new("L", mask.size)
    diagonal.putdata(
        [
            round(255 * (0.87 * x / (WIDTH - 1) + 0.13 * y / (HEIGHT - 1)))
            for y in range(HEIGHT)
            for x in range(WIDTH)
        ]
    )
    gradient = ImageOps.colorize(diagonal, "#212834", "#12161c")
    card = gradient.convert("RGBA")
    card.putalpha(mask)
    card.paste("#35414f", mask=rounded_mask(outer, 28, 2))
    card.paste("#101419", mask=rounded_mask(inner, 22))
    card.paste("#34404c", mask=rounded_mask(inner, 22, 2))
    return card


def write_line(
    draw: ImageDraw.ImageDraw, text: str, top: int, size: int, color: str
) -> None:
    for points in range(size, 15, -1):
        font = ImageFont.truetype(FONT, points, layout_engine=ImageFont.Layout.BASIC)
        if draw.textlength(text, font=font) <= 570:
            draw.text((282, top), text, font=font, fill=color)
            return
    raise ValueError(f"README card text is too long: {text}")


def render_card(
    base: Image.Image, artwork: Path, title: str, subtitle: str, accent: str
) -> Image.Image:
    card = base.copy()
    with Image.open(artwork) as source:
        logo = ImageOps.contain(
            source.convert("RGBA"), (188, 172), Image.Resampling.LANCZOS
        )
    card.alpha_composite(logo, (135 - logo.width // 2, 132 - logo.height // 2))
    draw = ImageDraw.Draw(card)
    write_line(draw, title, 65, 42, "#edf2f7")
    write_line(draw, subtitle, 151, 27, accent)
    return card


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="check the cards without writing"
    )
    args = parser.parse_args()
    base = backdrop()
    readme = ROOT / "README.md"
    original = readme.read_text(encoding="utf-8")
    markdown = original
    outdated = []
    profiles = {profile.id: profile for profile in (*load_profiles(), HORIZON, PUMPKIN)}

    for pack_id, accent in ACCENTS.items():
        profile = profiles[pack_id]
        title = profile.name.rsplit(" · ", 1)[-1]
        if pack_id == HORIZON.id:
            subtitle = f"Minecraft {profile.minecraft} · Нативный клиент"
        else:
            edition = "Minecraft Java" if pack_id == PUMPKIN.id else "Minecraft"
            subtitle = f"{profile.pack_version} · {edition} {profile.minecraft}"
        image_path = f"docs/readme/{pack_id}.png"
        target = ROOT / image_path
        expected = render_card(base, ASSETS / profile.artwork, title, subtitle, accent)
        pattern = rf'(<img src="{re.escape(image_path)}" alt=")[^"]*(">)'
        markdown, replacements = re.subn(
            pattern,
            lambda match, alt=escape(f"{title}, {subtitle}"): match[1] + alt + match[2],
            markdown,
        )
        if replacements != 1:
            raise ValueError(f"Expected one README image for {profile.id}")

        if args.check:
            if target.is_file():
                with Image.open(target) as actual:
                    if (
                        actual.size == expected.size
                        and actual.tobytes() == expected.tobytes()
                    ):
                        continue
            outdated.append(image_path)
        else:
            expected.save(target, optimize=True)

    if markdown != original:
        if args.check:
            outdated.append("README.md")
        else:
            readme.write_text(markdown, encoding="utf-8", newline="\n")
    if outdated:
        print(
            f"Карточки устарели ({', '.join(outdated)}). Запустите python -m scripts.render_readme_cards"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
