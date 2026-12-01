#!/usr/bin/env python3
"""Apply the CTE2 policy and keep its automatic backups on a fixed-size filesystem."""

import fcntl
import json
import os
import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path

from configure_cte2 import _write, settings_files

CONTAINER = "omk-vps-cte2-214"
VOLUME = "omk-vps-cte2-214-game"
ROOT = Path("/srv/omkalitycraft/cte2-214")
SOCKET_UNIT = "omk-cte2-214.socket"
PROXY_UNIT = "omk-cte2-214.service"
MOUNT_UNIT = "omk-cte2-backups.service"
GAME_UNIT = "omk-cte2-game.service"
SYSTEMD = Path("/etc/systemd/system")
GIB = 1024**3
RCON_ERRORS = (OSError, ValueError, struct.error)


def run(*argv, timeout=180, check=True):
    return subprocess.run(
        argv, check=check, timeout=timeout, text=True, capture_output=True
    )


def cfg_value(props, key):
    return next(
        line.partition("=")[2].strip()
        for line in props.splitlines()
        if line.startswith(key + "=")
    )


def rcon(volume, *commands):
    props = (volume / "server.properties").read_text()
    password = cfg_value(props, "rcon.password")

    def exchange(peer, stream, number, kind, message):
        body = struct.pack("<ii", number, kind) + message.encode() + b"\0\0"
        peer.sendall(struct.pack("<i", len(body)) + body)
        (length,) = struct.unpack("<i", stream.read(4))
        if not 10 <= length <= 16384:
            raise OSError("Invalid CTE2 RCON response length")
        data = stream.read(length)
        actual, _ = struct.unpack("<ii", data[:8])
        if actual != number:
            raise OSError("CTE2 RCON rejected the request")
        return data[8:-2].decode()

    with (
        socket.create_connection(("127.0.0.1", 25681), timeout=5) as peer,
        peer.makefile("rb") as stream,
    ):
        exchange(peer, stream, 1, 3, password)
        return [
            exchange(peer, stream, number, 2, command)
            for number, command in enumerate(commands, start=2)
        ]


def online_players(volume):
    answer = rcon(volume, "list")[0].split()
    if len(answer) < 3 or answer[:2] != ["There", "are"] or not answer[2].isdigit():
        raise ValueError("Could not verify the CTE2 player count")
    return int(answer[2])


def discover_volume():
    meta = json.loads(run("docker", "inspect", CONTAINER).stdout)[0]
    mounts = [
        mount
        for mount in meta["Mounts"]
        if mount.get("Name") == VOLUME and mount["Destination"] == "/data"
    ]
    if (
        len(mounts) != 1
        or not meta["State"]["Running"]
        or (meta["Config"]["Labels"] or {}).get("com.omkalitycraft.pack") != "cte2"
        or meta["Config"]["User"] != "10001:10001"
    ):
        raise ValueError("Unexpected CTE2 runtime")
    volume = Path(mounts[0]["Source"])
    if volume.resolve(strict=True) != volume or volume.parts[-2:] != (VOLUME, "_data"):
        raise ValueError("Unexpected CTE2 volume path")
    return volume


def wait_ready(volume):
    for _ in range(90):
        time.sleep(2)
        try:
            online_players(volume)
        except RCON_ERRORS:
            continue
        return
    raise TimeoutError("CTE2 did not respond after reload")


def border_size(volume):
    answer = rcon(volume, "worldborder get")[0].split()
    if answer[:5] != ["The", "world", "border", "is", "currently"]:
        raise ValueError("Could not verify the CTE2 world border")
    return int(answer[5])


def set_border(volume, width):
    rcon(volume, f"worldborder set {width}")
    if border_size(volume) != width:
        raise RuntimeError("The CTE2 world border was not applied")
    rcon(volume, "save-all flush")


def verify_backup_mount(directory, capacity):
    if not os.path.ismount(directory):
        raise RuntimeError("CTE2 backup filesystem did not mount")
    run(
        "docker",
        "exec",
        "--user",
        "10001:10001",
        CONTAINER,
        "test",
        "-w",
        "/data/simplebackups",
    )
    output = run("docker", "exec", CONTAINER, "df", "-Pk", "/data/simplebackups").stdout
    blocks = int(output.splitlines()[1].split()[1])
    if not capacity * 9 // 10 <= blocks * 1024 <= capacity:
        raise RuntimeError(
            "The CTE2 container cannot see its bounded backup filesystem"
        )


def units(directory, image):
    return {
        SYSTEMD / MOUNT_UNIT: f"""[Unit]
Description=Bounded Craft to Exile 2 backup filesystem
RequiresMountsFor={image.parent}
Before={GAME_UNIT}
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/mount -o loop,nodev,nosuid,noexec {image} {directory}
ExecStop=/bin/umount {directory}
""",
        SYSTEMD / GAME_UNIT: f"""[Unit]
Description=Craft to Exile 2 game container
Requires=docker.service {MOUNT_UNIT}
PartOf=docker.service
After=docker.service {MOUNT_UNIT}
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=/usr/bin/mountpoint -q {directory}
ExecStart=/usr/bin/docker start {CONTAINER}
ExecStop=/usr/bin/docker stop --timeout 120 {CONTAINER}
TimeoutStopSec=130
[Install]
WantedBy=multi-user.target
""",
        SYSTEMD / (SOCKET_UNIT + ".d") / "game-dependencies.conf": f"""[Unit]
Requires={GAME_UNIT}
After={GAME_UNIT}
""",
    }


