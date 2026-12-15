"""Apply CTE2 client defaults before signing the prepared pack."""

import argparse
import re
from pathlib import Path

from launcher.pack.client_defaults import (
    _CTE2_BINDINGS,
    _CTE2_DISPLAY_OPTIONS,
    _CTE2_OPTIONS,
)
from launcher.releases import inside
from scripts.release.cte2_early_window import style_early_window

REPLACED_FILES = (
    "config/shouldersurfing-client.toml",
    "config/defaultoptions/options.txt",
    "config/defaultoptions/keybindings.txt",
)
RETIRED_MOD = "mods/CraftPresence-2.7.1+1.20.1-forge.jar"


def _replace_options(path: Path, updates: dict[str, str], separator: str) -> None:
    data = path.read_text(encoding="utf-8")
    for option, value in updates.items():
        pattern = rf"^([ \t]*{re.escape(option)}{re.escape(separator)}).*$"
        data, matches = re.subn(
            pattern,
            lambda match, value=value: match[1] + value,
            data,
            flags=re.MULTILINE,
        )
        if matches != 1:
            raise ValueError(f"{path.name}: expected one {option}")
    path.write_text(data, encoding="utf-8", newline="\n")


def apply(root: Path) -> None:
    """Set CTE2 player defaults and let the launcher own its Discord status."""
    root = root.resolve(strict=True)
    _replace_options(
        inside(root, REPLACED_FILES[0]),
        {
            "default_perspective": '"FIRST_PERSON"',
            "remember_last_perspective": "false",
        },
        " = ",
    )
    _replace_options(
        inside(root, REPLACED_FILES[1]),
        {"lang": "ru_ru", **_CTE2_OPTIONS, **_CTE2_DISPLAY_OPTIONS},
        ":",
    )
    reset = inside(root, "config/defaultoptions/options_defaults.txt")
    if reset.is_file():
        _replace_options(reset, {"guiScale": _CTE2_DISPLAY_OPTIONS["guiScale"]}, ":")
    _replace_options(
        inside(root, REPLACED_FILES[2]),
        {key: value + ":NONE" for key, value in _CTE2_BINDINGS.items()},
        ":",
    )
    inside(root, RETIRED_MOD).unlink(missing_ok=True)
    style_early_window(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_client", type=Path)
    apply(parser.parse_args().prepared_client)
