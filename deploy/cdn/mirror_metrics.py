"""Write a small rolling host-usage sample for the CDN owner panel."""

import json
import shutil
import time
from pathlib import Path

CONTENT = Path("/srv/omkalitycraft-mirror")
OUTPUT = Path("/run/omkalitycraft-mirror-metrics/owner-metrics.json")


def cpu_counters() -> tuple[int, int]:
    with Path("/proc/stat").open(encoding="ascii") as source:
        values = [int(value) for value in source.readline().split()[1:9]]
    return sum(values), values[3] + values[4]


def memory_used() -> float:
    values = {}
    with Path("/proc/meminfo").open(encoding="ascii") as source:
        for line in source:
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemAvailable"}:
                values[key] = int(value.split()[0])
    return 100 * (1 - values["MemAvailable"] / values["MemTotal"])


def main() -> None:
    temporary = OUTPUT.with_suffix(".tmp")
    total, idle = cpu_counters()
    while True:
        time.sleep(5)
        new_total, new_idle = cpu_counters()
        cpu = 100 * (1 - (new_idle - idle) / max(new_total - total, 1))
        total, idle = new_total, new_idle
        disk = shutil.disk_usage(CONTENT)
        data = {
            "schema": 1,
            "sampled_at": int(time.time()),
            "cpu": round(min(100.0, max(0.0, cpu)), 1),
            "ram": round(memory_used(), 1),
            "disk": round(100 * disk.used / disk.total, 1),
        }
        temporary.write_text(json.dumps(data), encoding="ascii")
        temporary.replace(OUTPUT)


if __name__ == "__main__":
    main()
