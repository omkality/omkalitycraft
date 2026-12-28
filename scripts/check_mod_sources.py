"""Review the exact tracked publication boundary, not ignored local build data."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "mods/forge-1.12.2/"
PUMPKIN_SOURCES = {
    "mods/pumpkin/utilities/Cargo.lock",
    "mods/pumpkin/utilities/Cargo.toml",
    "mods/pumpkin/utilities/src/claims.rs",
    "mods/pumpkin/utilities/src/lib.rs",
    "mods/pumpkin/utilities/src/moderation.rs",
}
HORIZON_SOURCES = {
    "mods/horizon/utilities/Cargo.toml",
    "mods/horizon/utilities/horizon-mod.toml",
    "mods/horizon/utilities/src/lib.rs",
    "mods/horizon/utilities/src/protection.rs",
    "mods/horizon/utilities/src/travel.rs",
}


def _verify_tracked_source(name, *, binary=False):
    data = subprocess.check_output(["git", "show", ":" + name], cwd=ROOT)
    if len(data) > 2 * 1024**2:
        raise ValueError("Public source object exceeds size budget: " + name)
    if not binary:
        data.decode("utf-8")


def main():
    names = (
        subprocess.check_output(["git", "ls-files", "-z", "--", "mods/"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    outside = {name for name in names if name and not name.startswith(PREFIX)}
    expected_top_level = {
        "mods/README.md",
        "mods/AGENTS.md",
        *PUMPKIN_SOURCES,
        *HORIZON_SOURCES,
    }
    if outside != expected_top_level:
        raise ValueError(
            f"Top-level mod source boundary differs: missing={sorted(expected_top_level - outside)}, "
            f"extra={sorted(outside - expected_top_level)}"
        )
    actual = {name.removeprefix(PREFIX) for name in names if name.startswith(PREFIX)}
    expected = set(
        json.loads((ROOT / PREFIX / "public-files.json").read_text())["files"]
    )
    if actual != expected:
        raise ValueError(
            f"Public mod boundary differs: missing={sorted(expected - actual)}, extra={sorted(actual - expected)}"
        )
    for name in sorted(actual):
        path = Path(name)
        if {"lab", "validation", "tools", "build", ".git"} & set(path.parts):
            raise ValueError("Private/build directory is tracked: " + name)
        allowed = {".java", ".py", ".md", ".json", ".properties", ".png"}
        if path.suffix.lower() not in allowed and name not in {
            ".gitignore",
            ".gitattributes",
            ".dockerignore",
            "Dockerfile.build",
            "client/resources/pack.mcmeta",
            "client/resources/assets/omkalityclient/lang/en_us.lang",
            "client/resources/assets/omkalityclient/lang/ru_ru.lang",
            "terminal-key/resources/pack.mcmeta",
            "terminal-key/resources/assets/omkterminalkey/lang/en_us.lang",
            "terminal-key/resources/assets/omkterminalkey/lang/ru_ru.lang",
        }:
            raise ValueError("Non-source payload is tracked: " + name)
        _verify_tracked_source(PREFIX + name, binary=path.suffix == ".png")
    for name in sorted(PUMPKIN_SOURCES | HORIZON_SOURCES):
        _verify_tracked_source(name)
    print(
        f"Public mod source boundary: {len(actual)} Forge, {len(PUMPKIN_SOURCES)} Pumpkin "
        f"and {len(HORIZON_SOURCES)} Horizon files"
    )


if __name__ == "__main__":
    main()
