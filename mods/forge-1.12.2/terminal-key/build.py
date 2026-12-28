"""Build the separate DJ2 terminal-key module from local dependencies only."""

import argparse
import hashlib
import json
import lzma
import os
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
PINS = json.loads((ROOT.parent / "build-tools.json").read_text(encoding="utf-8"))
RELEASE = json.loads((ROOT.parent / "versions.json").read_text(encoding="utf-8"))[
    "dj2_terminal_key"
]
NAME = "OmkTerminalKey-1.12.2-" + RELEASE["version"] + ".jar"


def checked(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected dependency {path.name}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dj2", type=Path, required=True)
    parser.add_argument("--ecj", type=Path, required=True)
    args = parser.parse_args()
    dj2 = args.dj2.resolve()
    java = dj2 / "runtime/jre/bin" / ("java.exe" if os.name == "nt" else "java")
    ecj = checked(args.ecj.resolve(), PINS["compiler"]["sha256"])
    libs, mods = dj2 / "libraries", dj2 / "mods"
    asm = checked(
        libs / "org/ow2/asm/asm-debug-all/5.2/asm-debug-all-5.2.jar",
        "254b82bec9da4f8efbc8b1f93ab2b87f7465227a82b36cf3d05d9e77a0e8dd2e",
    )
    forge = checked(
        libs
        / "net/minecraftforge/forge/1.12.2-14.23.5.2860/forge-1.12.2-14.23.5.2860.jar",
        PINS["forge"]["sha256"],
    )
    game = checked(
        dj2 / "versions/1.12.2/1.12.2.jar",
        "8ada07da5ee77dad3527bd7278fbd05ee1fc8a597813b216a871a2d7d64cc64f",
    )
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    if build.resolve() != build:
        raise ValueError("Invalid prototype build path")
    abi = build / "abi.jar"

    def run(*argv):
        subprocess.run([java, *argv], cwd=build, check=True)

    def compile_to(target, inputs, sources):
        run(
            "-jar",
            ecj,
            "-1.8",
            "-proc:none",
            "-encoding",
            "UTF-8",
            "-classpath",
            os.pathsep.join(map(str, inputs)),
            "-d",
            target,
            *sources,
        )

    with tempfile.TemporaryDirectory(dir=build) as temp:
        stage = Path(temp)
        compile_to(stage, [asm], [ROOT / "dev/CompileAbi.java"])
        mapping = stage / "deobf.srg"
        with ZipFile(forge) as jar:
            mapping.write_bytes(
                lzma.decompress(jar.read("deobfuscation_data-1.12.2.lzma"))
            )
        run(
            "-cp",
            os.pathsep.join(map(str, [stage, asm])),
            "CompileAbi",
            mapping,
            stage / "abi.jar",
            game,
            forge,
        )
        (stage / "abi.jar").replace(abi)
        deps = [
            abi,
            checked(
                mods / "ae2-uel-v0.56.4.jar",
                "3505d2e31e9c48a0c96ca058fcde8a6a50b7d673e13af488a398878d6d33b698",
            ),
            checked(mods / "FTBLib-5.4.7.2.jar", PINS["ftblib"]["sha256"]),
            checked(
                mods / "FTBUtilities-5.4.1.131.jar",
                "e458fe39aba9ba28122496e54f826e4f61df515ed1f8d0c70cc9e56f67a5404a",
            ),
            checked(
                mods / "!mixinbooter-10.7.jar",
                "8bb53080aede2d2b1e1c5f713bbf49a38f20add8caa3d52fabcdf8a536b55a18",
            ),
            *sorted(f for f in libs.rglob("*.jar") if f != forge),
        ]
        classes = stage / "classes"
        compile_to(classes, deps, sorted((ROOT / "src").rglob("*.java")))
        tests = sorted((ROOT / "tests").rglob("*.java"))
        if tests:
            compile_to(stage / "tests", [classes, *deps], tests)
            run(
                "-ea",
                "-cp",
                os.pathsep.join(map(str, [classes, stage / "tests", *deps])),
                "net.omkality.terminalkey.ControlTest",
            )
        with ZipFile(stage / NAME, "w") as archive:

            def add(name, data):
                entry = ZipInfo(name)
                entry.create_system = 0
                archive.writestr(entry, data, compress_type=ZIP_DEFLATED)

            add("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\n\r\n")
            for path in sorted((classes / "net/omkality/terminalkey").rglob("*.class")):
                add(path.relative_to(classes).as_posix(), path.read_bytes())
            for path in sorted((ROOT / "resources").rglob("*")):
                if path.is_file():
                    add(
                        path.relative_to(ROOT / "resources").as_posix(),
                        path.read_bytes(),
                    )
        verify_jar(stage / NAME)
        target = build / NAME
        (stage / NAME).replace(target)
        print(target, hashlib.sha256(target.read_bytes()).hexdigest())


def verify_jar(path):
    """Reject missing demo assets, test classes and dependencies in the mod."""
    if RELEASE["file"] != NAME:
        raise ValueError("Terminal key filename does not match the release")
    checked(path, RELEASE["sha256"])
    assets = "assets/omkterminalkey/"
    classes = "net/omkality/terminalkey/"
    required = {
        "pack.mcmeta",
        "mixins.omkterminalkey.json",
        "META-INF/MANIFEST.MF",
        classes + "TerminalKey.class",
        classes + "LateLoader.class",
        classes + "mixin/ActivationMixin.class",
        classes + "mixin/CraftingPartMixin.class",
        classes + "client/TerminalKeyClient.class",
        assets + "textures/items/terminal_key.png",
        assets + "models/item/terminal_key.json",
        assets + "recipes/terminal_key.json",
        assets + "lang/en_us.lang",
        assets + "lang/ru_ru.lang",
    }
    with ZipFile(path) as jar:
        names = set(jar.namelist())
        if jar.testzip() or not required <= names or len(names) != len(jar.infolist()):
            raise ValueError("Invalid prototype payload")
        # Without format 3 Forge uses the legacy mixed-case language filenames.
        meta = json.loads(jar.read("pack.mcmeta"))["pack"]
        if meta["pack_format"] != 3 or not meta["description"].strip():
            raise ValueError("Forge 1.12.2 needs a format 3 resource pack")
        item = "item.omkterminalkey.terminal_key.name"
        keys = {
            "omkterminalkey." + status
            for status in (
                "bound",
                "released",
                "unbound",
                "mine",
                "busy",
                "occupied",
                "denied",
                "unavailable",
                "changed",
                "no_crafting",
            )
        } | {item}
        for language in ("ru_ru", "en_us"):
            lines = (
                jar.read(assets + "lang/" + language + ".lang")
                .decode("utf-8")
                .splitlines()
            )
            strings = dict(line.split("=", 1) for line in lines)
            if (
                len(lines) != len(keys)
                or strings.keys() != keys
                or any(not text.strip() or text == key for key, text in strings.items())
            ):
                raise ValueError("Incomplete terminal-key translations")
            if strings["omkterminalkey.occupied"].count("%s") != 1:
                raise ValueError("Wrong number of owner-name placeholders")
            if language == "ru_ru" and strings[item] != "Ключ от МЭ-терминала":
                raise ValueError("Unexpected Russian key title")
        for name in names:
            data = jar.read(name)
            if name.endswith(".class"):
                if (
                    not name.startswith(classes)
                    or name.endswith("Test.class")
                    or data[:8] != bytes.fromhex("cafebabe00000034")
                ):
                    raise ValueError(f"Unexpected class {name}")
            elif name not in required:
                raise ValueError(f"Unexpected resource {name}")
            elif name.endswith(".json"):
                json.loads(data)


if __name__ == "__main__":
    main()
