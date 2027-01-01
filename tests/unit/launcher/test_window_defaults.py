"""Migrate each instance once, then defer to the player's display choices."""

import hashlib
from dataclasses import replace

import pytest

from launcher.game import _size_window
from launcher.pack.client_defaults import prepare_client_defaults, use_work_area
from tests.fixtures.unit.launcher.client_defaults import setup


@pytest.mark.parametrize(
    "pack,mc",
    [
        ("dj2", "1.12.2"),
        ("cte2", "1.20.1"),
        ("pumpkin", "26.3"),
        ("horizon", "26.3"),
    ],
)
@pytest.mark.parametrize("platform", ["windows-x64", "linux-x64", "macos-arm64"])
@pytest.mark.parametrize("existing", [True, False])
def test_windowed_once_then_respect_f11(
    tmp_path, monkeypatch, pack, mc, platform, existing
):
    folder, release = setup(tmp_path)
    release = replace(
        release,
        pack_id=pack,
        minecraft=mc,
        platform=platform,
        launch={**release.launch, "server": "127.0.0.1:25565"},
    )
    path = folder / "options.txt"
    original = b"fullscreen:true\noverrideWidth:800\noverrideHeight:480\ncustom:test\n"
    if existing:
        path.write_bytes(original)
    monkeypatch.setattr(
        "launcher.game_window.window_arguments",
        lambda _release: ["--width", "1440", "--height", "875"],
    )
    prepare_client_defaults(release, folder)
    windowed = path.read_text()
    assert "fullscreen:false" in windowed.splitlines()
    assert use_work_area(release, folder)
    if existing:
        backup = f"{hashlib.sha256(original).hexdigest()}-options.txt"
        assert (folder / ".omk-defaults-backups" / backup).read_bytes() == original
        assert "custom:test" in windowed.splitlines()
    command = ["runtime"]
    assert _size_window(command, release, folder) == (pack != "cte2")
    if pack == "cte2":
        assert command[1:] == ["--earlywindow.maximized"]
    else:
        assert command[1:] == ["--width", "1440", "--height", "875"]
    personal = windowed.replace("fullscreen:false", "fullscreen:true")
    path.write_text(personal)
    prepare_client_defaults(replace(release, version="9.0.0"), folder)
    assert path.read_text() == personal
    assert not _size_window(command := ["runtime"], release, folder)
    assert command == ["runtime"]
    path.write_text(windowed)
    prepare_client_defaults(release, folder)
    assert use_work_area(release, folder)


def test_keep_explicit_sizes_after_migration(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="dj2")
    prepare_client_defaults(release, folder)
    assert not _size_window(["java", "--width", "800"], release, folder)
    for arg in ("--fullscreen=true", "--width=800", "--height=600"):
        assert not _size_window(["java", arg], release, folder)
    path = folder / "options.txt"
    personal = path.read_text() + "overrideWidth:1280\noverrideHeight:720\n"
    path.write_text(personal)
    prepare_client_defaults(release, folder)
    assert not use_work_area(release, folder)
    assert path.read_text() == personal


def test_unknown_pack_does_not_opt_in(tmp_path):
    folder, release = setup(tmp_path)
    prepare_client_defaults(release, folder)
    assert not (folder / ".omk-windowed-v1").exists()
    assert not use_work_area(release, folder)
