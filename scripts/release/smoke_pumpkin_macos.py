"""Install the signed macOS Pumpkin candidate and enter a disposable Drasl world."""

import argparse
import json
import os
import re
import socket
import subprocess
import tarfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from launcher.game import GameRunner
from launcher.install import Installer, ReleaseClient, current_platform
from launcher.releases import Release, read_release
from launcher.session import Session
from omk.accounts.drasl import DraslClient
from omk.distribution.publish import build_release, signing_key
from omk.shared.profiles import PROJECT_ROOT
from tests.fixtures.http import serve

_PORT = 26841
_AUTH_PORT = 26842
_AUTH_ORIGIN = f"http://localhost:{_AUTH_PORT}"
_NAME = "PumpkinMacLab"


@contextmanager
def _service(
    argv: list[str], cwd: Path, log: Path, port: int
) -> Generator[subprocess.Popen]:
    with (
        log.open("wb") as stream,
        subprocess.Popen(
            argv,
            cwd=cwd,
            # The join assertion depends on Pumpkin's INFO log, even if a
            # developer or the runner normally suppresses it with RUST_LOG.
            env={**os.environ, "RUST_LOG": "info"},
            stdin=subprocess.PIPE,
            stdout=stream,
            stderr=subprocess.STDOUT,
        ) as process,
    ):
        try:
            for _ in range(160):
                if process.poll() is not None:
                    raise RuntimeError(
                        f"{argv[0]} exited at startup ({process.returncode})"
                    )
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                        break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError(f"Service did not listen on {port}")
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def _identity(drasl_log: Path) -> Session:
    auth = DraslClient(_AUTH_ORIGIN)
    bootstrap = re.search(
        r"invite=([A-Za-z0-9_-]+)", drasl_log.read_text(encoding="utf-8")
    )
    if bootstrap is None:
        raise RuntimeError("The disposable Drasl instance did not create an invitation")
    admin = auth.register("omk_lab_admin", token_urlsafe(24), bootstrap[1])
    invite = auth.request("POST", "/drasl/api/v3/invites", {}, admin["apiToken"])[
        "code"
    ]
    password = token_urlsafe(24)
    auth.register(_NAME, password, invite)
    client = uuid4().hex
    session = auth.authenticate(_NAME, password, client)
    player = session["selectedProfile"]
    return Session(
        _AUTH_ORIGIN,
        _NAME,
        player["id"],
        player["name"],
        session["accessToken"],
        client,
    )


def _pack(archive: Path, stage: Path) -> tuple[Path, dict]:
    source = stage / "source"
    source.mkdir()
    with tarfile.open(archive, "r:gz") as payload:
        payload.extractall(source, filter="data")
    trusted = json.loads(
        (PROJECT_ROOT / "launcher/assets/release-keys.json").read_bytes()
    )
    original = read_release((source / "manifest.json").read_bytes(), trusted)
    if original.pack_id != "pumpkin" or original.platform != current_platform():
        raise ValueError("Expected the signed Pumpkin pack for this machine")
    launch = original.launch
    launch["client_defaults"]["servers"][0]["address"] = f"127.0.0.1:{_PORT}"
    local_keys = stage / "keys.json"
    signed = build_release(
        source / "files",
        pack_id=original.pack_id,
        version=original.version,
        minecraft=original.minecraft,
        platform=original.platform,
        loader="vanilla",
        launch=launch,
        key=signing_key(stage / "lab-key.pem", local_keys),
        minimum_launcher_version=original.minimum_launcher_version,
        generation=1,
    )
    if signed["manifest"]["files"] != original.envelope["manifest"]["files"]:
        raise RuntimeError("The candidate files differ from the signed manifest")
    content = stage / "cdn"
    pack = content / "releases/pumpkin/macos-arm64"
    pack.mkdir(parents=True)
    (source / "files").rename(pack / "files")
    (pack / "manifest.json").write_text(json.dumps(signed), encoding="utf-8")
    return content, json.loads(local_keys.read_bytes())


