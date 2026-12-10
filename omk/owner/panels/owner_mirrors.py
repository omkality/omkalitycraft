"""Read bounded public health checks for the owner's configured CDN mirrors."""

import http.client
import json
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.parse import urlsplit

from launcher.download_mirrors import MAX_MIRRORS
from omk.accounts.drasl import DraslClient
from omk.owner.admin import _private_path, _read_json


def _status(name: str, origin: str) -> str:
    start = time.monotonic()
    transport = DraslClient(origin, timeout=2)
    try:
        with transport._opener.open(
            transport.base_url + "/health.json", timeout=2
        ) as response:
            data = json.loads(response.read(4096))
        if (
            data["schema"] != 1
            or type(data["objects"]) is not int
            or not 1 <= data["objects"] <= 100_000
            or type(data["releases"]) is not int
            or not 1 <= data["releases"] <= 32
            or type(data["updated_at"]) is not int
            or not 0 < data["updated_at"] <= time.time() + 60
        ):
            raise ValueError("Invalid mirror health status")
        updated = datetime.fromtimestamp(data["updated_at"], UTC).strftime(
            "%d.%m %H:%M UTC"
        )
        elapsed = (time.monotonic() - start) * 1000
        return f"{name} · Доступно · {elapsed:.0f} мс\n{data['releases']} пакетов · Копия от {updated}"
    except HTTPError as error:
        status = error.code
        error.close()
        if status == 404:
            return f"{name} · Копия ещё готовится"
    except OSError, http.client.HTTPException, KeyError, ValueError, TypeError:
        pass
    return f"{name} · Недоступно"


def mirror_status(config) -> str:
    """Render the same short health view for the terminal and Telegram."""
    path = _private_path(config.private, "download-mirrors.json")
    if not path.exists():
        return "Зеркала пока не настроены."
    rows = _read_json(path, config.private)["mirrors"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_MIRRORS:
        raise ValueError("Invalid mirror configuration")
    for row in rows:
        if (
            set(row) != {"name", "origin"}
            or not isinstance(row["name"], str)
            or not 1 <= len(row["name"]) <= 48
            or not row["name"].isprintable()
            or urlsplit(row["origin"]).scheme != "https"
        ):
            raise ValueError("Invalid mirror endpoint")
    pool = ThreadPoolExecutor(max_workers=len(rows))
    try:
        tasks = [pool.submit(_status, row["name"], row["origin"]) for row in rows]
        completed, _ = wait(tasks, timeout=2.5)
        return "\n\n".join(
            task.result() if task in completed else f"{row['name']} · Нет ответа"
            for row, task in zip(rows, tasks, strict=True)
        )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
