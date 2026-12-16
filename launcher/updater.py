"""TUF-verified updates, isolated version folders and a health-checked handoff."""

import contextlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from typing import BinaryIO
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request

import psutil
from packaging.version import InvalidVersion, Version
from tuf.api import exceptions
from tuf.api.metadata import TargetFile
from tuf.ngclient import Updater
from tuf.ngclient.config import UpdaterConfig
from tuf.ngclient.fetcher import FetcherInterface

from launcher.download_progress import DownloadRate
from launcher.files import atomic_write
from launcher.install import Progress, current_platform
from launcher.paths import bundle_entrypoint
from launcher.releases import ReleaseError, inside, safe_path, sha256_file
from launcher.update.portable import promote
from launcher.update.update_sources import github_asset_redirect, github_asset_url
from omk.accounts.drasl import DraslClient
from omk.observability.diagnostics import failure
from omk.shared.fs import resolved

PARALLEL_MINIMUM = 8 * 1024**2
MAX_ARCHIVE = 512 * 1024**2
MAX_EXPANDED = 2 * 1024**3
INSTALL_INDEX = ".omk-update-files.json"
VERSION_DIR = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}-[a-f0-9]{12}(?:\.staging)?")


class UpdateError(ReleaseError):
    """Report a launcher update that cannot be prepared or activated safely."""

    pass


class GitHubAssetUnavailable(exceptions.DownloadError):
    """Availability failure; retry the same signed target from the original CDN."""