def _play(archive: Path, pumpkin: Path, drasl: Path, data: Path, stage: Path) -> None:
    content, keys = _pack(archive, stage)
    portable = stage / "portable"
    portable.mkdir()
    with serve(content) as (origin, _):
        client = ReleaseClient(origin, keys)
        installer = Installer(portable, client)
        release = client.fetch("pumpkin")
        folder = installer.install(release, lambda _: None)
    if installer.local_state("pumpkin")["state"] != "installed":
        raise RuntimeError("The signed pack did not finish installing")
    print(
        f"Installed {len(release.files)} signed files in the portable root", flush=True
    )
    subprocess.run(
        [folder / release.launch["java"], "-version"], check=True, timeout=15
    )

    auth_config = (PROJECT_ROOT / "deploy/auth-lab/config.toml").read_text(
        encoding="utf-8"
    )
    config = stage / "drasl.toml"
    config.write_text(
        auth_config.replace("http://127.0.0.1:25586", _AUTH_ORIGIN)
        .replace("0.0.0.0:25585", f"127.0.0.1:{_AUTH_PORT}")
        .replace('Domain = "127.0.0.1"', 'Domain = "localhost"')
        .replace(
            'StateDirectory = "/var/lib/drasl"',
            f'StateDirectory = "{stage / "auth-state"}"',
        )
        .replace(
            'Domain = "localhost"', f'Domain = "localhost"\nDataDirectory = "{data}"'
        ),
        encoding="utf-8",
    )
    server = stage / "server"
    server.mkdir()
    config_body = (PROJECT_ROOT / "deploy/game/pumpkin/preview.toml").read_text(
        encoding="utf-8"
    )
    (server / "pumpkin.toml").write_text(
        config_body.replace("25667", str(_PORT))
        .replace("http://127.0.0.1:25668", _AUTH_ORIGIN)
        .replace("view_distance = 24", "view_distance = 8")
        .replace("simulation_distance = 10", "simulation_distance = 5"),
        encoding="utf-8",
    )
    (folder / "options.txt").write_text(
        "lang:ru_ru\nrenderDistance:6\nsimulationDistance:5\nfullscreen:false\n",
        encoding="utf-8",
    )
    server_log, auth_log = server / "server.log", stage / "drasl.log"
    with (
        _service([str(drasl), "-config", str(config)], stage, auth_log, _AUTH_PORT),
        _service([str(pumpkin)], server, server_log, _PORT),
    ):
        session = _identity(auth_log)
        game = GameRunner(portable).start(release, folder, session, memory_mb=3072)
        try:
            for _ in range(130):
                if game.poll() is not None:
                    raise RuntimeError(f"Minecraft exited ({game.poll()})")
                log = server_log.read_text(encoding="utf-8", errors="replace")
                if re.search(rf"\b{_NAME}\b[^\n]*joined", log, re.IGNORECASE):
                    print(
                        "Mac game joined the isolated Pumpkin world using Drasl",
                        flush=True,
                    )
                    return
                time.sleep(1)
            raise RuntimeError("The Mac game did not join the test world")
        finally:
            if game.process.poll() is None:
                game.process.terminate()
                game.process.wait(timeout=15)
            log = portable / "userdata/logs/pumpkin-game.log"
            if log.is_file():
                safe = log.read_text(encoding="utf-8", errors="replace").replace(
                    session.access_token, "<redacted>"
                )
                print("\n".join(safe.splitlines()[-30:]), flush=True)


def main() -> None:
    """Check first installation, native Java startup and a live loopback login."""
    if current_platform() != "macos-arm64":
        raise RuntimeError("The Pumpkin game check needs an Apple Silicon Mac")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--pumpkin", required=True, type=Path)
    parser.add_argument("--drasl", required=True, type=Path)
    parser.add_argument("--drasl-data", required=True, type=Path)
    parser.add_argument("--launcher-version", required=True)
    args = parser.parse_args()
    check_version = Release.require_launcher

    def require_candidate(release: Release) -> None:
        check_version(release, args.launcher_version)

    with (
        TemporaryDirectory(prefix="omk-pumpkin-macos-") as directory,
        patch.object(Release, "require_launcher", require_candidate),
    ):
        _play(
            args.archive.resolve(),
            args.pumpkin.resolve(),
            args.drasl.resolve(),
            args.drasl_data.resolve(),
            Path(directory),
        )


if __name__ == "__main__":
    main()
