"""Verify the world-only daily streams generated from synthetic native archives."""

import hashlib
import io
import json
import os
import stat
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest

from deploy.offsite import pull_hourly_windows
from omk.owner import native_daily


def _setup(tmp_path, server):
    private = tmp_path.resolve() / "operator"
    private.mkdir(mode=0o700)
    folder = private / "hourly-backups" / server
    folder.mkdir(mode=0o700, parents=True)
    root = tmp_path.resolve() / server
    if server == "cte2":
        pattern = "simplebackups/world_2026-01-{:02d}_00-07-30.zip"
        adapter = "forge120-rcon-v1"
    else:
        pattern = "backups/2026-01-{:02d}_05-40-42-auto.zip"
        adapter = "horizon-http-v1"
    config = SimpleNamespace(
        servers={server: root},
        private=private,
        game_consoles={server: SimpleNamespace(adapter=adapter)},
    )
    files = [root / pattern.format(i) for i in range(1, 9)]
    files[0].parent.mkdir(parents=True)
    return (config, server, folder), files


def _create(path, data=b"level", extras=()):
    with ZipFile(path, "w") as archive:
        archive.comment = b"private ZIP comment"
        archive.writestr("world/level.dat", data)
        archive.writestr("world/empty.dat", b"")
        archive.writestr("world/players/data/user.dat", b"inventory")
        archive.writestr("server.toml", b"private")
        archive.writestr("config/settings.json", b"private")
        archive.writestr("players.json", b"private")
        for name, payload in extras:
            archive.writestr(name, payload)


@pytest.mark.parametrize("server", ["cte2", "horizon"])
def test_stream_matches_windows_metadata_but_no_private_files(
    tmp_path, server, monkeypatch
):
    args, (path, *_) = _setup(tmp_path, server)
    extra = "world/data/goblintraders:goblin_trader_spawner.dat"
    _create(path, extras=[(extra, b"trader")])
    assert native_daily.exports(*args) == []
    assert native_daily.sync(*args) == 1
    [row] = native_daily.exports(*args)
    assert pull_hourly_windows._metadata(row) == row
    raw = io.BytesIO()
    native_daily.get(*args, row["snapshot"], raw)
    assert hashlib.sha256(raw.getvalue()).hexdigest() == row["sha256"]
    assert row["bytes"] == len(raw.getvalue())
    assert b"private" not in raw.getvalue()
    with ZipFile(raw) as z:
        assert set(z.namelist()) == {
            "world/level.dat",
            "world/empty.dat",
            "world/players/data/user.dat",
            extra,
        }
        assert z.read("world/level.dat") == b"level"
        assert z.read("world/empty.dat") == b""
        assert z.read(extra) == b"trader"
        assert z.testzip() is None
    assert list(args[-1].iterdir()) == [args[-1] / "native-daily.json"]
    monkeypatch.setattr(
        native_daily, "_repack", lambda *_: pytest.fail("Repeated repack")
    )
    assert native_daily.sync(*args) == 1
    assert native_daily.exports(*args) == [row]


def test_rotation_does_not_renumber_retained_files(tmp_path):
    args, files = _setup(tmp_path, "horizon")
    for path in files[:6]:
        _create(path)
    _create(files[0].with_name("2026-01-08_08-15-00-manual.zip"))
    assert native_daily.sync(*args) == 6
    rows = native_daily.exports(*args)
    assert len({r["snapshot"] for r in rows}) == 6
    assert rows[-1]["time"] == "2026-01-06T05:40:42+00:00"
    files[0].unlink()
    assert native_daily.exports(*args) == rows[1:]
    with pytest.raises(ValueError):
        native_daily.get(*args, rows[0]["snapshot"], io.BytesIO())
    _create(files[6])
    files[7].write_bytes(b"partial")
    assert native_daily.sync(*args) == 6
    assert native_daily.exports(*args)[:-1] == rows[1:]
    assert json.loads((args[-1] / "native-daily.json").read_bytes())["rejected"] == 1
    _create(files[7])
    assert native_daily.sync(*args) == 6
    assert native_daily.exports(*args)[:-2] == rows[2:]


