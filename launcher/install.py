"""Bounded, resumable downloads and verified, portable installation state."""

import http.client
import json
import os
import platform
import re
import shutil
import stat
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request

from launcher.download_mirrors import fastest_mirror, mirror_origins, object_url
from launcher.download_progress import DownloadRate
from launcher.files import atomic_write, local_file
from launcher.pack.ae_search import (
    is_search_config,
    matches_template,
    preserve_search_mode,
)
from launcher.pack.mod_policy import clean_extra_mods
from launcher.releases import (
    MAX_MANIFEST_BYTES,
    Artifact,
    Release,
    ReleaseError,
    generation_floors,
    inside,
    read_release,
    sha256_file,
    valid_generation,
)
from omk.accounts.drasl import DraslClient


class InstallCancelled(ReleaseError):
    """Indicate that an installation stopped at a cancellation checkpoint."""

    pass


class _DownloadMismatch(ReleaseError):
    """A signed file is unavailable or changed underneath the manifest."""


def _same_directory_entry(left: Path, right: Path) -> bool:
    """Distinguish an insensitive spelling alias from separate hard/symlinks."""
    if not left.samefile(right) or not left.parent.samefile(right.parent):
        return False
    if left.name == right.name:
        return True
    # samefile alone also accepts two distinct hardlink/symlink entries. Only
    # inspect their immediate parent, preserving the filesystem's exact spelling.
    names = {left.name, right.name}
    with os.scandir(left.parent) as entries:
        for entry in entries:
            names.discard(entry.name)
            if not names:
                return False
    return True