class PortableFetcher(FetcherInterface):
    """Use the launcher's transport and its own temporary folder, including TUF."""

    def __init__(
        self, origin: str, temporary: Path, progress: Callable[[Progress], None]
    ) -> None:
        self.transport = DraslClient(origin, timeout=15)
        self.github = DraslClient("https://github.com", timeout=15)
        self.github_asset: tuple[str, int] | None = None
        self.github_target_urls: set[str] = set()
        self.temporary, self.progress = temporary, progress
        temporary.mkdir(parents=True, exist_ok=True)

    def _fetch(self, url: str) -> Iterator[bytes]:
        if not url.startswith(self.transport.base_url + "/"):
            raise UpdateError("Обновление запросило другой сервер.")
        if self.github_asset is not None and url in self.github_target_urls:
            yield from self._github_asset(*self.github_asset)
            return
        try:
            with self.transport._opener.open(url, timeout=15) as response:
                while chunk := response.read(256 * 1024):
                    yield chunk
        except HTTPError as error:
            status = error.code
            error.close()
            raise exceptions.DownloadHTTPError(
                "Update download failed", status
            ) from None

    def use_github_asset(self, target: TargetFile, url: str) -> None:
        """Called only for the target returned by the verified TUF metadata chain."""
        base = self.transport.base_url + "/updates/targets/"
        dirname, _, filename = target.path.rpartition("/")
        self.github_target_urls = {base + target.path} | {
            f"{base}{dirname}/{digest}.{filename}" for digest in target.hashes.values()
        }
        self.github_asset = (url, target.length)

    def _open_github(self, url: str, interval: tuple[int, int] | None = None):
        headers = {
            "Accept": "application/octet-stream",
            "User-Agent": "OmkalityCraft-Updater",
        }
        if interval is not None:
            headers["Range"] = f"bytes={interval[0]}-{interval[1]}"
        visited = set()
        for _ in range(4):
            if url in visited:
                raise UpdateError("Зацикленное перенаправление обновления.")
            visited.add(url)
            try:
                return self.github._opener.open(
                    Request(url, headers=headers), timeout=15
                ), url
            except HTTPError as error:
                status, location = error.code, error.headers.get("Location")
                error.close()
                if status not in {301, 302, 303, 307, 308} or not location:
                    raise GitHubAssetUnavailable("GitHub asset unavailable") from None
                try:
                    if any(ord(char) <= 32 or char == "\\" for char in location):
                        raise ValueError("Invalid redirect characters")
                    url = github_asset_redirect(urljoin(url, location))
                except ValueError:
                    raise UpdateError(
                        "Недопустимое перенаправление обновления."
                    ) from None
        raise UpdateError("Слишком много перенаправлений обновления.")

    def _github_asset(self, url: str, expected_length: int) -> Iterator[bytes]:
        try:
            response, _ = self._open_github(url)
            with response:
                if response.status != 200:
                    raise GitHubAssetUnavailable("GitHub asset unavailable")
                count = 0
                while chunk := response.read(256 * 1024):
                    count += len(chunk)
                    yield chunk
                if count < expected_length:
                    raise GitHubAssetUnavailable("GitHub asset interrupted")
        except OSError, http.client.HTTPException:
            raise GitHubAssetUnavailable("GitHub asset unavailable") from None

    @staticmethod
    def _range_blocks(
        response: http.client.HTTPResponse,
        interval: tuple[int, int],
        length: int,
        stopped: threading.Event,
    ) -> Iterator[tuple[int, bytes]]:
        start, end = interval
        if (
            response.status != 206
            or response.headers.get("Content-Range") != f"bytes {start}-{end}/{length}"
        ):
            raise UpdateError("Сервер вернул неверный диапазон обновления.")
        offset = start
        while not stopped.is_set():
            block = response.read(min(256 * 1024, end - offset + 2))
            if not block:
                if offset != end + 1:
                    raise GitHubAssetUnavailable("GitHub asset interrupted")
                return
            if offset + len(block) > end + 1:
                raise exceptions.DownloadLengthMismatchError("Oversized update range")
            yield offset, block
            offset += len(block)

    def _download_ranges(
        self, url: str, length: int, output: BinaryIO, record: Callable[[int], None]
    ) -> None:
        """Write disjoint segments to one private file for TUF to verify as a whole."""
        lock = threading.Lock()
        stopped = threading.Event()
        width = (length + 3) // 4
        intervals = [
            (start, min(start + width, length) - 1) for start in range(0, length, width)
        ]

        def copy(response, interval: tuple[int, int]) -> None:
            for offset, block in self._range_blocks(
                response, interval, length, stopped
            ):
                with lock:
                    output.seek(offset)
                    output.write(block)
                    record(len(block))

        def remaining(interval: tuple[int, int]) -> None:
            response, _ = self._open_github(resolved_url, interval)
            with response:
                copy(response, interval)

        try:
            # Resolve the approved redirect once. A server ignoring Range already
            # returned the full stream, so do not open three more connections.
            first, resolved_url = self._open_github(url, intervals[0])
            with first:
                if first.status == 200:
                    while block := first.read(256 * 1024):
                        if output.tell() + len(block) > length:
                            raise exceptions.DownloadLengthMismatchError(
                                "Oversized update"
                            )
                        output.write(block)
                        record(len(block))
                    if output.tell() < length:
                        raise GitHubAssetUnavailable("GitHub asset interrupted")
                    return
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(copy, first, intervals[0])]
                    futures.extend(
                        pool.submit(remaining, interval) for interval in intervals[1:]
                    )
                    try:
                        for future in as_completed(futures):
                            future.result()
                    finally:
                        stopped.set()
        except OSError, http.client.HTTPException:
            raise GitHubAssetUnavailable("GitHub asset unavailable") from None

    @contextlib.contextmanager
    def download_file(self, url: str, max_length: int) -> Generator[BinaryIO]:
        """Yield a seekable temporary download after enforcing the signed length limit."""
        # TUF supplies the signed target length here. Metadata requests only
        # have a size limit. Each retry starts its own counter, including on CDN.
        archive = url.startswith(self.transport.base_url + "/updates/targets/")
        received = 0
        rate = DownloadRate()
        next_report = 0.0

        def record(size: int) -> None:
            nonlocal received, next_report
            received += size
            rate.record(size)
            now = time.monotonic()
            if now >= next_report or received == max_length:
                self.progress(
                    Progress(
                        "Обновляем лаунчер",
                        received,
                        max_length,
                        bytes_per_second=rate.sample(),
                    )
                )
                next_report = now + 0.1

        with tempfile.TemporaryFile(dir=self.temporary) as output:
            if archive:
                record(0)
            if (
                self.github_asset is not None
                and url in self.github_target_urls
                and max_length == self.github_asset[1]
                and max_length >= PARALLEL_MINIMUM
            ):
                self._download_ranges(self.github_asset[0], max_length, output, record)
            else:
                for chunk in self.fetch(url):
                    if output.tell() + len(chunk) > max_length:
                        raise exceptions.DownloadLengthMismatchError(
                            "Update exceeds its declared size"
                        )
                    output.write(chunk)
                    if archive:
                        record(len(chunk))
            output.seek(0)
            yield output


