"""Promote a healthy signed launcher's entry point after its predecessor exits."""

import contextlib
import ctypes
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import psutil
from packaging.version import Version
from tuf.api import exceptions
from tuf.ngclient import Updater
from tuf.ngclient.config import UpdaterConfig
from tuf.ngclient.fetcher import FetcherInterface

from launcher.files import atomic_write
from launcher.install import current_platform
from launcher.paths import (
    MACOS_APP,
    MACOS_RUNTIME,
    bundle_entrypoint,
    runtime_directory,
)
from launcher.releases import ReleaseError, sha256_file
from omk.observability.diagnostics import event
from omk.shared.fs import regular, resolved

if TYPE_CHECKING:
    from launcher.updater import LauncherUpdater, PreparedUpdate


def _program(folder: Path, platform: str) -> Path:
    path = folder / bundle_entrypoint(platform)
    return path.with_name(MACOS_RUNTIME) if platform.startswith("macos-") else path


def bootstrap_processes(root: Path) -> tuple[psutil.Process, ...]:
    """Capture the original process before the health acknowledgement lets it exit."""
    if not getattr(sys, "frozen", False):
        return ()
    program = _program(root, current_platform())
    if not regular(program, root):
        return ()
    # The macOS one-file bootloader has an extra parent on both sides.
    found = []
    with contextlib.suppress(psutil.Error, OSError):
        for process in psutil.Process().parents()[:3]:
            if resolved(Path(process.exe())) == program:
                found.append(process)
    return tuple(found)


class _CachedMetadata(FetcherInterface):
    """Replay the bootstrap's local TUF metadata without another network request."""

    def __init__(self, cache: Path) -> None:
        self.cache = cache

    def _fetch(self, url):
        raise exceptions.DownloadError("Only cached metadata is available")

    def download_bytes(self, url: str, max_length: int) -> bytes:
        name = url.rsplit("/", 1)[-1]
        if re.fullmatch(r"[0-9]+\.root\.json", name):
            path = self.cache / "root_history" / name
        elif match := re.fullmatch(
            r"(?:[0-9]+\.)?(timestamp|snapshot|targets)\.json", name
        ):
            path = self.cache / f"{match[1]}.json"
        else:
            raise exceptions.DownloadError("Unexpected metadata")
        if not regular(path, self.cache):
            raise exceptions.DownloadHTTPError("No cached role", 404)
        with path.open("rb") as source:
            data = source.read(max_length + 1)
        if len(data) > max_length:
            raise exceptions.DownloadLengthMismatchError("Oversized metadata")
        return data


def _stage(
    updater: LauncherUpdater, current: PreparedUpdate, work: Path, platform: str
) -> Path:
    metadata = work / "metadata"
    metadata.mkdir()
    client = Updater(
        str(metadata),
        updater.origin + "/updates/metadata/",
        fetcher=_CachedMetadata(updater.cache / "metadata"),
        config=UpdaterConfig(max_root_rotations=32),
        bootstrap=updater.bootstrap,
    )
    client.refresh()
    target = client.get_targetinfo(f"{platform}/launcher.zip")
    entry = bundle_entrypoint(platform)
    archive = updater.cache / "downloads" / f"{current.digest}.zip"
    if (
        target is None
        or target.hashes.get("sha256") != current.digest
        or target.custom.get("version") != current.version
        or target.custom.get("entrypoint") != entry
        or current.entrypoint != current.folder / entry
        or not regular(archive, updater.root)
    ):
        raise ReleaseError("Unverified launcher promotion")
    # Never promote files out of the mutable, already extracted application.
    ready = work / "ready"
    with archive.open("rb") as source:
        target.verify_length_and_hashes(source)
        updater._extract(source, ready)
    identity = json.loads((ready / "release-info.json").read_bytes())
    if (
        identity["version"] != current.version
        or identity["platform"] != platform
        or not (ready / entry).is_file()
        or not os.access(ready / entry, os.X_OK)
        or not os.access(_program(ready, platform), os.X_OK)
    ):
        raise ReleaseError("Unexpected portable bundle")
    return ready


