"""Start only a verified release, keep paths local, and redact credential output."""

import contextlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psutil

from launcher import game_window, horizon_game
from launcher.game_presence import GamePresence
from launcher.horizon_profile import HORIZON, HORIZON_BINARIES
from launcher.pack import dj2_startup
from launcher.pack.client_defaults import prepare_client_defaults, use_work_area
from launcher.pack.client_policy import ClientDefaults
from launcher.pack.log_policy import prepare_logging, prune_game_logs
from launcher.pack.mod_policy import clean_extra_mods, verify_mods
from launcher.paths import BRAND_ICON, DJ2_GAME_ICON
from launcher.pumpkin_preview import PUMPKIN
from launcher.releases import (
    FORGE_BOOTSTRAP_MAIN,
    FORGE_LEGACY_MAIN,
    Release,
    ReleaseError,
    inside,
)
from launcher.session import Session
from launcher.version import VERSION
from omk.observability.diagnostics import (
    BoundedLog,
    collect_output,
    environment_snapshot,
    event,
    failure,
)
from omk.observability.incident_delivery import submit_pending
from omk.observability.incidents import (
    RunningCrashWatcher,
    capture_incident,
    crash_fingerprints,
)
from omk.shared.fs import resolved


def _is_pack_process(arguments: list[str], release: Release) -> bool:
    if release.pack_id == HORIZON.id:
        if not arguments or "--game-dir" not in arguments:
            return False
        try:
            folder = Path(arguments[arguments.index("--game-dir") + 1])
            expected = folder / HORIZON_BINARIES[release.platform]
            return folder.is_absolute() and resolved(Path(arguments[0])) == resolved(
                expected
            )
        except IndexError, OSError:
            return False
    try:
        classpath = arguments.index("-cp")
    except ValueError:
        return False
    if arguments[classpath + 2 : classpath + 3] != [release.launch["main_class"]]:
        return False
    options = arguments[1:classpath]
    crash_path = next(
        (
            arg.removeprefix("-XX:ErrorFile=")
            for arg in options
            if arg.startswith("-XX:ErrorFile=")
        ),
        "",
    )
    crash = Path(crash_path)
    instance = crash.parent
    return (
        crash.is_absolute()
        and crash.name == "hs_err_pid%p.log"
        and instance.name == release.pack_id
        and instance.parent.name == "instances"
        and "-Dauthlibinjector.side=client" in options
        and f"-Duser.home={instance.parent.parent / 'userdata/java-home'}" in options
    )


def _game_environment(root: Path) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"}
    }
    temporary = str(root / "userdata/tmp")
    environment.update(
        TMP=temporary,
        TEMP=temporary,
        TMPDIR=temporary,
        # Crash Assistant 1.11.9 checks this before starting its companion app.
        DisableEntirelyCrashAssistantModOnSystem="true",
    )
    if sys.platform.startswith("linux"):
        environment["XDG_CACHE_HOME"] = str(root / "userdata/cache")
    return environment


def _dj2_dock_title(release: Release) -> str | None:
    """Match the Ender Modpack Tweaks window title without using arbitrary paths."""
    if release.pack_id != "dj2" or not release.platform.startswith("macos-"):
        return None
    version = release.version.partition("-omk.")[0]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        return None
    return f"OmkalityCraft · Divine Journey 2 · {version}"


def _dock_alias(root: Path, release: Release, executable: str) -> Path | None:
    # Java 8 honours -Xdock:name in the menu, but Dock reads the executable name.
    # Use a private, fresh directory and never rename the signed Java binary.
    title = _dj2_dock_title(release)
    if title is None:
        return None
    directory = None
    try:
        directory = Path(tempfile.mkdtemp(dir=root / "userdata/tmp", prefix="dock-"))
        alias = directory / title
        alias.symlink_to(Path(executable).absolute())
    except OSError:
        # Portable volumes such as exFAT can lack symlink support.
        if directory is not None:
            with contextlib.suppress(OSError):
                directory.rmdir()
        return None
    return alias


def _remove_dock_alias(
    alias: Path | None, process: subprocess.Popen | None = None
) -> None:
    # AppKit still needs the executable path after Popen returns.
    if alias is not None and (process is None or process.poll() is not None):
        with contextlib.suppress(OSError):
            alias.unlink()
            alias.parent.rmdir()


