"""Use Minecraft fullscreen on macOS only for the affected DJ2 addon."""

import hashlib
from dataclasses import replace

import pytest

from launcher.pack.client_defaults import prepare_client_defaults
from launcher.releases import Artifact, ReleaseError
from tests.fixtures.unit.launcher.client_defaults import setup

MOD = Artifact("mods/FullscreenWindowed-1.12-1.6.0-1.jar", "a" * 64, 1)
SPLASH = Artifact("config/splash.properties", "b" * 64, 1)


def _mac(release):
    return replace(release, pack_id="dj2", platform="macos-arm64", files=(MOD,))


@pytest.mark.parametrize("platform", ["macos-arm64", "macos-x64"])
def test_first_launch_uses_a_window_and_native_f11(tmp_path, platform):
    folder, release = setup(tmp_path)
    release = replace(_mac(release), platform=platform)
    prepare_client_defaults(release, folder)
    assert "fullscreen:false" in (folder / "options.txt").read_text().splitlines()
    cfg = folder / "config/fw.cfg"
    assert cfg.read_bytes() == b"general {\n    B:enableFullscreenWindowed=false\n}\n"
    old = cfg.stat().st_mtime_ns
    prepare_client_defaults(release, folder)
    assert cfg.stat().st_mtime_ns == old


@pytest.mark.parametrize("enabled", [b"false", b"true"])
def test_preserve_other_settings_and_fullscreen_preference(tmp_path, enabled):
    folder, release = setup(tmp_path)
    release = _mac(release)
    cfg = folder / "config/fw.cfg"
    cfg.parent.mkdir()
    (folder / ".omk-windowed-v1").write_bytes(b"1\n")
    original = (
        b"advanced {\r\n B:enableFullscreenWindowed=true\r\n}\r\n"
        b"general {\r\n    # old setting\r\n    B:enableFullscreenWindowed=true\r\n"
        b"    I:fullscreenMonitor=2\r\n    B:enableMaximumCompatibility=false\r\n}\r\n"
    )
    cfg.write_bytes(original)
    option = b"fullscreen:" + enabled
    (folder / "options.txt").write_bytes(option + b"\n")
    prepare_client_defaults(release, folder)
    assert cfg.read_bytes() == original.replace(
        b"    B:enableFullscreenWindowed=true", b"    B:enableFullscreenWindowed=false"
    )
    assert option in (folder / "options.txt").read_bytes().splitlines()
    digest = hashlib.sha256(original).hexdigest()
    assert (
        folder / f".omk-defaults-backups/{digest}-config/fw.cfg"
    ).read_bytes() == original
    before = cfg.stat().st_mtime_ns
    prepare_client_defaults(release, folder)
    assert cfg.stat().st_mtime_ns == before


@pytest.mark.parametrize(
    "changes",
    [
        {"platform": "windows-x64"},
        {"platform": "linux-x64"},
        {"pack_id": "other"},
        {"minecraft": "1.20.1"},
        {"files": ()},
    ],
)
def test_other_games_and_platforms_are_unchanged(tmp_path, changes):
    folder, release = setup(tmp_path)
    prepare_client_defaults(replace(_mac(release), **changes), folder)
    assert not (folder / "config/fw.cfg").exists()


@pytest.mark.parametrize(
    "data", [b"advanced {\n}\n", b"general {\n    I:fullscreenMonitor=3\n}\n"]
)
def test_missing_flag_keeps_existing_categories(tmp_path, data):
    folder, release = setup(tmp_path)
    cfg = folder / "config/fw.cfg"
    cfg.parent.mkdir()
    cfg.write_bytes(data)
    prepare_client_defaults(_mac(release), folder)
    result = cfg.read_bytes()
    assert result.count(b"general {") == 1
    assert b"B:enableFullscreenWindowed=false" in result
    assert all(line in result for line in data.splitlines())


def test_unterminated_section_does_not_overwrite_file(tmp_path):
    folder, release = setup(tmp_path)
    cfg = folder / "config/fw.cfg"
    cfg.parent.mkdir()
    cfg.write_bytes(b"general {\n")
    with pytest.raises(ReleaseError):
        prepare_client_defaults(_mac(release), folder)
    assert cfg.read_bytes() == b"general {\n"


@pytest.mark.parametrize("platform", ["macos-arm64", "windows-x64", "linux-x64"])
def test_splash_override_after_install_and_repair(tmp_path, platform):
    folder, release = setup(tmp_path)
    release = replace(_mac(release), platform=platform, files=(MOD, SPLASH))
    path = folder / SPLASH.path
    path.parent.mkdir()
    template = b"# enabled=true\r\nenabled=true\r\nshowMemory=true\r\n"
    expected = template
    if platform == "macos-arm64":
        expected = template.replace(b"\nenabled=true", b"\nenabled=false")
    for _ in range(2):
        path.write_bytes(template)
        prepare_client_defaults(release, folder)
        assert path.read_bytes() == expected
        stamp = path.stat().st_mtime_ns
        prepare_client_defaults(release, folder)
        assert path.stat().st_mtime_ns == stamp
    if platform == "macos-arm64":
        digest = hashlib.sha256(template).hexdigest()
        backup = folder / f".omk-defaults-backups/{digest}-{SPLASH.path}"
        assert backup.read_bytes() == template
