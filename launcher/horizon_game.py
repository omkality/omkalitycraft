"""Prepare local Minecraft resources and run the verified native Horizon client."""

import contextlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from launcher.files import atomic_write, local_file
from launcher.horizon_inputs import originals
from launcher.horizon_profile import HORIZON_BINARIES
from launcher.install import Progress
from launcher.releases import Release, ReleaseError, inside, sha256_file
from launcher.session import Session
from omk.accounts.drasl import DraslClient


def _binaries(release: Release, folder: Path) -> tuple[Path, Path]:
    path = HORIZON_BINARIES[release.platform]
    return inside(folder, path), inside(
        folder, path.replace("horizon-client", "horizon-prepare")
    )


def _resources(release: Release, folder: Path) -> Path:
    vanilla = local_file(folder, "horizon-resources")
    return local_file(vanilla, release.minecraft)


def environment(base: dict[str, str], session: Session | None = None) -> dict[str, str]:
    """Keep local overrides out of the signed profile's preparation and login."""
    env = {
        key: value
        for key, value in base.items()
        if not key.upper().startswith("HORIZON_")
    }
    if session is not None:
        origin = DraslClient(session.origin).base_url
        env["HORIZON_API_DISCOVERY"] = origin + "/launcher/horizon/discovery"
    return env


def prepare(
    root: Path,
    release: Release,
    folder: Path,
    env: dict[str, str],
    cancel: threading.Event,
    progress: Callable[[Progress], None],
) -> None:
    """Reuse complete local resources or prepare them from verified original files."""
    runtime, preparer = _binaries(release, folder)
    resources = _resources(release, folder)
    home = inside(folder, "horizon/java")
    metadata = inside(folder, "horizon/version.json")
    check = [str(preparer), "--root", str(runtime.parent), "--output", str(resources)]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    prep_env = environment(env)
    prep_env["JAVA_HOME"] = str(home)
    local_file(root, "userdata/tmp").mkdir(parents=True, exist_ok=True)
    options = {"cwd": folder, "env": prep_env, "creationflags": flags}
    try:
        if (
            subprocess.run(
                [*check, "--check"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
                **options,
            ).returncode
            == 0
        ):
            return
        source = originals(
            metadata,
            local_file(root, f"cache/horizon-originals/{release.minecraft}"),
            release.minecraft,
            cancel,
            lambda done, total, speed: progress(
                Progress(
                    "Скачиваем ресурсы Minecraft", done, total, bytes_per_second=speed
                )
            ),
        )
        progress(Progress("Готовим ресурсы Horizon", 0, 0))
        resources.parent.mkdir(parents=True, exist_ok=True)
        log = local_file(root, "userdata/logs/horizon-prepare.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        _prepare_process(
            [
                *check,
                "--prepare",
                "--complete",
                "--version-json",
                str(metadata),
                "--client-jar",
                str(source / "versions/client.jar"),
                "--server-jar",
                str(source / "versions/server.jar"),
                "--libraries-dir",
                str(source / "libraries"),
                "--assets-dir",
                str(source / "assets"),
                "--java-home",
                str(home),
            ],
            options,
            log,
            cancel,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ReleaseError(
            "Не удалось запустить подготовку ресурсов Horizon."
        ) from error


def _prepare_process(argv, options, log, cancel):
    with (
        log.open("wb") as stream,
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            **options,
        ) as process,
    ):
        deadline = time.monotonic() + 1200
        while process.poll() is None:
            cancelled = cancel.wait(0.25)
            if cancelled or time.monotonic() >= deadline:
                process.kill()
                process.wait(timeout=10)
                raise ReleaseError(
                    "Подготовка ресурсов приостановлена."
                    if cancelled
                    else "Подготовка ресурсов заняла слишком много времени."
                )
        if process.returncode:
            raise ReleaseError(
                "Horizon не смог подготовить ресурсы. Подробности в horizon-prepare.log."
            )


def command(release: Release, folder: Path) -> list[str]:
    """Use only the signed executable and address with the native launch API."""
    runtime, _ = _binaries(release, folder)
    name = HORIZON_BINARIES[release.platform]
    sealed = next(artifact for artifact in release.files if artifact.path == name)
    if sha256_file(runtime) != sealed.sha256:
        raise ReleaseError("Проверка клиента Horizon не пройдена.")
    home = local_file(folder, "horizon-home")
    home.mkdir(parents=True, exist_ok=True)
    options = local_file(folder, "options.txt")
    if not options.exists():
        atomic_write(options, b"lang:ru_ru\nrenderDistance:6\nsimulationDistance:5\n")
    return [
        str(runtime),
        "--resources",
        str(_resources(release, folder)),
        "--game-dir",
        str(folder),
        "--home",
        str(home),
        "--server",
        release.launch["server"],
        "--session-stdin",
    ]


def write_session(process: subprocess.Popen, session: Session) -> None:
    """Send only the game identity and bearer through the child's private input pipe."""
    assert process.stdin is not None
    payload = json.dumps(
        {
            "name": session.player_name,
            "uuid": session.player_uuid,
            "access_token": session.access_token,
            "user_type": "drasl",
        }
    ).encode()
    with contextlib.suppress(BrokenPipeError), process.stdin:
        process.stdin.write(payload + b"\n")
