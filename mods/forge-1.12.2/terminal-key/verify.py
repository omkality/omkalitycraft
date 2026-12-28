"""Verify the standalone reservation rules and resources without a Minecraft install."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE = Path("net/omkality/terminalkey")
RESOURCES = ROOT / "resources"
ASSETS = RESOURCES / "assets/omkterminalkey"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check_resources() -> None:
    release = read_json(ROOT.parent / "versions.json")["dj2_terminal_key"]
    version = release["version"]
    source = (ROOT / "src" / PACKAGE / "TerminalKey.java").read_text("utf-8")
    if (
        f'version="{version}"' not in source
        or f'acceptableRemoteVersions="[{version}]"' not in source
        or release["file"] != f"OmkTerminalKey-1.12.2-{version}.jar"
    ):
        raise ValueError("Terminal key version mismatch")
    if read_json(RESOURCES / "pack.mcmeta")["pack"]["pack_format"] != 3:
        raise ValueError("Expected Minecraft 1.12 resource format")
    config = read_json(RESOURCES / "mixins.omkterminalkey.json")
    mixins = sorted(
        p.stem for p in (ROOT / "src" / PACKAGE / "mixin").glob("*Mixin.java")
    )
    if (
        not mixins
        or sorted(config["mixins"]) != mixins
        or config["package"] != "net.omkality.terminalkey.mixin"
        or config["compatibilityLevel"] != "JAVA_8"
        or config["required"] is not True
        or config["injectors"]["defaultRequire"] != 1
    ):
        raise ValueError(
            "Terminal key mixin registration differs from the Java sources"
        )
    recipe = read_json(ASSETS / "recipes/terminal_key.json")
    if (
        recipe["type"] != "minecraft:crafting_shaped"
        or recipe["pattern"] != [" R ", " I ", " II"]
        or recipe["key"]["I"] != {"item": "minecraft:iron_ingot"}
        or recipe["key"]["R"] != {"item": "minecraft:redstone"}
        or recipe["result"] != {"item": "omkterminalkey:terminal_key"}
    ):
        raise ValueError("Terminal key recipe differs from the documented recipe")
    model = read_json(ASSETS / "models/item/terminal_key.json")
    if model["textures"]["layer0"] != "omkterminalkey:items/terminal_key":
        raise ValueError("Unexpected terminal key texture reference")
    png = (ASSETS / "textures/items/terminal_key.png").read_bytes()
    if (
        not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        or png[16:24] != b"\x00\x00\x00\x10" * 2
        or not png.endswith(b"IEND\xaeB\x60\x82")
    ):
        raise ValueError("Expected a complete 16x16 PNG for the terminal key")
    expected = {"item.omkterminalkey.terminal_key.name"}
    messages = "bound released unbound mine busy occupied denied unavailable changed no_crafting"
    expected.update("omkterminalkey." + name for name in messages.split())
    for locale in ("en_us", "ru_ru"):
        path = ASSETS / "lang" / (locale + ".lang")
        missing = expected.copy()
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            if key not in missing or not value.strip():
                raise ValueError(
                    f"{locale}: invalid or duplicate translation for {key}"
                )
            if value.count("%s") != int(key == "omkterminalkey.occupied"):
                raise ValueError(f"{locale}: incorrect owner placeholder for {key}")
            missing.remove(key)
        if missing:
            raise ValueError(f"{locale}: missing translations {sorted(missing)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", required=True, type=Path)
    parser.add_argument("--ecj", required=True, type=Path)
    args = parser.parse_args()
    check_resources()
    pin = read_json(ROOT.parent / "build-tools.json")["compiler"]
    if hashlib.sha256(args.ecj.read_bytes()).hexdigest() != pin["sha256"]:
        raise ValueError("Unexpected ECJ checksum")
    # The CI image contains a Java 8 JRE, so compile just these two sources with ECJ.
    with tempfile.TemporaryDirectory(prefix="terminal-key-") as classes:
        subprocess.run(
            [
                args.java,
                "-jar",
                args.ecj,
                "-1.8",
                "-proc:none",
                "-encoding",
                "UTF-8",
                "-classpath",
                classes,
                "-d",
                classes,
                ROOT / "src" / PACKAGE / "Reservation.java",
                ROOT / "tests" / PACKAGE / "ControlTest.java",
            ],
            check=True,
        )
        subprocess.run(
            [args.java, "-ea", "-cp", classes, "net.omkality.terminalkey.ControlTest"],
            check=True,
        )
    print("Terminal key resources passed")


if __name__ == "__main__":
    main()
