"""CTE2 live TOML edits must not change unrelated controls or follow links."""

import json
import os
import stat

import pytest

from omk.owner.cte2_interval import set_interval
from omk.shared.profiles import PROJECT_ROOT

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX game volume")
ORIGINAL = (
    b'# timer = 120\r\nenabled = true\r\nbackupType = "FULL_BACKUPS"\r\n'
    b"backupsToKeep = 6  # old\r\n\ttimer\t= 1440  # minutes\r\n"
    b'maxDiskSize = "12 GB"\r\noutputPath = "simplebackups"\r\n'
    b"noPlayerBackups = true\r\nuseTickCounter = false\r\nsaveAll = true\r\n"
    b'[extra]\r\nnote = "timer = 1440"\r\n'
)


def _install(root, data=ORIGINAL):
    file = root / "config/simplebackups-common.toml"
    file.parent.mkdir(parents=True, mode=0o755)
    file.write_bytes(data)
    file.chmod(0o644)
    return file


def test_defaults_and_switch_preserve_comments_permissions_and_wake_watcher(
    tmp_path, monkeypatch
):
    settings = PROJECT_ROOT / "profiles/server-defaults/cte2-policy.json"
    policy = json.loads(settings.read_bytes())["simplebackups"]
    assert policy["timer"] == 360 and policy["backupsToKeep"] == 13
    assert policy["enabled"] and policy["noPlayerBackups"]
    assert policy["maxDiskSize"] == "12 GB"
    root = tmp_path.resolve()
    file = _install(root)
    original = file.stat()
    notifications = []
    pwrite = os.pwrite

    def notify(fd, data, offset):
        assert offset == 0 and file.read_bytes() == data
        assert os.path.samestat(file.stat(), os.fstat(fd))
        notifications.append(data)
        return pwrite(fd, data, offset)

    monkeypatch.setattr(os, "pwrite", notify)
    for minutes in (360, 30, 360):
        previous = file.stat()
        assert set_interval(root, minutes) is True
        content = ORIGINAL.replace(b"Keep = 6", b"Keep = 13").replace(
            b"= 1440  #", f"= {minutes}  #".encode()
        )
        assert file.read_bytes() == content == notifications[-1]
        after = file.stat()
        assert after.st_ino != previous.st_ino
        assert stat.S_IMODE(after.st_mode) == 0o644
        assert (after.st_uid, after.st_gid) == (original.st_uid, original.st_gid)
        assert set_interval(root, minutes) is False
        assert os.path.samestat(file.stat(), after)
    assert len(notifications) == 3
    assert list(file.parent.iterdir()) == [file]


@pytest.mark.parametrize("minutes", [0, 60, 1440, 30.0, True, "30"])
def test_unapproved_target_is_not_written(tmp_path, minutes):
    root = tmp_path.resolve()
    file = _install(root)
    with pytest.raises(ValueError):
        set_interval(root, minutes)
    assert file.read_bytes() == ORIGINAL


@pytest.mark.parametrize(
    "old,new",
    [
        (b"1440 ", b"600 "),
        (b"Keep = 6", b"Keep = 7"),
        (b"Keep = 6", b"Keep = 6.0"),
        (b"12 GB", b"32 GB"),
        (b"FULL_BACKUPS", b"MODIFIED_SINCE_FULL"),
        (b"enabled = true", b"enabled = false"),
        (b"noPlayerBackups = true", b"noPlayerBackups = 1"),
        (b"saveAll = true", b"saveAll = false"),
        (b"useTickCounter = false", b"useTickCounter = true"),
        (b"simplebackups", b"other"),
        (b"[extra]", b"timer = 360"),
        (b"[extra]", b"[extra]\ntimer = 1440"),
        pytest.param(b"[extra]", b"#" + b"x" * 65536, id="oversized-file"),
    ],
)
def test_unexpected_settings_rejected(tmp_path, old, new):
    root = tmp_path.resolve()
    data = ORIGINAL.replace(old, new)
    file = _install(root, data)
    with pytest.raises(ValueError):
        set_interval(root, 30)
    assert file.read_bytes() == data


@pytest.mark.parametrize(
    "kind", ["file", "hardlink", "config", "root", "writable", "directory"]
)
def test_refuse_untrusted_config(tmp_path, kind):
    root = tmp_path.resolve() / "cte2"
    file = _install(root)
    if kind == "hardlink":
        os.link(file, root / "other")
    elif kind == "writable":
        file.chmod(0o666)
    elif kind == "directory":
        file.parent.chmod(0o777)
    else:
        path = {"root": root, "config": file.parent, "file": file}[kind]
        original = path.rename(tmp_path.resolve() / "other")
        path.symlink_to(original)
    with pytest.raises(ValueError):
        set_interval(root, 30)
    assert file.read_bytes() == ORIGINAL


def test_competing_edit_wins_before_rename(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    file = _install(root)
    competing = ORIGINAL + b"# another edit"
    sync = os.fsync

    def sync_and_edit(fd):
        sync(fd)
        file.write_bytes(competing)

    monkeypatch.setattr(os, "fsync", sync_and_edit)
    with pytest.raises(ValueError, match="concurrently"):
        set_interval(root, 30)
    assert file.read_bytes() == competing
    assert list(file.parent.iterdir()) == [file]


def test_short_notification_never_truncates_file(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    file = _install(root)
    monkeypatch.setattr(os, "pwrite", lambda fd, data, offset: 0)
    with pytest.raises(OSError, match="watcher"):
        set_interval(root, 360)
    assert file.read_bytes() == ORIGINAL.replace(b"Keep = 6", b"Keep = 13").replace(
        b"= 1440  #", b"= 360  #"
    )