def restore(volume, files, service_files, previous, directory, created, old_border):
    run("systemctl", "disable", GAME_UNIT, check=False)
    run("systemctl", "stop", GAME_UNIT, check=False)
    run("systemctl", "stop", MOUNT_UNIT, check=False)
    for path in service_files:
        path.unlink(missing_ok=True)
    run("systemctl", "daemon-reload")
    for path, data in files.items():
        _write(path, data)
    if os.path.ismount(directory):
        raise RuntimeError("Could not unmount the CTE2 backup filesystem on rollback")
    if created:
        directory.rmdir()
    if previous.is_dir():
        previous.rename(directory)
    run("docker", "start", CONTAINER)
    wait_ready(volume)
    if old_border is not None and border_size(volume) != old_border:
        set_border(volume, old_border)
    run("systemctl", "start", SOCKET_UNIT)


def use_bounded_backups(volume, policy):
    image = ROOT / "backups.ext4"
    directory = volume / "simplebackups"
    previous = ROOT / "simplebackups-before-bounded-volume"
    if image.exists() or previous.exists() or os.path.ismount(directory):
        raise ValueError("A previous CTE2 backup storage change needs review")
    if directory.resolve() != directory:
        raise ValueError("Unexpected existing backup directory")
    capacity = policy["backup_volume_gib"] * GIB
    if shutil.disk_usage(ROOT).free < capacity + 24 * GIB:
        raise RuntimeError("The host lacks space for the backup allocation and reserve")
    if directory.is_dir():
        existing = sum(
            path.stat().st_size for path in directory.rglob("*") if path.is_file()
        )
        if existing > 12 * GIB or any(
            path.is_symlink() for path in directory.rglob("*")
        ):
            raise ValueError("Existing backup contents need review before migration")
    return image, directory, previous


def mount_backup_storage(service_files, previous, directory):
    for path, data in service_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", MOUNT_UNIT)
    if not os.path.ismount(directory):
        raise RuntimeError("CTE2 backup filesystem did not mount")
    if previous.is_dir():
        run("rsync", "-a", "--checksum", f"{previous}/", f"{directory}/")
        difference = run("rsync", "-ani", "--checksum", f"{previous}/", f"{directory}/")
        if difference.stdout:
            raise RuntimeError("Previous CTE2 backups did not migrate correctly")
    os.chown(directory, 10001, 10001)
    directory.chmod(0o750)


def apply(volume, policy):
    image, directory, previous = use_bounded_backups(volume, policy)
    config = settings_files(volume, policy)
    original = {path: path.read_bytes() for path in config}
    service_files = units(directory, image)
    if any(path.exists() for path in service_files) or online_players(volume):
        raise RuntimeError("CTE2 is occupied or backup units already exist")
    with image.open("xb"):
        image.chmod(0o600)
    capacity = policy["backup_volume_gib"] * GIB
    try:
        run("fallocate", "-l", str(capacity), str(image))
        run("mkfs.ext4", "-q", "-m", "0", str(image))
        if online_players(volume):
            raise RuntimeError("A player connected before maintenance")
    except Exception:
        image.unlink()
        raise
    created = False
    old_border = None
    run("systemctl", "stop", SOCKET_UNIT, PROXY_UNIT)
    try:
        if online_players(volume):
            raise RuntimeError("CTE2 is occupied")
        run("docker", "stop", "--timeout", "120", CONTAINER)
    except Exception:
        run("systemctl", "start", SOCKET_UNIT)
        image.unlink()
        raise
    try:
        if directory.exists():
            directory.rename(previous)
        directory.mkdir(mode=0o000)
        created = True
        mount_backup_storage(service_files, previous, directory)
        for path, data in config.items():
            _write(path, data)
        run("systemctl", "start", GAME_UNIT)
        wait_ready(volume)
        verify_backup_mount(directory, capacity)
        old_border = border_size(volume)
        if old_border != policy["world_border_blocks"]:
            set_border(volume, policy["world_border_blocks"])
        run("systemctl", "enable", GAME_UNIT)
        run("systemctl", "start", SOCKET_UNIT)
    except Exception:
        restore(
            volume, original, service_files, previous, directory, created, old_border
        )
        raise


def main():
    if os.getuid() != 0 or socket.gethostname() != "project.omkality":
        raise RuntimeError("This operation is for the OmkalityCraft VPS")
    policy = json.loads(Path(__file__).with_name("cte2-policy.json").read_bytes())
    # Fix the upper bound here as well as in the policy sent with this change.
    if policy["backup_volume_gib"] != 16 or policy["world_border_blocks"] != 32768:
        raise ValueError("Unexpected CTE2 backup volume capacity")
    with Path("/run/lock/omk-cte2-backup-policy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        volume = discover_volume()
        apply(volume, policy)
        print("CTE2 policy active with a 16 GiB backup filesystem", flush=True)


if __name__ == "__main__":
    main()