def current_platform() -> str:
    operating_system = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(
        platform.system()
    )
    architecture = {
        "amd64": "x64",
        "x86_64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(platform.machine().lower())
    if operating_system is None or architecture is None:
        raise ReleaseError("Эта платформа пока не поддерживается.")
    return f"{operating_system}-{architecture}"


@dataclass(frozen=True)
class Progress:
    """Describe work completed and remaining for a pack installation stage."""

    stage: str
    done: int
    total: int
    filename: str = ""
    bytes_per_second: float | None = None

    @property
    def percent(self) -> int:
        """Return the display percentage bounded by one hundred."""
        return min(100, int(self.done * 100 / max(1, self.total)))


class ReleaseClient:
    """Read and authenticate signed pack manifests from the configured CDN."""

    def __init__(
        self,
        origin: str,
        trusted_keys: dict[str, str],
        *,
        minimum_generations: dict[str, int] | None = None,
        download_mirrors: tuple[str, ...] | list[str] = (),
    ) -> None:
        self.transport = DraslClient(origin, timeout=20)
        self.trusted_keys = trusted_keys
        self.minimum_generations = generation_floors(minimum_generations or {})
        self.mirrors = tuple(
            DraslClient(url)
            for url in mirror_origins(download_mirrors)
            if url != self.transport.base_url
        )

    def file_url(self, release: Release, file: Artifact) -> str:
        """Address the canonical artifact from the verified manifest."""
        return (
            f"{self.transport.base_url}/releases/{release.pack_id}/{release.platform}"
            f"/files/{quote(file.path, safe='/')}"
        )

    def fetch(self, pack_id: str, target: str | None = None) -> Release:
        """Fetch a manifest and check pack identity, platform and generation."""
        target = target or current_platform()
        request = Request(
            f"{self.transport.base_url}/releases/{quote(pack_id, safe='')}/{target}/manifest"
        )
        try:
            with self.transport._opener.open(request, timeout=20) as response:
                data = response.read(MAX_MANIFEST_BYTES + 1)
        except HTTPError as error:
            status = error.code
            error.close()
            if status == 404:
                raise ReleaseError(
                    "Сборка для вашей платформы ещё готовится."
                ) from None
            raise ReleaseError(
                "Не удалось получить сборку. Попробуйте позже."
            ) from None
        except OSError:
            raise ReleaseError(
                "Не удалось проверить актуальную версию сборки. "
                "Проверьте соединение и повторите."
            ) from None
        release = read_release(data, self.trusted_keys)
        if release.pack_id != pack_id or release.platform != target:
            raise ReleaseError("Сервер вернул описание другой сборки или платформы.")
        release.require_launcher()
        self.check_generation(release)
        return release

    def check_generation(self, release: Release) -> None:
        """Enforce the minimum distributed with the trusted launcher."""
        floor = self.minimum_generations.get(release.pack_id, 0)
        if (release.generation or 0) < floor:
            raise ReleaseError("Сервер вернул устаревшее поколение сборки.")


class Installer:
    """Install and repair the signed files under a portable launcher root."""

    def __init__(self, root: Path, client: ReleaseClient, *, workers: int = 4) -> None:
        self.root = root.resolve()
        self.client = client
        self.workers = max(1, min(4, workers))
        self.cancel = threading.Event()
        self._stop_downloads = threading.Event()
        self._lock = threading.Lock()
        self._install_lock = threading.Lock()
        self._bytes: dict[str, int] = {}
        self._done_bytes = self._total_bytes = 0
        self._hash_locks: dict[str, threading.Lock] = {}
        self._last_progress = 0.0
        self._download_rate: DownloadRate | None = None
        self._mirror: DraslClient | None = None

    def directory(self, pack_id: str) -> Path:
        """Resolve the instance path within the portable installation root."""
        return inside(self.root, f"instances/{pack_id}")

    def local_state(self, pack_id: str) -> dict:
        """Report file readiness and whether the signed installation had completed."""
        try:
            folder = self.directory(pack_id)
            with (folder / ".omk-install.json").open("rb") as state_file:
                record = json.loads(state_file.read(17 * MAX_MANIFEST_BYTES + 65536))
            release = read_release(
                json.dumps(record["release"]).encode(), self.client.trusted_keys
            )
            if release.pack_id != pack_id or release.platform != current_platform():
                return {"state": "missing"}
            history = [
                read_release(json.dumps(value).encode(), self.client.trusted_keys)
                for value in record.get("history", [])
            ]
            if len(history) > 16 or any(
                value.pack_id != pack_id or value.platform != release.platform
                for value in history
            ):
                return {"state": "missing"}
            install_complete = record.get("complete") is True
            files_present = install_complete
            if install_complete:
                for file in release.files:
                    try:
                        path = inside(folder, file.path)
                        info = path.stat()
                    except OSError:
                        files_present = False
                        break
                    if not stat.S_ISREG(info.st_mode) or (
                        info.st_size != file.size
                        and not (
                            is_search_config(pack_id, file)
                            and matches_template(path, file)
                        )
                    ):
                        files_present = False
                        break
            return {
                "state": "installed" if files_present else "incomplete",
                "install_complete": install_complete,
                "version": release.version,
                "release": release,
                "history": history,
            }
        except OSError, ValueError, KeyError, TypeError, ReleaseError:
            return {"state": "missing"}

    def install(
        self,
        release: Release,
        progress: Callable[[Progress], None],
        *,
        clean_mods: bool = False,
    ) -> Path:
        """Verify and install files for this portable instance."""
        # The launcher holds the instance lock for the lifetime of this root.
        with self._install_lock:
            return self._install(release, progress, clean_mods=clean_mods)

    def install_current(
        self,
        release: Release,
        progress: Callable[[Progress], None],
        *,
        clean_mods: bool = False,
    ) -> tuple[Release, Path]:
        """Recover once when the CDN advances to a newer signed generation."""
        with self._install_lock:
            try:
                return release, self._install(release, progress, clean_mods=clean_mods)
            except _DownloadMismatch as original:
                if self.cancel.is_set():
                    raise InstallCancelled("Загрузка приостановлена") from None
                try:
                    replacement = self.client.fetch(release.pack_id, release.platform)
                except ReleaseError:
                    raise original from None
                if (replacement.generation or 0) <= (release.generation or 0):
                    raise
                progress(
                    Progress("Получаем новую версию сборки", 0, replacement.total_size)
                )
                return replacement, self._install(
                    replacement, progress, clean_mods=clean_mods
                )

    def _install(
        self,
        release: Release,
        progress: Callable[[Progress], None],
        *,
        clean_mods: bool,
    ) -> Path:
        self._stop_downloads.clear()
        self._last_progress = 0
        release.require_launcher()
        if release.platform != current_platform():
            raise ReleaseError("Эта сборка подготовлена для другой платформы.")
        folder = self.directory(release.pack_id)
        folder.mkdir(parents=True, exist_ok=True)
        local = self.local_state(release.pack_id)
        floor_path = self._check_local_generation(folder, release, local)
        history = {
            value.digest: value
            for value in [
                *local.get("history", []),
                *([local["release"]] if "release" in local else []),
            ]
            if value.digest != release.digest
        }
        if len(history) > 16:
            raise ReleaseError("Сначала завершите предыдущее обновление сборки.")
        if clean_mods:
            progress(Progress("Готовим папку сборки", 0, 0))
            self._begin_install(folder, release, floor_path, list(history.values()))
            clean_extra_mods(release, folder)
        self._bytes = {}
        self._done_bytes = 0
        self._total_bytes = release.total_size
        self._hash_locks = {file.sha256: threading.Lock() for file in release.files}
        self._download_rate = None
        progress(Progress("Проверяем файлы", 0, self._total_bytes))
        missing: list[Artifact] = []
        for file in release.files:
            self._check_cancel()
            path = inside(folder, file.path)
            valid = (
                path.is_file()
                and path.stat().st_size == file.size
                and sha256_file(path) == file.sha256
            )
            if not valid and is_search_config(release.pack_id, file):
                valid = matches_template(path, file)
            if valid:
                self._restore_executable(path, file)
                self._bytes[file.path] = file.size
                self._done_bytes += file.size
            else:
                missing.append(file)
            self._emit_progress(
                progress,
                "Проверяем файлы",
                file.path,
            )
        if (
            shutil.disk_usage(folder).free
            < sum(file.size for file in missing) + 256 * 1024**2
        ):
            raise ReleaseError("Недостаточно свободного места для сборки.")
        if not clean_mods:
            self._begin_install(folder, release, floor_path, list(history.values()))
        self._download_missing(release, folder, missing, progress)
        self._check_cancel()
        progress(Progress("Завершаем установку", 0, 0))
        self._remove_obsolete(folder, release, history.values())
        self._state(folder, release, complete=True)
        progress(Progress("Готово к игре", self._total_bytes, self._total_bytes))
        return folder

    def _download_missing(
        self,
        release: Release,
        folder: Path,
        missing: list[Artifact],
        progress: Callable[[Progress], None],
    ) -> None:
        if not missing:
            return
        self._mirror = None
        if self.client.mirrors:
            probe = max(missing, key=lambda file: file.size)
            progress(Progress("Выбираем источник скачивания", 0, 0))
            self._mirror = fastest_mirror(
                self.client.transport,
                self.client.file_url(release, probe),
                self.client.mirrors,
                probe.sha256,
                probe.size,
            )
            self._check_cancel()
        self._download_rate = DownloadRate()
        progress(Progress("Скачиваем файлы", self._done_bytes, self._total_bytes))
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [
                pool.submit(self._download, release, file, folder, progress)
                for file in missing
            ]
            try:
                for future in as_completed(futures):
                    future.result()
            except Exception:
                self._stop_downloads.set()
                raise

    @staticmethod
    def _remove_obsolete(
        folder: Path, release: Release, history: Iterable[Release]
    ) -> None:
        retained = {file.path.casefold(): file.path for file in release.files}
        for previous in history:
            for file in previous.files:
                path = inside(folder, file.path)
                target = retained.get(file.path.casefold())
                if target != file.path and path.is_file():
                    if target is not None and _same_directory_entry(
                        path, inside(folder, target)
                    ):
                        continue
                    # Remove only a separate entry owned by a previous signed release.
                    path.unlink()

    def _begin_install(
        self, folder: Path, release: Release, floor_path: Path, history: list[Release]
    ) -> None:
        self._check_cancel()
        if release.generation is not None:
            atomic_write(
                floor_path,
                json.dumps(
                    {"generation": release.generation, "digest": release.digest}
                ).encode(),
            )
        self._state(folder, release, complete=False, history=history)

    def _check_local_generation(
        self, folder: Path, release: Release, local: dict
    ) -> Path:
        self.client.check_generation(release)
        try:
            path = local_file(folder, f".omk-generation-{release.platform}.json")
            try:
                with path.open("rb") as source:
                    data = json.loads(source.read(1025))
                generation = data["generation"]
                digest = data["digest"]
                if not valid_generation(generation) or not re.fullmatch(
                    r"[a-f0-9]{64}", digest
                ):
                    raise ValueError("Invalid stored generation")
            except FileNotFoundError:
                generation, digest = 0, ""
        except OSError, ValueError, TypeError, KeyError:
            raise ReleaseError(
                "Не удалось прочитать принятое поколение сборки."
            ) from None
        for previous in [*local.get("history", []), local.get("release")]:
            if previous is not None and (previous.generation or 0) > generation:
                generation, digest = previous.generation, previous.digest
        if (release.generation or 0) < generation or (
            generation and release.generation == generation and release.digest != digest
        ):
            raise ReleaseError(
                "Сервер вернул устаревшее или конфликтующее поколение сборки."
            )
        return path

    def _state(
        self,
        folder: Path,
        release: Release,
        *,
        complete: bool,
        history: list[Release] | None = None,
    ) -> None:
        atomic_write(
            local_file(folder, ".omk-install.json"),
            json.dumps(
                {
                    "release": release.envelope,
                    "complete": complete,
                    "history": [value.envelope for value in (history or [])],
                }
            ).encode(),
        )

    def _check_cancel(self) -> None:
        if self.cancel.is_set() or self._stop_downloads.is_set():
            raise InstallCancelled("Загрузка приостановлена")

    def _download(
        self,
        release: Release,
        file: Artifact,
        folder: Path,
        progress: Callable[[Progress], None],
    ) -> None:
        with self._hash_locks[file.sha256]:
            self._download_one(release, file, folder, progress)

    def _download_one(
        self,
        release: Release,
        file: Artifact,
        folder: Path,
        progress: Callable[[Progress], None],
    ) -> None:
        temporary = inside(self.root, f"cache/downloads/{file.sha256}.part")
        temporary.parent.mkdir(parents=True, exist_ok=True)
        mirror = self._mirror
        complete = mirror is not None and self._try_mirror(
            release, file, temporary, progress, mirror
        )
        if not complete:
            complete = self._download_from_primary(release, file, temporary, progress)
        if not complete:
            temporary.unlink(missing_ok=True)
            raise _DownloadMismatch(
                "Файл сборки не прошёл проверку. Повторите загрузку."
            )
        destination = inside(folder, file.path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if is_search_config(release.pack_id, file):
            preserve_search_mode(destination, temporary)
        os.replace(temporary, destination)
        self._restore_executable(destination, file)

    @staticmethod
    def _matches(path: Path, file: Artifact) -> bool:
        return path.stat().st_size == file.size and sha256_file(path) == file.sha256

    def _try_mirror(
        self,
        release: Release,
        file: Artifact,
        temporary: Path,
        progress: Callable[[Progress], None],
        mirror: DraslClient,
    ) -> bool:
        try:
            self._stream(release, file, temporary, progress, mirror=mirror)
            if self._matches(temporary, file):
                return True
            temporary.unlink(missing_ok=True)
        except InstallCancelled:
            raise
        except HTTPError as error:
            error.close()
            if error.code == 404:
                # The mirror may be synchronizing the selected generation.
                return False
        except _DownloadMismatch, OSError, http.client.HTTPException:
            pass
        with self._lock:
            self._mirror = None
        return False

    def _download_from_primary(
        self,
        release: Release,
        file: Artifact,
        temporary: Path,
        progress: Callable[[Progress], None],
    ) -> bool:
        resumed = temporary.exists()
        self._read_primary(release, file, temporary, progress)
        if self._matches(temporary, file):
            return True
        if not resumed:
            return False
        # A previous attempt can leave unverified bytes in the resumed file.
        temporary.unlink(missing_ok=True)
        self._read_primary(release, file, temporary, progress)
        return self._matches(temporary, file)

    def _read_primary(
        self,
        release: Release,
        file: Artifact,
        temporary: Path,
        progress: Callable[[Progress], None],
    ) -> None:
        for attempt in range(3):
            self._check_cancel()
            try:
                self._stream(release, file, temporary, progress)
                break
            except HTTPError as error:
                if error.code in {404, 410, 416}:
                    error.close()
                    raise _DownloadMismatch(
                        "Файл сборки изменился или больше недоступен."
                    ) from None
                if error.code not in {429, 502, 503, 504} or attempt == 2:
                    error.close()
                    raise ReleaseError(
                        "Не удалось скачать файл сборки. Попробуйте ещё раз."
                    ) from None
                error.close()
                self.cancel.wait(min(5, 1 + attempt * 2))
            except OSError, http.client.HTTPException:
                if attempt == 2:
                    raise ReleaseError(
                        "Загрузка прервалась. Проверьте соединение и повторите."
                    ) from None
                self.cancel.wait(0.5)

    @staticmethod
    def _restore_executable(path: Path, file: Artifact) -> None:
        if os.name != "nt" and file.executable:
            mode = path.stat().st_mode
            if not mode & 0o100:
                path.chmod(mode | 0o100)

    def _stream(
        self,
        release: Release,
        file: Artifact,
        temporary: Path,
        progress: Callable[[Progress], None],
        *,
        mirror: DraslClient | None = None,
    ) -> None:
        offset = temporary.stat().st_size if temporary.exists() else 0
        if (
            offset == file.size
            and temporary.exists()
            and sha256_file(temporary) == file.sha256
        ):
            self._notify(file.path, file.size, progress)
            return
        if offset >= file.size:
            temporary.unlink(missing_ok=True)
            offset = 0
        transport = mirror or self.client.transport
        url = (
            object_url(mirror, file.sha256)
            if mirror
            else self.client.file_url(release, file)
        )
        request = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
        with transport._opener.open(request, timeout=5 if mirror else 20) as response:
            if response.status == 206:
                if not response.headers.get("Content-Range", "").startswith(
                    f"bytes {offset}-"
                ):
                    raise _DownloadMismatch("Сервер вернул неверный диапазон файла.")
            elif response.status == 200:
                offset = 0
            else:
                raise _DownloadMismatch("Неожиданный ответ при скачивании сборки.")
            self._notify(file.path, offset, progress)
            with temporary.open("ab" if offset else "wb") as output:
                while True:
                    self._check_cancel()
                    data = response.read(min(256 * 1024, file.size - offset + 1))
                    if not data:
                        break
                    offset += len(data)
                    if offset > file.size:
                        raise _DownloadMismatch(
                            "Размер скачиваемого файла превышает заявленный."
                        )
                    output.write(data)
                    self._notify(file.path, offset, progress, received=len(data))
            if offset < file.size:
                raise OSError("Download interrupted before the expected length")

    def _notify(
        self,
        path: str,
        size: int,
        progress: Callable[[Progress], None],
        *,
        received: int = 0,
    ) -> None:
        with self._lock:
            self._done_bytes += size - self._bytes.get(path, 0)
            self._bytes[path] = size
            if self._download_rate is not None:
                self._download_rate.record(received)
            self._emit_progress(progress, "Скачиваем сборку", path)

    def _emit_progress(
        self, callback: Callable[[Progress], None], stage: str, path: str
    ) -> None:
        now = time.monotonic()
        if now - self._last_progress >= 0.05 or self._done_bytes >= self._total_bytes:
            self._last_progress = now
            speed = self._download_rate.sample() if self._download_rate else None
            callback(Progress(stage, self._done_bytes, self._total_bytes, path, speed))
