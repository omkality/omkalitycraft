"""Assemble signed-release inputs for Pumpkin and Horizon on Unix."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from launcher.horizon_profile import horizon_address
from launcher.releases import inside, read_release, sha256_file
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.build_cte2_unix_client import download_library

JAVA_DIR = "jdk-25.0.5.1+2-jre"
JAVA = {
    "linux-x64": (
        "",
        "2edef9e4f81ec5ee426d023336d4cfbd7b4644e99884e7a73a6a867b70b17acf",
    ),
    "macos-arm64": (
        "Contents/Home",
        "70adbb3ce5cf924c8b60dd84272fdd5fba6d021014aa0c1f5cf66a198bd270c5",
    ),
}
MOJANG_VERSION_SHA256 = {
    "pumpkin": "8a4cb6267e43a4464f1a16ccaf81d44633ccffd1e2b201eb0b7c9edca1ff5382",
    "horizon": "fc2263b7b01e273f1beaeb0ab5a740bb7f4e2f2e76a0f7719060979208a845e0",
}
ALSA_SHA256 = "40559c1b9bb6928871a4455599de33e36e3dfc5bc6588b733dc38a48740a321e"
NATIVES = {
    "linux-x64": ("linux", {"natives-linux", "linux-x86_64"}),
    "macos-arm64": ("osx", {"natives-macos-arm64", "osx-aarch_64"}),
}
HORIZON_ROOT = {
    "LICENSE",
    "horizon-wasm-std.wasm",
    "research-lock.json",
}
HORIZON_DIRECTORIES = (
    "LICENSES/",
    "exporters/",
    "mods/horizon/src/test/java/dev/horizonlab/parity/",
)


def original_version(path: Path, pack: str) -> dict:
    """Load the exact Mojang version document accepted by the selected runtime."""
    if sha256_file(path) != MOJANG_VERSION_SHA256[pack]:
        raise ValueError("Expected the pinned Minecraft 26.3 version document")
    return json.loads(path.read_bytes())


def pumpkin_libraries(version: dict, platform: str) -> list[dict]:
    """Select the original libraries and the target's native classifiers."""
    system, classifiers = NATIVES[platform]
    artifacts = []
    for library in version["libraries"]:
        rules = library.get("rules", [])
        if rules and not any(
            rule == {"action": "allow", "os": {"name": system}} for rule in rules
        ):
            continue
        coordinates = library["name"].split(":")
        if len(coordinates) == 4 and coordinates[3] not in classifiers:
            continue
        artifacts.append(library["downloads"]["artifact"])
    return artifacts


def portable_java(archive: Path, folder: Path, platform: str) -> None:
    """Install verified Temurin into the package and preserve its executable modes."""
    relative, digest = JAVA[platform]
    if sha256_file(archive) != digest:
        raise ValueError(f"Temurin archive checksum mismatch for {platform}")
    with TemporaryDirectory(dir=folder.parent, prefix="portable-java-") as name:
        root = Path(name)
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(root, filter="data")
        shutil.copytree(root / JAVA_DIR / relative, folder)
    if not (folder / "bin/java").stat().st_mode & 0o100:
        raise ValueError("The bundled Java entry point must be executable")