def test_replaced_zip_never_served_under_old_or_new_id(tmp_path):
    args, (path, *_) = _setup(tmp_path, "cte2")
    _create(path)
    assert native_daily.sync(*args) == 1
    [row] = native_daily.exports(*args)
    old = path.stat()
    _create(path, b"other")
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    target = io.BytesIO()
    with pytest.raises(ValueError):
        native_daily.get(*args, row["snapshot"], target)
    assert not target.getvalue()
    assert native_daily.sync(*args) == 0
    assert not native_daily.exports(*args)


@pytest.mark.parametrize(
    "issue",
    [
        "missing",
        "link",
        "traversal",
        "case",
        "crc",
        "wrong-size",
        "excess",
        "null",
        "conflicting",
    ],
)
def test_bad_files_are_omitted_while_previous_copy_stays_available(
    tmp_path, issue, monkeypatch
):
    args, (ok, path, *_) = _setup(tmp_path, "cte2")
    _create(ok)
    if issue == "missing":
        _create(path, b"")
    elif issue == "link":
        info = ZipInfo("world/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        _create(path, extras=[(info, b"somewhere")])
    elif issue == "traversal":
        _create(path, extras=[("world/../../config", b"x")])
    elif issue == "case":
        _create(path, extras=[("world/LEVEL.dat", b"x")])
    elif issue == "crc":
        _create(path, b"unique-value")
        path.write_bytes(
            path.read_bytes().replace(b"unique-value", b"unique-value".upper())
        )
    elif issue == "wrong-size":
        monkeypatch.setattr(native_daily, "_WORLD_MAX", 64)
        _create(path, b"!" * 65)
    elif issue == "excess":
        monkeypatch.setattr(native_daily, "MAX_FILES", 3)
        _create(path, extras=[("world/one.dat", b"x")])
    elif issue == "null":
        _create(path, extras=[("world/foo!.dat", b"x")])
        path.write_bytes(path.read_bytes().replace(b"foo!", b"foo\x00"))
    else:
        _create(path, extras=[("world/level.dat/inner.dat", b"x")])
    assert native_daily.sync(*args) == 1
    [row] = native_daily.exports(*args)
    assert row["time"] == "2026-01-01T00:07:30+00:00"
    assert json.loads((args[-1] / "native-daily.json").read_bytes())["rejected"] == 1


def test_catalog_is_profile_bound_and_validates_entry_names(tmp_path):
    (config, server, folder), (path, *_) = _setup(tmp_path, "cte2")
    _create(path)
    with pytest.raises(ValueError):
        native_daily.sync(config, server, folder.parent)
    with pytest.raises(ValueError):
        native_daily.sync(config, "dj2", folder)
    assert native_daily.sync(config, server, folder) == 1
    index = folder / "native-daily.json"
    data = json.loads(index.read_bytes())
    data["files"]["../../secret.zip"] = data["files"].pop(path.name)
    index.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        native_daily.exports(config, server, folder)


@pytest.mark.skipif(os.name == "nt", reason="Linux publisher path checks")
def test_linked_sources_and_index_are_refused(tmp_path):
    args, (path, other, *_) = _setup(tmp_path, "horizon")
    _create(other)
    path.symlink_to(other)
    assert native_daily.sync(*args) == 1
    marker = args[-1] / "native-daily.json"
    marker.unlink()
    marker.symlink_to(other)
    with pytest.raises(RuntimeError):
        native_daily.sync(*args)


def test_creation_time_filesystem_rechecks_cached_content(tmp_path, monkeypatch):
    args, (path, *_) = _setup(tmp_path, "cte2")
    _create(path)
    monkeypatch.setattr(native_daily, "_VERIFY_CACHED_CONTENT", True)
    stamp = native_daily._stamp(path)
    monkeypatch.setattr(native_daily, "_stamp", lambda _: stamp)
    assert native_daily.sync(*args) == 1
    assert native_daily.sync(*args) == 1
    _create(path, b"other")
    assert path.stat().st_size == stamp[2]
    assert not native_daily.exports(*args)
    assert native_daily.sync(*args) == 0