def _game_output(process: subprocess.Popen) -> Callable[[int], bytes]:
    """Read available output and finish within a second of the main JVM's exit."""
    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    deadline = None

    def read(count: int) -> bytes:
        nonlocal deadline
        while True:
            now = time.monotonic()
            if process.poll() is not None and deadline is None:
                deadline = now + 1
            if deadline is not None and now >= deadline:
                return b""
            try:
                return os.read(descriptor, count)
            except BlockingIOError:
                time.sleep(0.02)

    return read


@dataclass
class GameProcess:
    """Track the child process and the completion of its diagnostic capture."""

    process: subprocess.Popen = field(repr=False)
    log_path: Path
    folder: Path
    diagnostics_done: threading.Event = field(
        default_factory=threading.Event, repr=False
    )
    logging_failed: threading.Event = field(default_factory=threading.Event, repr=False)
    crash_report: Path | None = None
    crash_report_received: bool = False
    presence: GamePresence = field(default_factory=GamePresence, repr=False)
    startup: dj2_startup.Dj2Startup | None = field(default=None, repr=False)

    def observe(self, line: str) -> None:
        """Share redacted output between the game session and its startup indicator."""
        self.presence.observe(line)
        if self.startup is not None:
            self.startup.observe(line)

    def poll(self) -> int | None:
        """Return the game exit code when the child has stopped."""
        return self.process.poll()


def _signed_pumpkin_server(release: Release) -> tuple[str, int] | None:
    if release.pack_id != PUMPKIN.id:
        return None
    defaults = ClientDefaults.parse(release.launch.get("client_defaults", {}))
    for entry in defaults.servers:
        if entry.id == release.pack_id:
            target = urlsplit("//" + entry.address)
            if target.hostname is not None:
                return target.hostname, target.port or 25565
    return None


def _size_window(command: list[str], release: Release, folder: Path) -> bool:
    """Append window arguments after migration. Return whether the OS must maximize."""
    if not use_work_area(release, folder):
        return False
    if any(
        arg.partition("=")[0]
        in {"--fullscreen", "--width", "--height", "--earlywindow.maximized"}
        for arg in command
    ):
        return False
    if release.pack_id == "cte2" and release.minecraft == "1.20.1":
        # Forge passes its early display's native handle on to Minecraft.
        command.append("--earlywindow.maximized")
        return False
    command.extend(game_window.window_arguments(release))
    return True


