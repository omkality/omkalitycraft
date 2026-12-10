"""Copy a verified pack inventory into immutable HTTPS mirror objects."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

MAX_OBJECTS = 100_000
BLOCK_BYTES = 256 * 1024
GIB = 1024**3


def _inventory(path: Path):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("Catalog is too large")
    plan = json.loads(path.read_bytes())
    origin = urlsplit(plan["origin"])
    if (
        plan["schema"] != 1
        or origin.scheme != "https"
        or not origin.hostname
        or origin.username is not None
        or origin.path
        or origin.query
        or origin.fragment
    ):
        raise ValueError("Invalid catalog origin")
    rows = plan["objects"]
    if not isinstance(rows, dict) or not 1 <= len(rows) <= MAX_OBJECTS:
        raise ValueError("Invalid catalog size")
    for digest, (size, url) in rows.items():
        if (
            not re.fullmatch(r"[a-f0-9]{64}", digest)
            or type(size) is not int
            or not 0 <= size <= 2 * GIB
            or not re.fullmatch(
                r"/releases/[a-z0-9_-]+/[a-z0-9_-]+/files/[A-Za-z0-9/%._~-]+", url
            )
        ):
            raise ValueError("Invalid catalog object")
    return origin, int(plan["releases"]), rows


def _read(connection, target: Path, size: int, url: str, digest: str):
    temporary = target.with_suffix(".part")
    try:
        connection.request("GET", url)
        with connection.getresponse() as response, temporary.open("wb") as file:
            if response.status != 200 or response.getheader("Content-Length") != str(
                size
            ):
                raise ValueError("Origin returned a different object length")
            check = hashlib.sha256()
            remaining = size
            while remaining:
                data = response.read(min(remaining, BLOCK_BYTES))
                if not data:
                    raise OSError("Origin response ended early")
                check.update(data)
                file.write(data)
                remaining -= len(data)
            if check.hexdigest() != digest:
                raise ValueError("Origin returned different bytes")
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def sync(catalog: Path, root: Path, reserve: int, workers: int = 4) -> None:
    """Fill the mirror from a publisher-verified catalog and report readiness."""
    origin, releases, rows = _inventory(catalog)
    objects = root / "objects"
    objects.mkdir(parents=True, exist_ok=True)
    missing = [
        (digest, size, url)
        for digest, (size, url) in rows.items()
        if not (objects / digest).is_file() or (objects / digest).stat().st_size != size
    ]
    if shutil.disk_usage(objects).free < reserve + sum(size for _, size, _ in missing):
        raise ValueError("The catalog cannot be copied while preserving disk reserve")

    def fetch_group(group):
        connection = http.client.HTTPSConnection(
            origin.hostname, origin.port, timeout=20
        )
        try:
            for digest, size, url in group:
                for attempt in range(3):
                    try:
                        if shutil.disk_usage(objects).free < reserve + size:
                            raise ValueError("Mirror disk reserve reached")
                        _read(connection, objects / digest, size, url, digest)
                        break
                    except (OSError, http.client.HTTPException) as error:
                        if attempt == 2:
                            raise OSError("Could not read the origin object") from error
                        connection.close()
                        time.sleep(attempt + 1)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for _ in pool.map(
            fetch_group, (missing[index::workers] for index in range(workers))
        ):
            pass
    with tempfile.NamedTemporaryFile(
        mode="w", dir=root, delete=False, encoding="utf-8"
    ) as file:
        json.dump(
            {
                "schema": 1,
                "releases": releases,
                "objects": len(rows),
                "updated_at": int(time.time()),
            },
            file,
        )
        name = file.name
    os.chmod(name, 0o644)
    os.replace(name, root / "health.json")
    print(f"{len(missing)} files copied, {len(rows)} ready")


def main():
    """Run one sync with a fixed storage reserve."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--root", type=Path, default=Path("/srv/omkalitycraft-mirror"))
    parser.add_argument("--reserve-gib", type=int, default=5, choices=range(3, 33))
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    with (args.root / ".sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, "A mirror sync is already running.\n")
        sync(args.catalog, args.root, args.reserve_gib * GIB)


if __name__ == "__main__":
    main()
