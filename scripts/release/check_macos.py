"""Build and check one macOS ARM64 launcher on a local Mac."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from launcher.install import current_platform
from launcher.releases import sha256_file
from launcher.version import VERSION
from omk.accounts.drasl import DraslClient
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.build_launcher import build
from scripts.release.release_materials import verify_materials
from scripts.release.smoke_bundle import prepare, smoke_archive, smoke_finder
from scripts.release.smoke_upgrade import smoke_upgrade

CHECKS = ("owner_tui", "unit", "desktop_ui", "qt_gc", "launch_services", "tuf_handoff")


def _revision() -> tuple[str, bool]:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=PROJECT_ROOT, text=True, timeout=30
        ).strip()

    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))


def _native_tests() -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    env.pop("OMK_TEST_QT_GC_STRESS", None)
    for label, args, stress in (
        ("Owner TUI", ["scripts/check_owner_tui.py"], False),
        (
            "Unit",
            ["-m", "pytest", "tests/unit", "-q", "-n", "4", "--dist=loadfile"],
            False,
        ),
        ("Desktop UI", ["-m", "pytest", "tests/ui", "-q", "-n", "0"], False),
        (
            "Qt GC",
            ["-m", "pytest", "--keep-duplicates", *(["tests/ui"] * 3), "-q", "-n", "0"],
            True,
        ),
    ):
        print(f"== {label} ==", flush=True)
        subprocess.run(
            [sys.executable, *args],
            cwd=PROJECT_ROOT,
            check=True,
            env={**env, "OMK_TEST_QT_GC_STRESS": "1"} if stress else env,
            timeout=1200,
        )


def _candidate(
    output: Path,
    temporary: Path,
    *,
    version: str,
    origin: str,
    tuf_root_sha256: str,
    minimum_pack_generations: dict[str, int],
    download_mirrors: list[str],
) -> Path:
    client = DraslClient(origin, timeout=30)
    if not client.base_url.startswith("https://"):
        raise ValueError("Release candidates require an HTTPS origin")
    with client._opener.open(
        client.base_url + "/updates/metadata/1.root.json", timeout=client.timeout
    ) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != tuf_root_sha256:
        raise ValueError("The public TUF root does not match the pinned SHA-256")
    root = temporary / "public-root.json"
    root.write_bytes(data)
    return build(
        output,
        root,
        client.base_url,
        client.base_url,
        version,
        minimum_pack_generations=minimum_pack_generations,
        download_mirrors=download_mirrors,
        include_pumpkin=True,
        include_horizon="horizon" in minimum_pack_generations,
        send_client_reports=True,
    )


def check_macos(output: Path, candidate: dict | None = None) -> Path:
    """Check one fresh build and bind its local verification record to the ZIP and Git revision."""
    if current_platform() != "macos-arm64":
        raise RuntimeError(
            "Run this check on an Apple Silicon Mac with a desktop session"
        )
    revision, dirty = _revision()
    if candidate is not None and dirty:
        raise RuntimeError("A release candidate requires a clean checkout")
    output.mkdir(parents=True, exist_ok=False)
    bundle = output / "bundle"
    _native_tests()
    print("== Portable startup ==", flush=True)
    with TemporaryDirectory(dir=output) as work:
        fixture = Path(work)
        prepare(fixture)
        if candidate is None:
            version = VERSION
            origin = "http://127.0.0.1:9"
            archive = build(
                bundle,
                fixture / "repository/metadata/1.root.json",
                origin,
                origin,
                version,
            )
        else:
            version = candidate["version"]
            archive = _candidate(bundle, fixture, **candidate)
        materials = verify_materials(archive, version, current_platform())
        smoke_finder(archive, version)
        smoke_archive(archive, version=version, fixture=fixture)
        if candidate is None:
            smoke_upgrade(archive, version, fixture)
        if sha256_file(archive) != materials["sha256"]:
            raise RuntimeError("The tested archive changed during verification")
    if _revision() != (revision, dirty):
        raise RuntimeError("The checkout changed during verification")
    report = output / "verification.json"
    report.write_text(
        json.dumps(
            {
                **materials,
                "version": version,
                "platform": current_platform(),
                "commit": revision,
                "dirty": dirty,
                "checked_at": datetime.now(UTC).isoformat(),
                "kind": "candidate" if candidate is not None else "loopback",
                "checks": CHECKS,
                "tuf_root_sha256": candidate["tuf_root_sha256"] if candidate else None,
                "minimum_pack_generations": candidate["minimum_pack_generations"]
                if candidate
                else {},
                "manual_game_checks": "pending",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Проверен архив {archive}\nSHA-256 {materials['sha256']}\nОтчёт {report}")
    if candidate is None:
        print("Локальная сборка для проверки. Публиковать её нельзя.")
    else:
        print(
            "До публикации проверьте установку каждой сборки, вход в игру и обновление с предыдущей версии."
        )
    return report


def main() -> None:
    """Run the checks with a test configuration or an explicit candidate description."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", type=Path, help="Local JSON containing public release settings"
    )
    args = parser.parse_args()
    candidate = None
    if args.candidate is not None:
        candidate = json.loads(args.candidate.read_bytes())
        if not isinstance(candidate, dict) or not candidate.get("version"):
            parser.error("Provide a release configuration with an explicit version")
    check_macos(PROJECT_ROOT / ".local/macos-checks" / uuid4().hex[:12], candidate)


if __name__ == "__main__":
    main()
