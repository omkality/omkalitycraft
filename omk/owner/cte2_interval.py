"""Adjust the live CTE2 Simple Backups clock without replacing other settings."""

import os
import re
import secrets
import stat
import tomllib
from pathlib import Path

_FILE = "simplebackups-common.toml"
_LIMIT = 65536
_CONTROLS = {
    "enabled": True,
    "backupType": "FULL_BACKUPS",
    "maxDiskSize": "12 GB",
    "outputPath": "simplebackups",
    "noPlayerBackups": True,
    "useTickCounter": False,
    "saveAll": True,
}


def _change(raw, minutes):
    text = raw.decode("utf-8")
    config = tomllib.loads(text)
    for name, value in _CONTROLS.items():
        current = config.get(name)
        if type(current) is not type(value) or current != value:
            raise ValueError(f"Unexpected CTE2 backup control {name}")
    updates = {"timer": minutes, "backupsToKeep": 13}
    for key, allowed in (("timer", (1440, 360, 30)), ("backupsToKeep", (6, 13))):
        current = config.get(key)
        if type(current) is not int or current not in allowed:
            raise ValueError(f"Unexpected CTE2 backup setting {key}")
        text, count = re.subn(
            rf"^([ \t]*{key}[ \t]*=[ \t]*){current}(?=[ \t]*(?:#[^\n]*)?\r?$)",
            rf"\g<1>{updates[key]}",
            text,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError(f"Ambiguous CTE2 backup setting {key}")
    if tomllib.loads(text) != config | updates:
        raise ValueError("Unexpected change to CTE2 backup settings")
    return text.encode("utf-8")


def _version(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _check_path(folder, directory, original):
    if (
        folder.resolve(strict=True) != folder
        or not os.path.samestat(folder.lstat(), os.fstat(directory))
        or _version((folder / _FILE).lstat()) != _version(original)
    ):
        raise ValueError("CTE2 configuration changed concurrently")


def _replace(folder, directory, original, payload):
    name = f".omk-cte2-{secrets.token_hex(16)}"
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(name, flags, 0o600, dir_fd=directory)
    try:
        if os.write(fd, payload) != len(payload):
            raise OSError("Short write to staged CTE2 configuration")
        info = os.fstat(fd)
        if (info.st_uid, info.st_gid) != (original.st_uid, original.st_gid):
            os.fchown(fd, original.st_uid, original.st_gid)
        os.fchmod(fd, stat.S_IMODE(original.st_mode))
        os.fsync(fd)
        staged = os.fstat(fd)
        if (
            staged.st_nlink != 1
            or _version((folder / name).lstat()) != _version(staged)
            or os.pread(fd, _LIMIT + 1, 0) != payload
        ):
            raise ValueError("Staged CTE2 configuration changed")
        _check_path(folder, directory, original)
        os.replace(name, _FILE, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
        # NightConfig 3.6.4 watches ENTRY_MODIFY only. A rename alone does
        # not invalidate Forge's cached config values on Linux.
        current = os.fstat(fd)
        _check_path(folder, directory, current)
        if current.st_nlink != 1 or os.pread(fd, _LIMIT + 1, 0) != payload:
            raise ValueError("Published CTE2 configuration changed")
        if os.pwrite(fd, payload, 0) != len(payload):
            raise OSError("Could not notify the CTE2 config watcher")
        os.fsync(fd)
        _check_path(folder, directory, os.fstat(fd))
        if os.pread(fd, _LIMIT + 1, 0) != payload:
            raise ValueError("Unexpected CTE2 configuration after publication")
    finally:
        try:
            if os.path.samestat(
                os.fstat(fd), os.stat(name, dir_fd=directory, follow_symlinks=False)
            ):
                os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
        finally:
            os.close(fd)


def set_interval(root: Path, minutes: int) -> bool:
    """Set the CTE2 full ZIP interval to 30 or 360 minutes and keep up to 13.

    Return whether a new configuration was published. Runtime reload is
    asynchronous and must be confirmed separately on the Forge server.
    """
    if os.name != "posix" or type(minutes) is not int or minutes not in (30, 360):
        raise ValueError("Expected a POSIX CTE2 volume and a supported interval")
    folder = root / "config"
    if folder.resolve(strict=True) != folder:
        raise ValueError("Linked CTE2 path")
    owner = root.lstat().st_uid
    for parent in (root, folder):
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner
            or info.st_mode & 0o022
        ):
            raise ValueError("Unsafe CTE2 configuration directory")
    import fcntl  # noqa: PLC0415

    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = os.stat(_FILE, dir_fd=directory, follow_symlinks=False)
        if (
            not stat.S_ISREG(original.st_mode)
            or original.st_nlink != 1
            or original.st_uid != owner
            or stat.S_IMODE(original.st_mode) not in (0o600, 0o640, 0o644)
            or not 0 < original.st_size <= _LIMIT
        ):
            raise ValueError("Unsafe CTE2 configuration file")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(_FILE, flags, dir_fd=directory), "rb") as stream:
            if _version(os.fstat(stream.fileno())) != _version(original):
                raise ValueError("CTE2 configuration changed concurrently")
            raw = stream.read(_LIMIT + 1)
        _check_path(folder, directory, original)
        payload = _change(raw, minutes)
        if payload == raw:
            return False
        _replace(folder, directory, original, payload)
        return True
    finally:
        os.close(directory)
