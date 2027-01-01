"""Build a portable bundle on its target OS, from an explicit source allowlist."""

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import zipfile
from importlib.metadata import version as installed_version
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from packaging.version import Version
from PIL import Image
from tuf.api.metadata import Metadata, Root

from launcher.download_mirrors import mirror_origins
from launcher.horizon_profile import horizon_minimum
from launcher.install import current_platform
from launcher.paths import (
    MACOS_APP,
    MACOS_RUNTIME,
    bundle_entrypoint,
    runtime_directory,
)
from launcher.pumpkin_preview import PREVIEW_MINIMUM, check_preview
from launcher.releases import generation_floors
from launcher.version import VERSION
from omk.accounts.drasl import DraslClient
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.release_materials import (
    SHARED_SOURCES,
    analysis_entries,
    json_file,
    prepare_notices,
    verify_materials,
    write_materials,
)


def packaging_icon(source: Path, stage: Path) -> Path:
    """Pad the original pixels so platform converters cannot stretch a rectangle."""
    with Image.open(source) as opened:
        image = opened.convert("RGBA")
        edge = max(128, *image.size)
        canvas = Image.new("RGBA", (edge, edge))
        canvas.paste(image, ((edge - image.width) // 2, (edge - image.height) // 2))
        target = stage / "app-icon.png"
        canvas.save(target)
    return target


def _windows_version_file(stage: Path, version: str) -> Path:
    """Describe the exact launcher release in the PE version resource before signing."""
    parsed = Version(version)
    numbers = (parsed.major, parsed.minor, parsed.micro, 0)
    if max(numbers) > 65535:
        raise ValueError("Windows version fields must fit in 16 bits")
    path = stage / "version-info.txt"
    path.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, fileType=1),
  kids=[
    StringFileInfo([StringTable('040904B0', [
        StringStruct('ProductName', 'OmkalityCraft'),
        StringStruct('ProductVersion', {version!r}),
        StringStruct('FileDescription', 'OmkalityCraft Launcher'),
        StringStruct('FileVersion', {version!r}),
        StringStruct('OriginalFilename', 'OmkalityCraft.exe'),
        StringStruct('InternalName', 'OmkalityCraft')
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""",
        encoding="utf-8",
    )
    return path


def _stage_macos_app(dist: Path, bundle: Path, platform: str, version: str) -> None:
    bundle.mkdir(parents=True)
    app = bundle / MACOS_APP
    shutil.move(dist / MACOS_APP, app)
    plist = app / "Contents/Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(
        CFBundleShortVersionString=Version(version).base_version,
        CFBundleVersion=Version(version).base_version,
        OmkalityCraftVersion=version,
        # A Finder reopen can otherwise give the PyInstaller parent a Dock tile.
        # Only the Qt child promotes itself after acquiring the launcher lock.
        LSUIElement=True,
    )
    plist.write_bytes(plistlib.dumps(info))
    executable = bundle / bundle_entrypoint(platform)
    runtime = executable.with_name(MACOS_RUNTIME)
    executable.rename(runtime)
    subprocess.run(
        [
            "/usr/bin/clang",
            "-Os",
            "-fobjc-arc",
            "-framework",
            "AppKit",
            str(Path(__file__).with_name("macos_bootstrap.m")),
            "-o",
            str(executable),
        ],
        check=True,
    )
    # The former main binary can no longer use the signature of the app it belonged to.
    for code in (runtime, app):
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--sign", "-", str(code)], check=True
        )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True
    )


def _write_zip(archive: Path, bundle: Path, *, macos: bool) -> None:
    with zipfile.ZipFile(
        archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as target:
        for path in sorted(bundle.rglob("*")):
            if macos and path.is_symlink():
                raise ValueError(
                    "macOS launcher app must be portable without ZIP symlinks"
                )
            if path.is_file():
                target.write(path, path.relative_to(bundle).as_posix())


def _preview_keys(
    auth_url: str,
    api_url: str,
    version: str,
    port: int | None,
    keys: Path | None,
    horizon: bool = False,
) -> Path:
    if horizon:
        auth = urlsplit(auth_url)
        if (
            port is not None
            or auth_url != api_url
            or auth.scheme != "http"
            or auth.hostname != "127.0.0.1"
            or keys is None
            or Version(version) < Version(horizon_minimum(current_platform()))
        ):
            raise ValueError(
                "Horizon preview requires loopback and separate public keys"
            )
        return keys
    if port is None:
        if keys is not None:
            raise ValueError("Preview signing keys belong to a loopback preview build")
        return PROJECT_ROOT / "launcher/assets/release-keys.json"
    check_preview(auth_url, api_url, port)
    if keys is None or Version(version) < Version(PREVIEW_MINIMUM):
        raise ValueError(
            "Provide the preview signing public key and increase the preview launcher version"
        )
    return keys


def _check_live_profiles(auth_url, api_url, version, preview, *, pumpkin, horizon):
    for enabled, profile, minimum in (
        (pumpkin, "Pumpkin", PREVIEW_MINIMUM),
        (horizon, "Horizon", horizon_minimum(current_platform())),
    ):
        if enabled and (
            preview
            or urlsplit(api_url).scheme != "https"
            or urlsplit(auth_url).scheme != "https"
            or Version(version) < Version(minimum)
        ):
            raise ValueError(
                f"The live {profile} profile requires HTTPS and a supported launcher"
            )


def _published_mirrors(
    download_mirrors: tuple[str, ...] | list[str],
) -> tuple[str, ...]:
    mirrors = mirror_origins(download_mirrors)
    if any(urlsplit(url).scheme != "https" for url in mirrors):
        raise ValueError("Public download mirrors must serve HTTPS")
    return mirrors


def build(
    output: Path,
    root_metadata: Path,
    auth_url: str,
    api_url: str,
    version: str,
    *,
    minimum_pack_generations: dict[str, int] | None = None,
    send_client_reports: bool = False,
    pumpkin_preview_port: int | None = None,
    preview_pack_keys: Path | None = None,
    include_pumpkin: bool = False,
    include_horizon: bool = False,
    horizon_preview: bool = False,
    download_mirrors: tuple[str, ...] | list[str] = (),
    candidate: dict[str, str] | None = None,
) -> Path:
    Version(version)
    floors = generation_floors(minimum_pack_generations or {})
    if not isinstance(Metadata.from_file(str(root_metadata)).signed, Root):
        raise ValueError("Expected public TUF root metadata")
    auth_url, api_url = DraslClient(auth_url).base_url, DraslClient(api_url).base_url
    _check_live_profiles(
        auth_url,
        api_url,
        version,
        pumpkin_preview_port is not None or horizon_preview,
        pumpkin=include_pumpkin,
        horizon=include_horizon,
    )
    stage = PROJECT_ROOT / ".local/build" / uuid4().hex[:10]
    stage.mkdir(parents=True)
    for package, names in {
        "launcher": [
            path.relative_to(PROJECT_ROOT / "launcher").as_posix()
            for path in (PROJECT_ROOT / "launcher").rglob("*.py")
            if all(
                part.isidentifier() and not part.startswith(".")
                for part in path.relative_to(PROJECT_ROOT / "launcher")
                .with_suffix("")
                .parts
            )
        ],
        "omk": SHARED_SOURCES,
    }.items():
        for name in names:
            destination = stage / package / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT_ROOT / package / name, destination)
    assets = stage / "launcher/assets"
    for name in [
        "fonts/Rubik.ttf",
        "fonts/OFL.txt",
        "fonts/Monocraft-Bold.ttf",
        "fonts/Monocraft-LICENSE.txt",
        "fonts/provenance.json",
        "dj2.png",
        "cte2.png",
        "external-link.svg",
        "checkmark.svg",
        "forge-1.12.2-log4j2.xml",
        "theme.qss",
        "PRIVACY.md",
        "social-youtube.svg",
        "social-twitch.svg",
        "social-kick.svg",
        "social-telegram.svg",
        "branding/icon.png",
        "branding/eden.png",
        "branding/eden-provenance.json",
        *(
            [
                "branding/pumpkin.png",
                "branding/pumpkin-provenance.json",
            ]
            if include_pumpkin or pumpkin_preview_port is not None
            else []
        ),
        *(
            ["branding/horizon.png", "branding/horizon-provenance.json"]
            if include_horizon or horizon_preview
            else []
        ),
        "branding/provenance.json",
        "guides/cte2-quest-invite.png",
        "guides/cte2-quest-team.png",
        "guides/dj2-claims.png",
        "guides/dj2-inventory.png",
        "guides/dj2-quest-invite.png",
        "guides/dj2-quest-team.png",
        "skins/default-slim.png",
        "skins/default-classic.png",
        "skins/default-legacy.png",
        "skins/provenance.json",
    ]:
        destination = assets / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / "launcher/assets" / name, destination)
    shutil.copyfile(root_metadata, assets / "tuf-root.json")
    shutil.copyfile(
        _preview_keys(
            auth_url,
            api_url,
            version,
            pumpkin_preview_port,
            preview_pack_keys,
            horizon_preview,
        ),
        assets / "release-keys.json",
    )
    icon = packaging_icon(assets / "branding/eden.png", stage)
    (assets / "deployment.json").write_text(
        json.dumps(
            {
                "auth_url": auth_url,
                "api_url": api_url,
                "download_mirrors": _published_mirrors(download_mirrors),
                "minimum_pack_generations": floors,
                "send_client_reports": send_client_reports,
                "pumpkin_preview_port": pumpkin_preview_port,
                "include_pumpkin": include_pumpkin,
                "include_horizon": include_horizon,
                "horizon_preview": horizon_preview,
            }
        ),
        encoding="utf-8",
    )
    (stage / "launcher/version.py").write_text(
        f"VERSION = {version!r}\n", encoding="utf-8"
    )
    (stage / "profiles").mkdir()
    shutil.copyfile(
        PROJECT_ROOT / "profiles/servers.toml", stage / "profiles/servers.toml"
    )
    entrypoint = stage / "start_launcher.py"
    entrypoint.write_text(
        "from launcher.__main__ import main\nraise SystemExit(main())\n",
        encoding="utf-8",
    )
    output = output.resolve()
    bundle = output / "OmkalityCraft"
    macos = sys.platform == "darwin"
    dist = stage / "dist" if macos else output
    if any((output / name).exists() for name in ("OmkalityCraft", MACOS_APP)):
        raise ValueError("Use a fresh build output folder")
    environment = {**os.environ, "PYTHONNOUSERSITE": "1"}
    for name in ["PYTHONHOME", "PYTHONPATH"]:
        environment.pop(name, None)
    if sys.platform == "win32":
        windows = Path(os.environ["SYSTEMROOT"])
        # Do not collect unrelated ICU/Qt DLLs from tools installed on the builder's PATH.
        environment["PATH"] = os.pathsep.join(
            map(
                str,
                [
                    Path(sys.executable).parent,
                    Path(sys.base_prefix),
                    Path(sys.base_prefix) / "DLLs",
                    windows / "System32",
                    windows,
                ],
            )
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            # The macOS one-file app needs no ZIP symlinks, including on 0.3.5 upgrades.
            "--onefile" if macos else "--onedir",
            *([] if macos else ["--contents-directory", runtime_directory(version)]),
            "--windowed",
            *(
                ["--version-file", str(_windows_version_file(stage, version))]
                if sys.platform == "win32"
                else []
            ),
            "--name",
            "OmkalityCraft",
            *(["--icon", str(icon)] if sys.platform in {"win32", "darwin"} else []),
            *(
                [
                    "--osx-bundle-identifier",
                    "io.github.omkality.omkalitycraft",
                    "--runtime-tmpdir",
                    "userdata/tmp",
                ]
                if macos
                else []
            ),
            "--distpath",
            str(dist),
            "--workpath",
            str(stage / "work"),
            "--specpath",
            str(stage),
            "--paths",
            str(stage),
            "--add-data",
            f"{assets}:launcher/assets",
            "--add-data",
            f"{stage / 'profiles'}:profiles",
            str(entrypoint),
        ],
        cwd=stage,
        env=environment,
        check=True,
    )
    platform = current_platform()
    if macos:
        _stage_macos_app(dist, bundle, platform, version)
    if not (bundle / bundle_entrypoint(platform)).is_file():
        raise ValueError("Built launcher entrypoint is missing")
    entries = analysis_entries(stage / "work/OmkalityCraft/Analysis-00.toc")
    prepare_notices(
        bundle, entries, embedded_fonts=assets / "fonts", launcher_version=version
    )
    json_file(
        bundle / "release-info.json",
        {
            "schema": 1,
            "version": version,
            "platform": platform,
            "python": "3.14.2",
            "pyinstaller": installed_version("pyinstaller"),
            **({"candidate": candidate} if candidate is not None else {}),
        },
    )
    archive = output / f"OmkalityCraft-{version}-{platform}.zip"
    _write_zip(archive, bundle, macos=macos)
    write_materials(archive, version, platform)
    verify_materials(archive, version, platform, candidate=candidate)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root-metadata", type=Path, required=True)
    parser.add_argument("--auth-url", required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument(
        "--send-client-reports",
        action="store_true",
        help="Send a short crash report to the trusted API after a crash",
    )
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--pumpkin-preview-port", type=int)
    parser.add_argument("--preview-pack-keys", type=Path)
    parser.add_argument("--include-pumpkin", action="store_true")
    parser.add_argument("--include-horizon", action="store_true")
    parser.add_argument("--horizon-preview", action="store_true")
    parser.add_argument("--download-mirror", action="append", default=[])
    parser.add_argument(
        "--minimum-pack-generations",
        type=json.loads,
        default={},
        help='Trusted minimum generations in JSON, for example {"dj2":1}',
    )
    args = parser.parse_args()
    print(
        build(
            args.output,
            args.root_metadata,
            args.auth_url,
            args.api_url,
            args.version,
            minimum_pack_generations=args.minimum_pack_generations,
            send_client_reports=args.send_client_reports,
            pumpkin_preview_port=args.pumpkin_preview_port,
            preview_pack_keys=args.preview_pack_keys,
            include_pumpkin=args.include_pumpkin,
            include_horizon=args.include_horizon,
            horizon_preview=args.horizon_preview,
            download_mirrors=args.download_mirror,
        )
    )


if __name__ == "__main__":
    main()