def _pumpkin(args, files: Path) -> dict:
    keys = json.loads((PROJECT_ROOT / "launcher/assets/release-keys.json").read_bytes())
    windows = read_release((args.windows_pack / "manifest.json").read_bytes(), keys)
    if (windows.pack_id, windows.minecraft, windows.platform) != (
        "pumpkin",
        "26.3",
        "windows-x64",
    ):
        raise ValueError("Expected the signed Pumpkin 26.3 Windows pack")
    source = (args.windows_pack / "files").resolve(strict=True)
    launch = dict(windows.launch)
    main = "versions/26.3/26.3.jar"
    payloads = {main, launch["agent"], launch["logging"]}
    copied = set()
    for artifact in windows.files:
        name = artifact.path
        if name not in payloads and not name.startswith("assets/"):
            continue
        original = inside(source, name)
        if (
            original.stat().st_size != artifact.size
            or sha256_file(original) != artifact.sha256
        ):
            raise ValueError(f"The signed Windows file does not match: {name}")
        target = inside(files, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        copied.add(name)
    if not payloads <= copied or "assets/indexes/34-pumpkin.json" not in copied:
        raise ValueError("Missing Pumpkin assets or signed Java entry files")

    version = original_version(args.minecraft, "pumpkin")
    classpath = []
    for entry in pumpkin_libraries(version, args.platform):
        relative = "libraries/" + entry["path"]
        target = inside(files, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(download_library(entry, args.cache), target)
        classpath.append(relative)
    portable_java(args.java, files / "runtime", args.platform)
    launch.update(java="runtime/bin/java", classpath=[*classpath, main])
    if args.platform == "macos-arm64":
        icon = "branding/pumpkin.png"
        (files / "branding").mkdir()
        shutil.copyfile(PROJECT_ROOT / "launcher/assets" / icon, files / icon)
        launch["dock_icon"] = icon
        launch["jvm_args"] = ["-XstartOnFirstThread", *launch["jvm_args"]]
    return launch


def _check_archive(path: Path, lock: dict, name: str) -> None:
    package = lock["assets"][name]
    if (
        path.stat().st_size != package["bytes"]
        or sha256_file(path) != package["sha256"]
    ):
        raise ValueError(f"{name} does not match its signed pin")


def _horizon_resources(upstream: Path, runtime: Path, *, linux: bool) -> None:
    # The pinned nightly ships precompiled Java exporters in the Linux archive.
    # On macOS only the portable data is shared. Both programs are built locally.
    required = HORIZON_ROOT | ({"horizon-prepare"} if linux else set())
    with tarfile.open(upstream, "r:gz") as archive:
        for entry in archive:
            relative = entry.name.removeprefix("horizon-linux-x86_64/")
            if not entry.isfile() or not (
                relative in required or relative.startswith(HORIZON_DIRECTORIES)
            ):
                continue
            target = inside(runtime, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as source, target.open("wb") as stream:
                shutil.copyfileobj(source, stream)
            target.chmod(entry.mode & 0o755)
    if (
        not all((runtime / name).is_file() for name in required)
        or not (runtime / "exporters").is_dir()
    ):
        raise ValueError("The Horizon resource preparation files are missing")


def _horizon_linux(args, runtime: Path) -> None:
    with args.client.open("rb") as binary:
        header = binary.read(20)
    if not header.startswith(b"\x7fELF\x02\x01") or header[18:20] != b"\x3e\x00":
        raise ValueError("Expected the patched Linux x86-64 Horizon client")
    shutil.copyfile(args.client, runtime / "horizon-client").chmod(0o755)

    audio = args.alsa / "usr/lib/x86_64-linux-gnu/libasound.so.2.0.0"
    if sha256_file(audio) != ALSA_SHA256:
        raise ValueError("Expected the pinned Ubuntu ALSA runtime")
    library = runtime / "lib"
    library.mkdir()
    shutil.copyfile(audio, library / "libasound.so.2")
    shutil.copyfile(
        args.alsa / "usr/share/doc/libasound2t64/copyright", library / "ALSA-LICENSE"
    )
    shutil.copytree(
        args.alsa / "usr/share/alsa", library / "alsa", ignore_dangling_symlinks=True
    )


def _stage_macos_program(binary: Path, runtime: Path) -> None:
    subprocess.run(["lipo", binary, "-verify_arch", "arm64"], check=True)
    shutil.copyfile(binary, runtime / binary.name).chmod(0o755)


def _horizon_macos(source: Path, lock: dict, runtime: Path) -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("Build the Horizon macOS client on Apple Silicon")
    _check_archive(source, lock, "horizon-source.tar.gz")
    patches = PROJECT_ROOT / "deploy/game/horizon"
    with TemporaryDirectory(prefix="omk-horizon-") as directory:
        work = Path(directory).resolve()
        with tarfile.open(source, "r:gz") as archive:
            archive.extractall(work, filter="data")
        tree = work / ("horizon-" + lock["revision"][:7])
        subprocess.run(
            [
                "git",
                "apply",
                "--no-index",
                patches / "project-session.patch",
                patches / "branding.patch",
                patches / "player-experience.patch",
                patches / "discord-presence.patch",
            ],
            cwd=tree,
            env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work)},
            check=True,
        )
        target = work / "target"
        rust = (tree / "tools/ci/rust-version").read_text(encoding="utf-8").strip()
        subprocess.run(
            [
                "cargo",
                f"+{rust}",
                "build",
                "--locked",
                "--release",
                "--target-dir",
                target,
                "--target",
                "aarch64-apple-darwin",
                "-p",
                "horizon-game",
                "--bin",
                "horizon-client",
                "-p",
                "horizon-prepare",
                "--bin",
                "horizon-prepare",
            ],
            cwd=tree,
            env={
                **os.environ,
                "RUSTFLAGS": "",
                "HORIZON_VERSION": lock["tag"],
                "HORIZON_GAME_BUILD_ID": lock["revision"],
            },
            check=True,
        )
        for name in ("horizon-client", "horizon-prepare"):
            binary = target / "aarch64-apple-darwin/release" / name
            _stage_macos_program(binary, runtime)


def _horizon(args, files: Path) -> dict:
    linux = args.platform == "linux-x64"
    if linux and (not args.alsa or not args.client or args.source):
        raise ValueError("Linux requires --client and --alsa")
    if not linux and (not args.source or args.client or args.alsa):
        raise ValueError("macOS requires --source instead of --client and --alsa")
    server = horizon_address(args.server)
    lock = json.loads((PROJECT_ROOT / "deploy/game/horizon/upstream.json").read_bytes())
    _check_archive(args.upstream, lock, "horizon-linux-x86_64.tar.gz")
    original_version(args.minecraft, "horizon")
    runtime = files / "horizon"
    runtime.mkdir()
    _horizon_resources(args.upstream, runtime, linux=linux)
    shutil.copyfile(args.minecraft, runtime / "version.json")
    portable_java(args.java, runtime / "java", args.platform)
    if linux:
        _horizon_linux(args, runtime)
    else:
        _horizon_macos(args.source, lock, runtime)
    return {"server": server}


def main() -> None:
    """Assemble a new files directory and its portable launch parameters."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minecraft", required=True, type=Path)
    parser.add_argument("--java", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    commands = parser.add_subparsers(dest="pack", required=True)
    pumpkin = commands.add_parser("pumpkin")
    pumpkin.add_argument("--windows-pack", required=True, type=Path)
    pumpkin.add_argument("--platform", required=True, choices=NATIVES)
    pumpkin.add_argument("--cache", required=True, type=Path)
    horizon = commands.add_parser("horizon")
    horizon.add_argument("--upstream", required=True, type=Path)
    horizon.add_argument("--platform", choices=NATIVES, default="linux-x64")
    horizon.add_argument("--client", type=Path, help="Patched Linux x64 client")
    horizon.add_argument("--alsa", type=Path, help="Linux ALSA runtime")
    horizon.add_argument(
        "--source", type=Path, help="Pinned source archive for Apple Silicon"
    )
    horizon.add_argument("--server", required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("Choose a new output directory")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent, prefix="vanilla-build-") as name:
        build = Path(name) / "pack"
        files = build / "files"
        files.mkdir(parents=True)
        launch = (_pumpkin if args.pack == "pumpkin" else _horizon)(args, files)
        (build / "launch.json").write_text(
            json.dumps(launch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        build.rename(args.output)


if __name__ == "__main__":
    main()
