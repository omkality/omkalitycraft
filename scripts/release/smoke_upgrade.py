"""Start an older portable launcher, then reopen the updated program by its original path."""

import contextlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from launcher.install import current_platform
from launcher.paths import MACOS_APP, MACOS_RUNTIME, bundle_entrypoint
from launcher.releases import sha256_file
from launcher.updater import LauncherUpdater
from launcher.version import VERSION
from omk.distribution.updates import publish_update
from omk.shared.fs import resolved
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.build_launcher import build
from tests.fixtures.http import serve


def _events(log: Path) -> list:
    events = []
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                events.append(json.loads(line))
    return events


def _stop(root: Path) -> None:
    processes = []
    for proc in psutil.process_iter(["exe"]):
        if proc.info["exe"] and resolved(Path(proc.info["exe"])).is_relative_to(root):
            with contextlib.suppress(psutil.NoSuchProcess):
                proc.terminate()
                processes.append(proc)
    _, pending = psutil.wait_procs(processes, timeout=10)
    if pending:
        raise RuntimeError("Test launcher did not exit")


def _open(root: Path, expected: list[str], digest: str) -> None:
    log = root / "userdata/logs/launcher.jsonl"
    before = len(_events(log))
    entry = root / bundle_entrypoint(current_platform())
    process = None
    if sys.platform == "darwin":
        subprocess.run(
            ["/usr/bin/open", "-ng", root / MACOS_APP], check=True, timeout=15
        )
        entry = entry.with_name(MACOS_RUNTIME)
    else:
        process = subprocess.Popen([entry], cwd=root)
    try:
        for _ in range(300):
            time.sleep(0.25)
            if process is not None:
                process.poll()
            events = _events(log)[before:]
            for row in events:
                if row.get("context") == "launcher_bootstrap_update":
                    raise RuntimeError(
                        f"Promotion failed: {row.get('error_type')} {row.get('errno')} {row.get('frames')}"
                    )
            if not any(
                row["event"] == "launcher_window_painted"
                and row.get("version") == expected[-1]
                for row in events
            ):
                continue
            if list((root / "userdata/updates/downloads").glob("*.zip")):
                continue
            started = [
                row["version"] for row in events if row["event"] == "launcher_started"
            ]
            if started != expected or sha256_file(entry) != digest:
                raise RuntimeError(f"Unexpected portable launcher sequence: {started}")
            if (root / "userdata/control").read_bytes() != b"profile" or (
                root / "instances/cte2/options.txt"
            ).read_bytes() != b"guiScale:4":
                raise RuntimeError("Lost user data")
            print("Verified original path and profile", started, flush=True)
            return
        raise RuntimeError("Timed out waiting for the portable launcher")
    finally:
        _stop(root)


def smoke_upgrade(archive: Path, version: str, fixture: Path) -> None:
    """Check the same path twice with a disposable trust root, never the live channel."""
    platform = current_platform()
    entry = bundle_entrypoint(platform)
    with TemporaryDirectory(dir=PROJECT_ROOT / ".local") as folder:
        work = resolved(Path(folder))
        repository = work / "site/updates"
        shutil.copytree(fixture / "repository", repository)
        publish_update(repository, fixture / "keys", archive, version, entry)
        trust = repository / "metadata/1.root.json"
        with serve(repository.parent) as (origin, requests):
            build(work / "old", trust, origin, origin, "0.0.2")
            root = work / "old/OmkalityCraft"
            (root / "userdata").mkdir()
            (root / "userdata/control").write_bytes(b"profile")
            (root / "instances/cte2").mkdir(parents=True)
            (root / "instances/cte2/options.txt").write_bytes(b"guiScale:4")
            test = LauncherUpdater(root, origin, trust.read_bytes(), "0.0.2")
            # Obtain a reference hash from the ZIP without executing the reference.
            reference = work / "reference"
            test._extract(archive, reference)
            program = reference / entry
            if sys.platform == "darwin":
                program = program.with_name(MACOS_RUNTIME)
            digest = sha256_file(program)
            _open(root, ["0.0.2", version], digest)
            _open(root, [version], digest)
            if sum(name.endswith(".zip") for name, _ in requests) != 1:
                raise RuntimeError("Expected one archive download for two starts")


if __name__ == "__main__":
    local = PROJECT_ROOT / ".local"
    smoke_upgrade(
        local / "portable-ci" / f"OmkalityCraft-{VERSION}-{current_platform()}.zip",
        VERSION,
        local / "packaging-fixture",
    )
