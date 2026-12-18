"""Build, smoke-test and accept exactly one native launcher archive."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from launcher.install import current_platform
from launcher.paths import bundle_entrypoint
from launcher.releases import sha256_file
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.build_launcher import build
from scripts.release.candidate import MAC, WINDOWS, Candidate, verify_one
from scripts.release.check_macos import _native_tests, _revision
from scripts.release.smoke_bundle import prepare, smoke_archive, smoke_finder
from scripts.release.stage_macos import _new_output


def _check_pe(archive: Path, version: str) -> None:
    with TemporaryDirectory() as work, ZipFile(archive) as source:
        executable = source.extract(bundle_entrypoint(WINDOWS), work)
        env = {**os.environ, "OMK_TEST_EXE": executable, "OMK_TEST_VERSION": version}
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                """
          $ErrorActionPreference = 'Stop'
          $info = (Get-Item -LiteralPath $env:OMK_TEST_EXE).VersionInfo
          if ($info.ProductName -cne 'OmkalityCraft' -or
              $info.ProductVersion -cne $env:OMK_TEST_VERSION -or
              $info.FileVersion -cne $env:OMK_TEST_VERSION -or
              $info.OriginalFilename -cne 'OmkalityCraft.exe') { throw 'Wrong PE version' }
        """,
            ],
            env=env,
            check=True,
            timeout=45,
        )


def check_native(item: Candidate, directory: Path, *, owner: bool = False) -> str:
    """Deliver this exact ZIP via disposable TUF. Only the owner runs the Finder checks."""
    platform = current_platform()
    archive = directory / item.filename(platform)
    digest = verify_one(item, directory, platform)
    if platform == WINDOWS:
        _check_pe(archive, item.version)
    if platform == MAC and owner:
        _native_tests()
        smoke_finder(archive, item.version)
    (PROJECT_ROOT / ".local").mkdir(exist_ok=True)
    with TemporaryDirectory() as work:
        fixture = Path(work)
        prepare(fixture)
        smoke_archive(archive, version=item.version, fixture=fixture)
    if sha256_file(archive) != digest:
        raise ValueError("Archive changed during native checks")
    return digest


def build_native(item: Candidate, root: bytes, output: Path) -> None:
    """Use only the public pinned root, never the loopback packaging fixture."""
    item.policy.check_root(root)
    with _new_output(output) as target, TemporaryDirectory() as work:
        public = Path(work) / "1.root.json"
        public.write_bytes(root)
        deployment = item.policy.deployment(current_platform())
        archive = build(
            Path(work) / "build",
            public,
            version=item.version,
            candidate=item.identity,
            **deployment,
        )
        for file in (
            archive,
            archive.with_suffix(".release.json"),
            archive.with_suffix(".zip.sha256"),
        ):
            shutil.move(file, target / file.name)
        print("Verified native ZIP", check_native(item, target))


def acceptance(item: Candidate, platform: str, digest: str) -> dict:
    """Describe what the owner explicitly confirmed for these exact bytes."""
    return {
        "schema": 1,
        "candidate": item.identity,
        "version": item.version,
        "platform": platform,
        "sha256": digest,
        "checks": [
            "first_launch",
            "pack_install",
            "game",
            "update_handoff",
            "portable_restart",
            *(["native_suite", "launch_services"] if platform == MAC else []),
        ],
    }


def accept(item: Candidate, directory: Path, receipts: Path, confirmed: str) -> None:
    """Record manual acceptance only after the native tests, on the clean reviewed commit."""
    platform = current_platform()
    if (
        _revision() != (item.commit, False)
        or sha256_file(directory / item.filename(platform)) != confirmed
    ):
        raise ValueError(
            "Use the clean candidate checkout and confirm the tested ZIP digest"
        )
    if check_native(item, directory, owner=True) != confirmed or _revision() != (
        item.commit,
        False,
    ):
        raise ValueError("Recheck the tested archive and Git revision")
    receipts.mkdir(parents=True, exist_ok=True)
    with (receipts / f"{platform}.json").open("x", encoding="utf-8") as output:
        json.dump(acceptance(item, platform, confirmed), output, indent=2)
