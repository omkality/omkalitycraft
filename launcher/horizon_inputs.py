"""Import the pinned original Minecraft inputs from Mojang's public file hosts."""

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit

from launcher.releases import ReleaseError, inside
from omk.accounts.drasl import DraslClient

_BLOCK = 256 * 1024
_ORIGINS = {
    "https://piston-data.mojang.com",
    "https://piston-meta.mojang.com",
    "https://libraries.minecraft.net",
    "https://resources.download.minecraft.net",
}


@dataclass(frozen=True)
class Original:
    """One file from the pinned version document or its verified asset index."""

    path: str
    url: str
    size: int
    sha1: str

    def __post_init__(self):
        url = urlsplit(self.url)
        if (
            f"{url.scheme}://{url.netloc}" not in _ORIGINS
            or url.query
            or url.fragment
            or type(self.size) is not int
            or not 1 <= self.size <= 512 * 1024**2
            or not re.fullmatch(r"[a-f0-9]{40}", self.sha1)
        ):
            raise ValueError("Invalid original Minecraft file")

    @classmethod
    def from_entry(cls, path, entry):
        """Build a bounded payload from a pinned version manifest entry."""
        return cls(path, entry["url"], entry["size"], entry["sha1"])


def _file_valid(path: Path, source: Original) -> bool:
    if not path.is_file() or path.stat().st_size != source.size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha1").hexdigest() == source.sha1


def _download(root: Path, source: Original, cancel: threading.Event) -> int:
    path = inside(root, source.path)
    if _file_valid(path, source):
        return source.size
    path.parent.mkdir(parents=True, exist_ok=True)
    parts = urlsplit(source.url)
    transport = DraslClient(f"{parts.scheme}://{parts.netloc}", timeout=15)
    for attempt in range(3):
        if cancel.is_set():
            raise ReleaseError("Загрузка ресурсов приостановлена.")
        pending = None
        try:
            with (
                transport._opener.open(source.url, timeout=15) as response,
                tempfile.NamedTemporaryFile(
                    dir=path.parent, prefix=".omk-native-", delete=False
                ) as output,
            ):
                pending = Path(output.name)
                total = 0
                digest = hashlib.sha1()
                while data := response.read(_BLOCK):
                    if cancel.is_set():
                        raise ReleaseError("Загрузка ресурсов приостановлена.")
                    total += len(data)
                    if total > source.size:
                        raise ReleaseError(
                            "Размер игровых файлов не совпал с описанием."
                        )
                    digest.update(data)
                    output.write(data)
                if total != source.size or digest.hexdigest() != source.sha1:
                    raise ReleaseError("Игровые файлы не прошли проверку целостности.")
            os.replace(pending, path)
            return total
        except URLError, OSError:
            if attempt == 2:
                raise ReleaseError(
                    "Не удалось скачать ресурсы Minecraft. Повторите загрузку."
                ) from None
            cancel.wait(1 + attempt)
        finally:
            if pending is not None:
                with contextlib.suppress(FileNotFoundError):
                    pending.unlink()
    raise AssertionError("Unreachable download completion")


def originals(
    metadata: Path,
    root: Path,
    minecraft: str,
    cancel: threading.Event,
    progress: Callable[[int, int], None],
) -> Path:
    """Fetch and verify only the inputs named by the signed release's version data."""
    try:
        if metadata.stat().st_size > 256 * 1024:
            raise ValueError
        version = json.loads(metadata.read_bytes())
        if version["id"] != minecraft or version["javaVersion"]["majorVersion"] != 25:
            raise ValueError
        assets = version["assetIndex"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", assets["id"]):
            raise ValueError
        index = Original.from_entry(f"assets/indexes/{assets['id']}.json", assets)
        _download(root, index, cancel)
        objects = json.loads(inside(root, index.path).read_bytes())["objects"]
        if not isinstance(objects, dict) or len(objects) > 25000:
            raise ValueError
        jobs = _jobs(version, objects)
        total = sum(row.size for row in jobs)
        if total > 2 * 1024**3:
            raise ValueError
    except OSError, KeyError, TypeError, ValueError:
        raise ReleaseError(
            "Не удалось проверить описание ресурсов Minecraft."
        ) from None
    progress(0, total)
    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for size in pool.map(
            lambda row: _download(root, row, cancel), jobs, buffersize=8
        ):
            done += size
            progress(done, total)
    return root


def _jobs(version, objects):
    dependencies = [
        Original.from_entry(f"versions/{role}.jar", version["downloads"][role])
        for role in ("client", "server")
    ]
    for library in version["libraries"]:
        if artifact := library.get("downloads", {}).get("artifact"):
            dependencies.append(
                Original.from_entry("libraries/" + artifact["path"], artifact)
            )
    for entry in objects.values():
        digest, size = entry["hash"], entry["size"]
        key = digest[:2] + "/" + digest
        dependencies.append(
            Original(
                "assets/objects/" + key,
                "https://resources.download.minecraft.net/" + key,
                size,
                digest,
            )
        )
    return tuple({row.path: row for row in dependencies}.values())