class GameRunner:
    """Prepare a verified game instance and supervise its process."""

    def __init__(
        self,
        root: Path,
        *,
        memory_mb: int = 6144,
        report_origin: str | None = None,
        default_server: tuple[str, int] | None = None,
    ) -> None:
        if not 1024 <= memory_mb <= 16384:
            raise ValueError("Invalid memory setting")
        self.root = resolved(root)
        self.memory_mb = memory_mb
        self.report_origin = report_origin
        self.default_server = default_server

    def ensure_stopped(self, release: Release) -> None:
        """Detect a surviving client from any portable copy under the current account."""
        owner = psutil.Process().username()
        java_names = {"java", "javaw", "java.exe", "javaw.exe"}
        horizon_name = (
            Path(HORIZON_BINARIES[release.platform]).name
            if release.pack_id == HORIZON.id
            else None
        )
        for process in psutil.process_iter(["name", "username"]):
            if process.info["username"] != owner:
                continue
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                name = (process.info["name"] or "").casefold()
                # AppKit can give the JVM an application name instead of "java".
                if horizon_name is not None:
                    if name != horizon_name:
                        continue
                elif name not in java_names and (
                    not release.platform.startswith("macos-")
                    or Path(process.exe()).name.casefold() not in java_names
                ):
                    continue
                # The argument list can include a session token. Keep it in memory only.
                if _is_pack_process(process.cmdline(), release):
                    event(
                        self.root,
                        "game_already_running",
                        pack=release.pack_id,
                        pid=process.pid,
                    )
                    raise ReleaseError(
                        "Minecraft уже запущен. Завершите предыдущий запуск и повторите."
                    )

    def command(
        self,
        release: Release,
        folder: Path,
        session: Session,
        *,
        memory_mb: int | None = None,
        server: tuple[str, int] | None = None,
    ) -> list[str]:
        """Build the arguments for the selected release and session."""
        release.require_launcher()
        if not resolved(folder).is_relative_to(self.root):
            raise ReleaseError("Папка игры находится вне лаунчера.")
        if release.pack_id == HORIZON.id:
            return horizon_game.command(release, folder)
        return self._java_command(release, folder, session, memory_mb, server)

    def _java_command(
        self,
        release: Release,
        folder: Path,
        session: Session,
        memory_mb: int | None,
        server: tuple[str, int] | None,
    ) -> list[str]:
        memory_mb = self.memory_mb if memory_mb is None else memory_mb
        if type(memory_mb) is not int or not 1024 <= memory_mb <= 16384:
            raise ReleaseError("Недопустимое количество памяти для игры.")
        launch = release.launch
        private = self.root / "userdata"
        for name in ["tmp", "java-home", "logs"]:
            (private / name).mkdir(parents=True, exist_ok=True)
        java = inside(folder, launch["java"])
        agent = inside(folder, launch["agent"])
        values = {
            "username": session.player_name,
            "uuid": UUID(session.player_uuid).hex,
            "access_token": session.access_token,
            "instance_id": release.pack_id,
            "game_dir": str(folder),
            "assets_dir": str(inside(folder, launch["assets"])),
        }
        command = [
            str(java),
            "-Xms512M",
            f"-Xmx{memory_mb}M",
            "-XX:+UseG1GC",
            "-Dfile.encoding=UTF-8",
            f"-XX:ErrorFile={resolved(folder) / 'hs_err_pid%p.log'}",
            f"-Djava.library.path={inside(folder, launch['natives'])}",
            f"-Djava.io.tmpdir={private / 'tmp'}",
            f"-Duser.home={private / 'java-home'}",
            f"-javaagent:{agent}={session.origin}/authlib-injector",
            "-Dauthlibinjector.side=client",
        ]
        logging = prepare_logging(release.minecraft, private / "logging")
        if logging is not None:
            command.append(f"-Dlog4j.configurationFile={logging.as_uri()}")
        elif launch.get("logging"):
            command.append(
                f"-Dlog4j.configurationFile={inside(folder, launch['logging'])}"
            )
        ignored_jvm_args = {"-XX:+UseG1GC"}
        if (
            release.platform == "macos-arm64"
            and release.minecraft == "1.12.2"
            and any(
                path.startswith("libraries/org/lwjgl/lwjgl/2.")
                for path in launch["classpath"]
            )
        ):
            # LWJGL 2 needs the AppKit event loop on the main thread.
            ignored_jvm_args.add("-XstartOnFirstThread")
        command.extend(
            arg for arg in launch.get("jvm_args", []) if arg not in ignored_jvm_args
        )
        if launch["main_class"] == FORGE_BOOTSTRAP_MAIN:
            command.extend(
                [
                    f"-DlibraryDirectory={inside(folder, 'libraries')}",
                    f"-Djna.tmpdir={private / 'tmp'}",
                    f"-Dorg.lwjgl.system.SharedLibraryExtractPath={private / 'tmp'}",
                    f"-Dio.netty.native.workdir={private / 'tmp'}",
                    "-p",
                    os.pathsep.join(
                        str(inside(folder, path)) for path in launch["module_path"]
                    ),
                ]
            )
        if release.platform.startswith("macos-"):
            dock_icon = (
                inside(folder, launch["dock_icon"])
                if "dock_icon" in launch
                else DJ2_GAME_ICON
                if release.pack_id == "dj2"
                else BRAND_ICON
            )
            title = _dj2_dock_title(release) or "OmkalityCraft"
            command.extend([f"-Xdock:name={title}", f"-Xdock:icon={dock_icon}"])
        command.extend(
            [
                "-cp",
                os.pathsep.join(
                    str(inside(folder, item)) for item in launch["classpath"]
                ),
                launch["main_class"],
            ]
        )
        try:
            command.extend(arg.format_map(values) for arg in launch["game_args"])
        except KeyError, ValueError:
            raise ReleaseError(
                "Не удалось подготовить параметры запуска сборки."
            ) from None
        server = server or self.default_server or _signed_pumpkin_server(release)
        if server:
            host, port = server
            if launch["main_class"] != FORGE_LEGACY_MAIN:
                address = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
                command.extend(["--quickPlayMultiplayer", address])
            else:
                command.extend(["--server", host, "--port", str(port)])
        return command

    def _spawn(
        self,
        command: list[str],
        folder: Path,
        session: Session,
        release: Release,
    ) -> tuple[subprocess.Popen, Path | None]:
        env = _game_environment(self.root)
        native = release.pack_id == HORIZON.id
        if native:
            env = horizon_game.environment(env, session)
            presence_server = release.launch["server"]
            if presence_server is not None:
                env["HORIZON_OMKALITY_PRESENCE_SERVER"] = presence_server
            if sys.platform.startswith("linux"):
                audio = inside(folder, "horizon/lib/alsa")
                if (audio / "alsa.conf").is_file():
                    env["ALSA_CONFIG_DIR"] = str(audio)
                    env["ALSA_CONFIG_PATH"] = str(audio / "alsa.conf")
        maximize = _size_window(command, release, folder)
        alias = _dock_alias(self.root, release, command[0])
        try:
            process = subprocess.Popen(
                [str(alias), *command[1:]] if alias is not None else command,
                cwd=folder,
                env=env,
                shell=False,
                stdin=subprocess.PIPE if native else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as error:
            _remove_dock_alias(alias)
            failure(self.root, "horizon_start" if native else "java_start", error)
            raise
        if maximize:
            game_window.maximize_game_window(process, release)
        return process, alias

    def start(
        self,
        release: Release,
        folder: Path,
        session: Session,
        *,
        server: tuple[str, int] | None = None,
        memory_mb: int | None = None,
    ) -> GameProcess:
        """Prepare the instance, launch the game and collect its output."""
        self.ensure_stopped(release)
        command = self.command(
            release, folder, session, memory_mb=memory_mb, server=server
        )
        native = release.pack_id == HORIZON.id
        if not native:
            clean_extra_mods(release, folder)
            verify_mods(release, folder)
            prepare_client_defaults(release, folder)
        log = self.root / "userdata" / "logs" / f"{release.pack_id}-game.log"
        writer = BoundedLog(log)
        prune_game_logs(self.root, folder)
        started_at = time.time()
        baseline = crash_fingerprints(self.root, folder)
        presence = GamePresence(release)
        process, alias = self._spawn(command, folder, session, release)
        result = GameProcess(
            process,
            log,
            folder,
            presence=presence,
            startup=dj2_startup.for_release(release),
        )
        run_id = uuid4().hex
        watcher = RunningCrashWatcher(
            self.root,
            folder,
            release,
            session,
            baseline=baseline,
            run_id=run_id,
            memory_mb=self.memory_mb if memory_mb is None else memory_mb,
            launcher=VERSION,
        )
        watcher.start()
        event(
            self.root,
            "game_started",
            run_id=run_id,
            pack=release.pack_id,
            pack_version=release.version,
            minecraft=release.minecraft,
            platform=release.platform,
            launcher=VERSION,
            memory_mb=self.memory_mb if memory_mb is None else memory_mb,
            resources=environment_snapshot(self.root),
        )

        def collect() -> None:
            try:
                writer.write(
                    f"\n--- run {run_id}: {release.pack_id} {release.version} ---\n",
                    rotate=True,
                )
            except OSError:
                result.logging_failed.set()
            try:
                if native:
                    horizon_game.write_session(process, session)
                collect_output(
                    process.stdout,
                    writer,
                    (session.access_token, session.client_token),
                    on_error=result.logging_failed.set,
                    on_line=result.observe,
                    read=_game_output(process),
                )
                code = process.wait()
                handled = watcher.stop()
                previous = baseline if code else handled
                result.crash_report = next(
                    (
                        Path(name)
                        for name, fingerprint in crash_fingerprints(
                            self.root, folder
                        ).items()
                        if previous.get(name) != fingerprint
                    ),
                    None,
                )
                event(
                    self.root,
                    "game_exited",
                    run_id=run_id,
                    pack=release.pack_id,
                    exit_code=code,
                    logging_failed=result.logging_failed.is_set(),
                )
                try:
                    incident = capture_incident(
                        self.root,
                        folder,
                        release,
                        session,
                        run_id=run_id,
                        started_at=started_at,
                        exit_code=code,
                        memory_mb=self.memory_mb if memory_mb is None else memory_mb,
                        launcher=VERSION,
                        stdout_current=not result.logging_failed.is_set(),
                        baseline=handled,
                    )
                    result.crash_report_received = (
                        incident is not None
                        and submit_pending(
                            self.root,
                            self.report_origin,
                            session,
                            report_id=incident.stem,
                        )
                    )
                except (ValueError, TypeError) as error:
                    failure(self.root, "incident_capture", error)
                prune_game_logs(self.root, folder)
            except OSError as error:
                result.logging_failed.set()
                failure(self.root, "game_log", error)
            finally:
                _remove_dock_alias(alias, process)
                with contextlib.suppress(OSError):
                    watcher.stop()
                result.diagnostics_done.set()

        threading.Thread(
            target=collect, daemon=True, name=f"{release.pack_id}-game-log"
        ).start()
        return result
