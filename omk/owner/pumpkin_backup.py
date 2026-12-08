"""Cold archives for the explicitly managed Pumpkin service."""

import hashlib
import re
import subprocess

from omk.backups.backup_archive import regular_file, validate_inventory
from omk.backups.stopped_world_backup import inventory
from omk.deployment.ingress import operations_clear
from omk.owner import admin_backups, hourly_backups
from omk.owner.admin import AdminError
from omk.shared.fs import resolved

DATA = "plugins/data/omkality-utilities"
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


def _systemctl(*args, timeout=15):
    return _call("systemctl", "--system", *args, timeout=timeout)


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


def _saved(invocation):
    text = _call(
        "journalctl",
        "--no-pager",
        "--output=cat",
        "--lines=160",
        f"_SYSTEMD_INVOCATION_ID={invocation}",
    )
    _, marker, tail = text.rpartition("Starting save.")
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


def create(config, server):
    """Request a clean stop, verify an archive on the VPS and restart the service."""
    root = config.servers[server]
    service = f"omk-pumpkin@{server}.service"
    folder = hourly_backups._path(config, server)
    with admin_backups.locked(config):
        operations_clear(config, server)
        initial = _state(service, root)
        invocation = initial["InvocationID"]
        if initial["ActiveState"] != "active" or not re.fullmatch(
            r"[a-f0-9]{32}", invocation
        ):
            raise AdminError("Pumpkin backup requires the running game service")
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)

        def verify_stopped():
            state = _state(service, root)
            if (
                state["ActiveState"] != "inactive"
                or state["Result"] != "success"
                or state["InvocationID"] not in {"", invocation, "0" * 32}
            ):
                raise AdminError("A clean, unchanged Pumpkin shutdown was not observed")

        try:
            _systemctl("stop", service, timeout=170)
            verify_stopped()
            _saved(invocation)
            return hourly_backups._package(
                root / "world",
                folder,
                lambda _phase: None,
                verify_stopped,
                read_input=_input,
            )
        finally:
            state = _state(service, root)
            if state["ActiveState"] == "inactive" and state["InvocationID"] in {
                "",
                invocation,
                "0" * 32,
            }:
                _systemctl("start", service, timeout=60)
