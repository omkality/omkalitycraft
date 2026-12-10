"""Prepare the Linux and Apple Silicon game profiles from the verified CTE2 client."""

import argparse
import hashlib
import json
import shutil
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from launcher.releases import safe_path, sha256_file
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.cte2_early_window import style_early_window

MINECRAFT = "1.20.1"
FORGE = "1.20.1-forge-47.4.23"
JAVA_DIRECTORY = "jdk-17.0.21.1+2-jre"
LIBRARY_ORIGIN = "https://libraries.minecraft.net/"
TARGETS = {
    "linux-x64": (
        "natives-linux.jar",
        ".so",
        "",
        "5a092a0bc21de4c3d855480edd7945be9cfe157b38cdb84dac280511893bb009",
    ),
    "macos-arm64": (
        "natives-macos-arm64.jar",
        ".dylib",
        "Contents/Home",
        "398046289ca1acef2d3800d74c55a31f08b2fee32a17ee7c1c4e4ad7489f8311",
    ),
}


def lwjgl_native(path: str) -> bool:
    return path.startswith("org/lwjgl/") and "-natives-" in PurePosixPath(path).name


def library_artifacts(game: Path, platform: str) -> list[dict]:
    classifier, _, _, _ = TARGETS[platform]
    description = game / "versions" / MINECRAFT / f"{MINECRAFT}.json"
    actual = json.loads(description.read_bytes())
    if actual["id"] != MINECRAFT:
        raise ValueError(f"Expected Minecraft {MINECRAFT}")
    files = [entry["downloads"]["artifact"] for entry in actual["libraries"]]
    selected = [
        file
        for file in files
        if lwjgl_native(file["path"]) and file["path"].endswith("-" + classifier)
    ]
    expected = {
        "lwjgl",
        "lwjgl-glfw",
        "lwjgl-jemalloc",
        "lwjgl-openal",
        "lwjgl-opengl",
        "lwjgl-stb",
        "lwjgl-tinyfd",
    }
    if {PurePosixPath(file["path"]).parts[2] for file in selected} != expected:
        raise ValueError("The Minecraft descriptor does not contain all LWJGL natives")
    if platform == "macos-arm64":
        selected.extend(
            file
            for file in files
            if file["path"].startswith("ca/weblite/java-objc-bridge/")
        )
    return selected


def download_library(file: dict, cache: Path) -> Path:
    relative = safe_path(file["path"])
    url = LIBRARY_ORIGIN + file["path"]
    if file["url"] != url:
        raise ValueError(f"Unexpected download URL for {relative}")
    destination = cache / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        data = destination.read_bytes()
    else:
        with urlopen(url, timeout=25) as response:
            data = response.read(file["size"] + 1)
    if len(data) != file["size"] or hashlib.sha1(data).hexdigest() != file["sha1"]:
        raise ValueError(f"Minecraft library checksum mismatch for {relative}")
    if not destination.exists():
        destination.write_bytes(data)
    return destination


def build(
    source: Path, java_archive: Path, output: Path, cache: Path, platform: str
) -> None:
    source, output = source.resolve(), output.resolve()
    if output.exists() or output.is_relative_to(source):
        raise ValueError("Choose a new output directory outside the Windows files")
    _, native_extension, java_home, expected_java = TARGETS[platform]
    if sha256_file(java_archive) != expected_java:
        raise ValueError(f"Temurin archive checksum mismatch for {platform}")
    profile = PROJECT_ROOT / "profiles/client-launch/cte2/windows-x64.json"
    launch = json.loads(profile.read_bytes())
    launch["java"] = "runtime/temurin17/bin/java"
    launch["classpath"] = [
        path
        for path in launch["classpath"]
        if not lwjgl_native(path.removeprefix("libraries/"))
    ]
    if platform == "macos-arm64":
        launch["jvm_args"].append("-XstartOnFirstThread")

    def exclude(folder: str, names: list[str]) -> list[str]:
        relative = Path(folder).relative_to(source).as_posix()
        if relative == ".":
            return [
                name for name in names if name == "runtime" or name.startswith(".omk-")
            ]
        if relative == f"versions/{FORGE}":
            return ["natives"]
        return [
            name
            for name in names
            if lwjgl_native(f"{relative.removeprefix('libraries/')}/{name}")
        ]

    artifacts = library_artifacts(source, platform)
    downloaded = [(item, download_library(item, cache)) for item in artifacts]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix="cte2-build-") as directory:
        temporary = Path(directory)
        candidate = temporary / "candidate"
        game = candidate / "files"
        shutil.copytree(source, game, ignore=exclude, copy_function=shutil.copyfile)
        style_early_window(game)
        with tarfile.open(java_archive, "r:gz") as archive:
            archive.extractall(temporary / "java", filter="data")
        runtime = temporary / "java" / JAVA_DIRECTORY / java_home
        shutil.copytree(runtime, game / "runtime/temurin17")
        if not (game / launch["java"]).stat().st_mode & 0o100:
            raise ValueError("The Java entry point must be executable")

        natives = game / launch["natives"]
        natives.mkdir()
        for item, artifact in downloaded:
            relative = "libraries/" + item["path"]
            destination = game / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(artifact, destination)
            launch["classpath"].append(relative)
            if lwjgl_native(item["path"]):
                with ZipFile(artifact) as bundle:
                    for entry in bundle.infolist():
                        name = PurePosixPath(entry.filename).name
                        if name.endswith(native_extension):
                            (natives / name).write_bytes(bundle.read(entry))
        if not (natives / f"libglfw{native_extension}").is_file():
            raise ValueError("The platform GLFW library was not extracted")
        if not all(
            (game / safe_path(path)).is_file()
            for path in [*launch["classpath"], *launch["module_path"], launch["agent"]]
        ):
            raise ValueError("The launch profile refers to a missing library")
        (candidate / "launch.json").write_text(
            json.dumps(launch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        candidate.rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows-files", required=True, type=Path)
    parser.add_argument("--java-archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=TARGETS)
    args = parser.parse_args()
    build(args.windows_files, args.java_archive, args.output, args.cache, args.platform)


if __name__ == "__main__":
    main()