def _swap_app(source: Path, target: Path) -> None:
    # Darwin RENAME_SWAP exchanges complete non-empty bundles in one operation.
    swap = ctypes.CDLL(None, use_errno=True).renamex_np
    swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    swap.restype = ctypes.c_int
    if swap(os.fsencode(source), os.fsencode(target), 0x00000002):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _same_runtime(staged: Path, installed: Path) -> bool:
    """A previous interrupted attempt may have already moved the whole runtime."""
    if not installed.is_dir() or installed.is_symlink() or installed.is_junction():
        return False
    expected = {p.relative_to(staged) for p in staged.rglob("*")}
    if {p.relative_to(installed) for p in installed.rglob("*")} != expected:
        return False
    for name in expected:
        dest, src = installed / name, staged / name
        if dest.is_symlink() or dest.is_junction() or dest.is_dir() != src.is_dir():
            return False
        if src.is_file() and (
            not dest.is_file() or sha256_file(dest) != sha256_file(src)
        ):
            return False
    return True


def _install_program(ready: Path, root: Path, platform: str, version: str) -> None:
    if platform.startswith("macos-"):
        _swap_app(ready / MACOS_APP, root / MACOS_APP)
        return
    runtime = runtime_directory(version)
    source, dest = ready / runtime, root / runtime
    if not (source / "launcher/assets/deployment.json").is_file():
        raise ReleaseError("Missing versioned runtime")
    if os.path.lexists(dest):
        if not _same_runtime(source, dest):
            raise ReleaseError("Unrecognized runtime directory")
    else:
        os.rename(source, dest)
    entry = bundle_entrypoint(platform)
    # The old executable still points at its own libraries until this single commit.
    for attempt in range(12):
        try:
            os.replace(ready / entry, root / entry)
            return
        except PermissionError:
            if attempt == 11:
                raise
            time.sleep(0.25)


def _wait_for_exit(parents: tuple[psutil.Process, ...]) -> None:
    # A Linux desktop shell may not reap an exited child immediately. A zombie
    # keeps its PID, but has already released its code and file mappings.
    waiting = list(parents)
    for _ in range(40):
        _, alive = psutil.wait_procs(waiting, timeout=0.25)
        waiting = []
        for proc in alive:
            with contextlib.suppress(psutil.NoSuchProcess):
                if proc.status() != psutil.STATUS_ZOMBIE:
                    waiting.append(proc)
        if not waiting:
            return
    raise ReleaseError("Original launcher is still running")


def promote(
    updater: LauncherUpdater,
    current: PreparedUpdate,
    parents: tuple[psutil.Process, ...],
) -> None:
    """Commit a verified portable bundle only for the process that passed handoff."""
    root = updater.root
    platform = current_platform()
    running = _program(current.folder, platform)
    if (
        not parents
        or not regular(running, root)
        or running != resolved(Path(sys.executable))
        or not regular(_program(root, platform), root)
        or Version(current.version) != updater.version
        or not updater._ready(current)
        or resolved(updater.cache) != updater.cache
    ):
        raise ReleaseError("Not the active portable launcher")
    info = root / "release-info.json"
    previous = None
    if os.path.lexists(info):
        if not regular(info, root):
            raise ReleaseError("Linked release information")
        old = json.loads(info.read_bytes())
        if old["platform"] != platform or Version(old["version"]) >= updater.version:
            raise ReleaseError("Not an upgrade of this installation")
        previous = runtime_directory(old["version"])
    _wait_for_exit(parents)
    with tempfile.TemporaryDirectory(
        dir=current.folder.parent, prefix=".promote-", ignore_cleanup_errors=True
    ) as scratch:
        ready = _stage(updater, current, Path(scratch), platform)
        state = updater._state()
        if (
            updater._record(state, allow_current=True) != current
            or Version(state["highest_version"]) != updater.version
        ):
            raise ReleaseError("Launcher activation changed")
        if not regular(_program(root, platform), root) or not regular(
            root / bundle_entrypoint(platform), root
        ):
            raise ReleaseError("Original application changed during handoff")
        _install_program(ready, root, platform, current.version)
        event(root, "launcher_bootstrap_updated", version=current.version)
        atomic_write(info, (ready / "release-info.json").read_bytes())
    if previous and not platform.startswith("macos-"):
        # Never recursively remove a legacy, shared _internal or an arbitrary path.
        stale = root / previous
        if regular(stale / "launcher/assets/deployment.json", root):
            with contextlib.suppress(OSError):
                shutil.rmtree(stale)
