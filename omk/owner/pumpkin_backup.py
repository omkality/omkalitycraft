"""Verified world archives for the explicitly managed Pumpkin service."""

import hashlib
import re
import subprocess
from contextlib import contextmanager

from omk.backups.backup_archive import regular_file, validate_inventory
from omk.backups.stopped_world_backup import inventory
from omk.deployment.ingress import operations_clear
from omk.owner import admin_backups, hourly_backups
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cold_world_reset import systemctl as _systemctl
from omk.owner.game_adapter import menu_action
from omk.shared.fs import resolved

DATA = "plugins/data/omkality-utilities"
RESET_STAGING = ".omk-dimension-reset"
PROPERTIES = (
    "LoadState",
    "WorkingDirectory",
    "ActiveState",
    "Result",
    "InvocationID",
    "ExecMainStartTimestampMonotonic",
)


def _call(*args, timeout=15):
    try:
        call = subprocess.run(
            args,
            timeout=timeout,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        raise AdminError("Pumpkin service operation failed") from None
    return call.stdout


def _state(service, root):
    text = _systemctl("show", *[f"--property={key}" for key in PROPERTIES], service)
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if (
        set(values) != set(PROPERTIES)
        or values["LoadState"] != "loaded"
        or values["WorkingDirectory"] != str(root)
    ):
        raise AdminError("Pumpkin service does not match the configured game root")
    return values


def invocation_log(invocation):
    """Read the bounded journal of this exact systemd service invocation."""
    return _call(
        "journalctl",
        "--no-pager",
        "--output=cat",
        "--lines=160",
        f"_SYSTEMD_INVOCATION_ID={invocation}",
    )


def _saved(invocation):
    _, marker, tail = invocation_log(invocation).rpartition("Starting save.")
    if (
        not marker
        or "Completed save!" not in tail
        or "The server has stopped." not in tail
        or " ERROR " in tail
    ):
        raise AdminError("Pumpkin did not confirm a complete world save at shutdown")


def _input(world, **options):
    files = inventory(world, **options)
    for name in ("homes.json", "claims.json"):
        relative = f"{DATA}/{name}"
        path = world.parent / relative
        if not path.exists() and not path.is_symlink():
            continue
        if resolved(path) != path:
            raise AdminError("Linked Pumpkin utilities state")
        length = regular_file(path)
        if length > 16 * 1024**2:
            raise AdminError("Pumpkin utilities state exceeds the snapshot bound")
        with path.open("rb") as stream:
            files[relative] = {
                "bytes": length,
                "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
            }
    validate_inventory(
        files,
        max_expanded_bytes=options["max_expanded_bytes"],
        path_policy=options["path_policy"],
    )
    return files


def create_stopped(config, server, verify_stopped):
    """Verify and publish a backup of an already stopped Pumpkin instance."""
    folder = hourly_backups._path(config, server)
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    return hourly_backups._package(
        config.servers[server] / "world",
        folder,
        lambda _phase: None,
        verify_stopped,
        read_input=_input,
    )


def create_live(config, server, service, invocation, progress):
    """Verify a new save and archive without requesting a shutdown."""
    root = config.servers[server]
    world = root / "world"

    def verify_running():
        if active_invocation(service, root) != invocation:
            raise AdminError("Pumpkin перезапустился во время копирования.")

    verify_running()
    endpoint, token = game_credential(config, server)
    save_live(root, invocation, endpoint, token)
    folder = hourly_backups._path(config, server)
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    return hourly_backups._package(
        world, folder, progress, verify_running, read_input=_input
    )


def save_live(root, invocation, endpoint, token):
    """Require a level.dat write and inspect the current invocation after one save."""
    level = root / "world/level.dat"
    regular_file(level)
    previous_write = level.stat().st_mtime_ns
    previous_log = invocation_log(invocation).splitlines()
    menu_action(endpoint, token, "save", root, None)
    latest_log = invocation_log(invocation)
    if previous_log:
        latest_log = latest_log.rpartition(previous_log[-1])[-1]
    if level.stat().st_mtime_ns <= previous_write or "ERROR" in latest_log:
        raise AdminError("Pumpkin не подтвердил сохранение мира.")


def active_invocation(service, root, *, allow_stopped=False):
    """Identify the managed instance, optionally accepting a clean stop."""
    state = _state(service, root)
    if (
        allow_stopped
        and state["ActiveState"] == "inactive"
        and state["Result"] == "success"
    ):
        return None
    invocation = state["InvocationID"]
    if state["ActiveState"] != "active" or not re.fullmatch(
        r"[a-f0-9]{32}", invocation
    ):
        raise AdminError("The managed Pumpkin service must be running")
    return invocation


@contextmanager
def stopped(service, root, invocation, *, resume=lambda: True):
    """Hold a verified, cleanly stopped instance while the owner lock is held."""
    if active_invocation(service, root) != invocation:
        raise AdminError("Pumpkin restarted before it could be stopped")
    stopped_ids = {"", invocation, "0" * 32}

    def verify_stopped():
        state = _state(service, root)
        if (
            state["ActiveState"] != "inactive"
            or state["Result"] != "success"
            or state["InvocationID"] not in stopped_ids
        ):
            raise AdminError("A clean, unchanged Pumpkin shutdown was not observed")

    try:
        _systemctl("stop", service, timeout=170)
        verify_stopped()
        _saved(invocation)
        yield verify_stopped
    finally:
        state = _state(service, root)
        if (
            state["ActiveState"] == "inactive"
            and state["InvocationID"] in stopped_ids
            and resume()
        ):
            _systemctl("start", service, timeout=60)


def create(config, server):
    """Request a clean stop, verify an archive on the VPS and restart the service."""
    root = config.servers[server]
    service = f"omk-pumpkin@{server}.service"
    with admin_backups.locked(config):
        pending = root / RESET_STAGING
        if pending.exists() or pending.is_symlink():
            raise AdminError("An unfinished Pumpkin dimension reset needs review")
        operations_clear(config, server)
        with stopped(service, root, active_invocation(service, root)) as verify_stopped:
            return create_stopped(config, server, verify_stopped)
