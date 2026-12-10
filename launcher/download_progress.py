"""Transfer rates based on bytes read from the network."""

from collections import deque
from time import monotonic


class DownloadRate:
    """Track recent throughput for one stage, serialized by the caller."""

    def __init__(self) -> None:
        self._received = 0
        self._samples = deque([(monotonic(), 0)])

    def record(self, size: int) -> None:
        """Count newly received network bytes."""
        self._received += size

    def sample(self) -> float | None:
        """Return bytes per second once there is enough data to estimate it."""
        now = monotonic()
        self._samples.append((now, self._received))
        while len(self._samples) > 1 and self._samples[1][0] <= now - 3:
            self._samples.popleft()
        oldest, received = self._samples[0]
        elapsed = now - oldest
        if self._received == 0 or elapsed < 0.25:
            return None
        return (self._received - received) / elapsed


def format_download_speed(speed: float | None) -> str:
    """Format the optional transfer rate using the same units as download sizes."""
    if speed is None:
        return ""
    if speed < 1024**2:
        return f"{speed / 1024:.0f} КБ/с"
    return f"{speed / 1024**2:.1f} МБ/с"
