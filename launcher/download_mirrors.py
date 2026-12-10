"""Choose an optional content mirror through a bounded transfer probe."""

import http.client
from concurrent.futures import ThreadPoolExecutor, wait
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request

from omk.accounts.drasl import DraslClient

MAX_MIRRORS = 4
_PROBE_BYTES = 256 * 1024
_PROBE_TIMEOUT = 2.0


def mirror_origins(values: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Normalize the bounded origins embedded by the launcher publisher."""
    if (
        not isinstance(values, list | tuple)
        or len(values) > MAX_MIRRORS
        or any(not isinstance(value, str) for value in values)
    ):
        raise ValueError("Invalid download mirror list")
    return tuple(dict.fromkeys(DraslClient(value).base_url for value in values))


def object_url(transport: DraslClient, digest: str) -> str:
    """Address the same immutable bytes across every mirror."""
    return f"{transport.base_url}/objects/{digest}"


def _probe(transport: DraslClient, url: str, length: int) -> float | None:
    request = Request(url, headers={"Range": f"bytes=0-{length - 1}"})
    started = perf_counter()
    try:
        with transport._opener.open(request, timeout=_PROBE_TIMEOUT) as response:
            if (
                response.status not in {200, 206}
                or len(response.read(length)) != length
            ):
                return None
            return length / max(perf_counter() - started, 0.001)
    except HTTPError as error:
        error.close()
    except OSError, http.client.HTTPException:
        pass
    return None


def fastest_mirror(
    primary: DraslClient,
    primary_url: str,
    mirrors: tuple[DraslClient, ...],
    digest: str,
    length: int,
) -> DraslClient | None:
    """Return a mirror only when its verified-length sample beats the primary."""
    if length <= 0 or not mirrors:
        return None
    length = min(length, _PROBE_BYTES)
    pool = ThreadPoolExecutor(max_workers=1 + len(mirrors))
    try:
        origin = pool.submit(_probe, primary, primary_url, length)
        candidates = {
            pool.submit(_probe, mirror, object_url(mirror, digest), length): mirror
            for mirror in mirrors
        }
        completed, _ = wait([origin, *candidates], timeout=_PROBE_TIMEOUT + 0.2)
        best_speed = (origin.result() or 0.0) if origin in completed else 0.0
        selected = None
        for task in completed - {origin}:
            if (speed := task.result()) is not None and speed > best_speed:
                best_speed, selected = speed, candidates[task]
        return selected
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