@dataclass(frozen=True)
class PreparedUpdate:
    """Identify the verified launcher version and executable ready for handoff."""

    version: str
    folder: Path
    entrypoint: Path
    digest: str


def atomic_json(path: Path, document: dict) -> None:
    atomic_write(path, json.dumps(document).encode())


class LauncherUpdater:
    """Verify, extract and activate TUF updates within the portable root."""

    def __init__(self, root: Path, origin: str, bootstrap: bytes, version: str) -> None:
        self.root, self.origin, self.bootstrap = (
            resolved(root),
            origin.rstrip("/"),
            bootstrap,
        )
        self.version = Version(version)
        self.cache = self.root / "userdata" / "updates"
        self.state_file = self.cache / "state.json"

    def _state(self) -> dict:
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except OSError, ValueError:
            return {}

    def _record(
        self, state: dict, *, allow_current: bool = False
    ) -> PreparedUpdate | None:
        try:
            record = state["active"]
            folder = inside(self.root, record["folder"])
            digest = record["digest"]
            version = record["version"]
            parsed_version = Version(version)
            if (
                folder.parent != self.root / "app_versions"
                or resolved(folder) != folder
                or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or folder.name != f"{version}-{digest[:12]}"
                or not VERSION_DIR.fullmatch(folder.name)
                or digest in state.get("failed", [])
                or parsed_version < self.version
                or (parsed_version == self.version and not allow_current)
            ):
                return None
            return PreparedUpdate(
                version, folder, inside(folder, record["entrypoint"]), digest
            )
        except OSError, ValueError, KeyError, TypeError, ReleaseError:
            return None

    @staticmethod
    def _ready(update: PreparedUpdate) -> bool:
        try:
            with (update.folder / INSTALL_INDEX).open("rb") as source:
                layout = json.loads(source.read(8 * 1024**2 + 1))
            names = layout["files"]
            entrypoint = update.entrypoint.relative_to(update.folder).as_posix()
            return (
                layout["sha256"] == update.digest
                and isinstance(names, dict)
                and 0 < len(names) <= 20000
                and entrypoint in names
                and all(
                    (path := inside(update.folder, name)).is_file()
                    and path.stat().st_size == size
                    for name, size in names.items()
                )
                and (os.name == "nt" or os.access(update.entrypoint, os.X_OK))
            )
        except OSError, ValueError, KeyError, TypeError, ReleaseError:
            return False

    def active(self) -> PreparedUpdate | None:
        """Return the complete, health-checked installation."""
        update = self._record(self._state())
        return update if update is not None and self._ready(update) else None

    def recover(self, progress: Callable[[Progress], None]) -> PreparedUpdate | None:
        """Use the accepted version or finish a repair from an interrupted download."""
        update = self._record(self._state())
        if update is None or self._ready(update):
            return update
        try:
            archive = inside(self.cache, f"downloads/{update.digest}.zip")
            if (
                archive.stat().st_size > MAX_ARCHIVE
                or sha256_file(archive) != update.digest
            ):
                return None
            progress(Progress("Восстанавливаем файлы лаунчера…", 0, 0))
            self._extract(
                archive,
                update.folder,
                entrypoint=update.entrypoint.relative_to(update.folder).as_posix(),
            )
            if self._ready(update):
                return update
        except OSError, ValueError, RuntimeError, zipfile.BadZipFile, ReleaseError:
            pass
        return None

    def prepare(self, progress: Callable[[Progress], None]) -> PreparedUpdate | None:
        """Prepare the verified target in a separate version directory."""
        progress(Progress("Проверяем обновления лаунчера…", 0, 0))
        metadata = self.cache / "metadata"
        targets = self.cache / "downloads"
        for folder in [metadata, targets]:
            folder.mkdir(parents=True, exist_ok=True)
        fetcher = PortableFetcher(self.origin, self.cache / "tmp", progress)
        updater = Updater(
            str(metadata),
            f"{self.origin}/updates/metadata/",
            str(targets),
            f"{self.origin}/updates/targets/",
            fetcher,
            UpdaterConfig(max_root_rotations=32),
            bootstrap=self.bootstrap,
        )
        updater.refresh()
        target = updater.get_targetinfo(f"{current_platform()}/launcher.zip")
        if target is None:
            return None
        try:
            version = target.custom["version"]
            entrypoint = target.custom["entrypoint"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}", version):
                raise ValueError
            safe_path(entrypoint)
            state = self._state()
            if Version(version) <= self.version:
                return None
            if Version(version) < Version(
                state.get("highest_version", str(self.version))
            ):
                raise UpdateError("Сервер предложил прежнюю версию лаунчера.")
            digest = target.hashes["sha256"]
            if digest in state.get("failed", []):
                raise UpdateError(
                    "Эта версия ранее не запустилась. Ожидаем исправление."
                )
            if target.length > MAX_ARCHIVE:
                raise ValueError
            asset = target.custom.get("github_asset_url")
            if asset is not None:
                github_asset_url(asset, version, current_platform())
        except KeyError, TypeError, ValueError, InvalidVersion:
            raise UpdateError("Описание обновления повреждено.") from None
        active = self.active()
        if (
            active is not None
            and active.digest == digest
            and active.version == version
            and active.entrypoint.relative_to(active.folder).as_posix() == entrypoint
        ):
            return active
        archive = self._download_archive(updater, fetcher, target, asset)
        progress(Progress("Распаковываем обновление лаунчера…", 0, 0))
        folder = inside(self.root, f"app_versions/{version}-{digest[:12]}")
        # Never trust a leftover extracted directory: recreate from the verified archive.
        self._extract(archive, folder, entrypoint=entrypoint)
        executable = inside(folder, entrypoint)
        return PreparedUpdate(version, folder, executable, digest)

    def _download_archive(
        self,
        updater: Updater,
        fetcher: PortableFetcher,
        target: TargetFile,
        asset: str | None,
    ) -> Path:
        archive = self.cache / "downloads" / f"{target.hashes['sha256']}.zip"
        if updater.find_cached_target(target, str(archive)) is not None:
            return archive
        if asset is None:
            updater.download_target(target, str(archive))
            return archive
        fetcher.use_github_asset(target, asset)
        try:
            updater.download_target(target, str(archive))
        except GitHubAssetUnavailable:
            # A new TUF temporary file restarts from byte zero. Never append
            # mirror bytes to an interrupted primary-source stream.
            fetcher.github_asset = None
            updater.download_target(target, str(archive))
        return archive

    def _extract(
        self,
        archive: Path | BinaryIO,
        destination: Path,
        *,
        entrypoint: str | None = None,
    ) -> None:
        stage = destination.with_name(destination.name + ".staging")
        if stage.exists():
            self._remove_version(stage)
        stage.mkdir(parents=True)
        try:
            with zipfile.ZipFile(archive) as bundle:
                files = bundle.infolist()
                self._validate_zip(files)
                layout = {}
                for member in files:
                    path = inside(stage, member.filename.rstrip("/"))
                    if member.is_dir():
                        path.mkdir(parents=True, exist_ok=True)
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(member) as source, path.open("xb") as target:
                        shutil.copyfileobj(source, target, 256 * 1024)
                    mode = member.external_attr >> 16
                    if os.name != "nt" and mode & stat.S_IXUSR:
                        path.chmod(path.stat().st_mode | stat.S_IXUSR)
                    layout[member.filename] = member.file_size
                if entrypoint is not None:
                    if entrypoint not in layout:
                        raise UpdateError("В обновлении отсутствует программа запуска.")
                    executable = inside(stage, entrypoint)
                    if os.name != "nt":
                        executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
                    atomic_json(
                        stage / INSTALL_INDEX,
                        {"sha256": Path(archive.name).stem, "files": layout},
                    )
            if destination.exists():
                self._remove_version(destination)
            os.replace(stage, destination)
        except Exception:
            self._remove_version(stage)
            raise

    @staticmethod
    def _validate_zip(files: list[zipfile.ZipInfo]) -> None:
        if (
            not files
            or len(files) > 20000
            or sum(f.file_size for f in files) > MAX_EXPANDED
        ):
            raise UpdateError("Недопустимый размер обновления.")
        names: set[str] = set()
        for member in files:
            name = member.filename.rstrip("/")
            safe_path(name)
            if (
                name.casefold() in names
                or name.split("/", 1)[0].casefold() == INSTALL_INDEX
                or stat.S_IFMT(member.external_attr >> 16) == stat.S_IFLNK
            ):
                raise UpdateError("Обновление содержит небезопасные пути.")
            if member.file_size > 512 * 1024**2 or member.flag_bits & 1:
                raise UpdateError("Обновление содержит неподдерживаемый файл.")
            names.add(name.casefold())

    def _remove_version(self, path: Path) -> None:
        versions = resolved(self.root / "app_versions")
        target = resolved(path)
        if (
            not target.is_relative_to(versions)
            or target == versions
            or path.is_symlink()
            or path.is_junction()
        ):
            raise UpdateError("Недопустимая папка обновления.")
        if path.exists():
            shutil.rmtree(path)

    def cleanup_after_start(self, parents: tuple[psutil.Process, ...] = ()) -> None:
        """Promote and prune only after the old application commits the handoff."""
        running = resolved(Path(sys.executable))
        if not running.is_relative_to(self.root / "app_versions"):
            return
        pending = bool(parents) or (
            getattr(sys, "frozen", False)
            and (self.root / bundle_entrypoint(current_platform())).is_file()
        )
        keep_archive = None
        for _ in range(32):
            state = self._state()
            current = self._record(state, allow_current=True)
            if current is not None and running.is_relative_to(current.folder):
                if pending:
                    pending = False
                    try:
                        promote(self, current, parents)
                    except Exception as error:
                        # Leave this verified ZIP available for a retry on the next handoff.
                        failure(self.root, "launcher_bootstrap_update", error)
                        keep_archive = current.digest
                try:
                    if "fallback" in state:
                        del state["fallback"]
                        atomic_json(self.state_file, state)
                    if self._prune(current.folder, keep_archive):
                        return
                except OSError:
                    pass
            time.sleep(0.25)

    def _prune(self, current: Path, keep_archive: str | None = None) -> bool:
        versions, downloads = self.root / "app_versions", self.cache / "downloads"
        complete = True
        if resolved(versions) == versions:
            for path in versions.iterdir():
                if path == current or not VERSION_DIR.fullmatch(path.name):
                    continue
                try:
                    self._remove_version(path)
                except OSError, UpdateError:
                    # Windows may still have the old executable open during handoff.
                    complete = False
        if resolved(downloads) == downloads and downloads.is_dir():
            for path in downloads.iterdir():
                if path.stem == keep_archive or not re.fullmatch(
                    r"[a-f0-9]{64}\.zip", path.name
                ):
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    complete = False
        return complete

    def handoff(self, update: PreparedUpdate, *, timeout: float = 30) -> bool:
        """The caller releases its instance lock before handoff, reacquiring on failure."""
        nonce = token_hex(24)
        health = self.cache / f"health-{nonce}.json"
        command = [
            str(update.entrypoint),
            "--root",
            str(self.root),
            "--health-file",
            str(health),
            "--health-nonce",
            nonce,
        ]
        try:
            process = subprocess.Popen(command, cwd=self.root, shell=False)
        except OSError:
            state = self._state()
            state["failed"] = [*state.get("failed", [])[-9:], update.digest]
            atomic_json(self.state_file, state)
            return False
        deadline = time.monotonic() + timeout
        healthy = False
        try:
            while time.monotonic() < deadline and process.poll() is None:
                with contextlib.suppress(OSError, ValueError):
                    healthy = (
                        json.loads(health.read_text(encoding="utf-8")).get("nonce")
                        == nonce
                    )
                if healthy:
                    break
                time.sleep(0.05)
            state = self._state()
            if healthy:
                state.pop("fallback", None)
                state.update(
                    active={
                        "folder": str(update.folder.relative_to(self.root)).replace(
                            "\\", "/"
                        ),
                        "version": update.version,
                        "entrypoint": str(
                            update.entrypoint.relative_to(update.folder)
                        ).replace("\\", "/"),
                        "digest": update.digest,
                    },
                    highest_version=str(
                        max(
                            Version(state.get("highest_version", str(self.version))),
                            Version(update.version),
                        )
                    ),
                )
            else:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        with contextlib.suppress(subprocess.TimeoutExpired):
                            process.wait(timeout=2)
                state["failed"] = [*state.get("failed", [])[-9:], update.digest]
            atomic_json(self.state_file, state)
            return healthy
        finally:
            health.unlink(missing_ok=True)


def acknowledge_health(root: Path, path: Path, nonce: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{48}", nonce) or resolved(path).parent != resolved(
        root / "userdata/updates"
    ):
        raise UpdateError("Недопустимый ответ проверки запуска.")
    atomic_json(path, {"nonce": nonce})
