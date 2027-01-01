import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from launcher.pack.client_defaults import prepare_client_defaults
from launcher.pack.client_policy import ClientDefaults
from launcher.releases import Release, ReleaseError
from scripts.release.apply_cte2_client_defaults import apply as apply_cte2_defaults
from tests.fixtures.unit.launcher.client_defaults import setup

OPTIONS = {
    "bobView": False,
    "gamma": 1.0,
    "autoJump": False,
    "guiScale": 2,
    "fov": 0.25,
}


def test_initial_game_options_work_without_other_defaults_and_preserve_changes(
    tmp_path,
):
    folder, release = setup(tmp_path)
    release.launch["client_defaults"] = {"initial_options": OPTIONS}
    prepare_client_defaults(release, folder)
    path = folder / "options.txt"
    initial = path.read_text(encoding="utf-8")
    for line in [
        "bobView:false",
        "gamma:1.0",
        "autoJump:false",
        "guiScale:2",
        "fov:0.25",
    ]:
        assert line + "\n" in initial
    personal = (
        initial.replace("bobView:false", "bobView:true")
        .replace("gamma:1.0", "gamma:0.5")
        .replace("autoJump:false", "autoJump:true")
        .replace("guiScale:2", "guiScale:3")
    )
    personal = personal.replace("fov:0.25", "fov:0.75")
    path.write_text(personal, encoding="utf-8")
    prepare_client_defaults(release, folder)
    prepare_client_defaults(release, folder)
    assert path.read_text(encoding="utf-8") == personal


def test_existing_options_are_preserved_while_missing_defaults_are_added(tmp_path):
    folder, release = setup(tmp_path)
    release.launch["client_defaults"] = {"initial_options": OPTIONS}
    path = folder / "options.txt"
    original = b"bobView:true\nguiScale:1\ncustomModSetting:personal\n"
    path.write_bytes(original)
    prepare_client_defaults(release, folder)
    actual = path.read_text(encoding="utf-8")
    assert "bobView:true\n" in actual and "guiScale:1\n" in actual
    assert "customModSetting:personal\n" in actual
    assert "autoJump:false\n" in actual and "gamma:1.0\n" in actual
    assert any(
        p.read_bytes() == original
        for p in (folder / ".omk-defaults-backups").glob("*options.txt")
    )


def test_cte2_migrates_previous_defaults_once_and_keeps_personal_audio(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="cte2", minecraft="1.20.1")
    path = folder / "options.txt"
    path.write_text(
        "darkMojangStudiosBackground:false\n"
        "skipMultiplayerWarning:false\n"
        "soundCategory_music:0.19\n"
        "soundCategory_ambient:1.0\n"
        "key_key.ftbquests.quests:key.keyboard.u\n"
        "key_key.ftbultimine:key.keyboard.grave.accent\n",
        encoding="utf-8",
    )
    prepare_client_defaults(release, folder)
    initial = path.read_text(encoding="utf-8")
    assert "darkMojangStudiosBackground:true\n" in initial
    assert "skipMultiplayerWarning:true\n" in initial
    assert "soundCategory_music:0.19\n" in initial
    assert "soundCategory_ambient:0.75\n" in initial
    assert "soundCategory_record:0.5\n" in initial
    assert "key_key.ftbquests.quests:key.keyboard.grave.accent\n" in initial
    assert "key_key.ftbultimine:key.keyboard.u\n" in initial
    personal = initial.replace(
        "soundCategory_ambient:0.75", "soundCategory_ambient:1.0"
    )
    path.write_text(personal, encoding="utf-8")
    prepare_client_defaults(release, folder)
    assert path.read_text(encoding="utf-8") == personal


def test_cte2_defaults_skip_the_warning_and_start_with_quiet_music(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="cte2", minecraft="1.20.1")
    release.launch["client_defaults"] = {"language": "ru_ru"}
    template = folder / "config/defaultoptions/options.txt"
    template.parent.mkdir(parents=True)
    template.write_text("version:3465\nautoJump:false\n", encoding="utf-8")
    prepare_client_defaults(release, folder)
    text = (folder / "options.txt").read_text(encoding="utf-8")
    for line in (
        "version:3465",
        "autoJump:false",
        "guiScale:3",
        "lang:ru_ru",
        "skipMultiplayerWarning:true",
        "darkMojangStudiosBackground:true",
        "soundCategory_music:0.3",
        "soundCategory_ambient:0.75",
        "soundCategory_record:0.5",
        "key_key.ftbquests.quests:key.keyboard.grave.accent",
    ):
        assert line + "\n" in text
    assert text.count("version:") == 1


@pytest.mark.parametrize("platform", ["macos-arm64", "windows-x64", "linux-x64"])
def test_cte2_uses_scale_three_over_old_template_only(tmp_path, platform):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="cte2", minecraft="1.20.1", platform=platform)
    template = folder / "config/defaultoptions/options.txt"
    template.parent.mkdir(parents=True)
    template.write_bytes(b"version:3465\nguiScale:2\nfullscreen:false\nfov:0.0\n")
    path = folder / "options.txt"
    prepare_client_defaults(release, folder)
    initial = path.read_text(encoding="utf-8")
    assert initial.count("guiScale:") == 1 and "guiScale:3\n" in initial
    assert "fullscreen:false\n" in initial and "fov:0.25\n" in initial
    assert "guiScale:2" in template.read_text(encoding="utf-8")
    for scale in ("0", "1", "2", "4"):
        personal = initial.replace("guiScale:3", f"guiScale:{scale}")
        path.write_text(personal, encoding="utf-8")
        prepare_client_defaults(release, folder)
        assert path.read_text(encoding="utf-8") == personal


def test_existing_cte2_scale_two_without_migration_record_is_personal(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="cte2", minecraft="1.20.1")
    path = folder / "options.txt"
    path.write_bytes(b"guiScale:2\n")
    prepare_client_defaults(release, folder)
    assert "guiScale:2\n" in path.read_text(encoding="utf-8")


def test_cte2_release_preparation_updates_both_scale_templates(tmp_path):
    defaults = tmp_path / "config/defaultoptions"
    defaults.mkdir(parents=True)
    (defaults.parent / "shouldersurfing-client.toml").write_text(
        'default_perspective = "THIRD_PERSON_BACK"\nremember_last_perspective = true\n'
    )
    (defaults / "keybindings.txt").write_text(
        "key_key.ftbquests.quests:key.keyboard.u\nkey_key.ftbultimine:key.keyboard.x\n"
    )
    (defaults / "options.txt").write_text(
        "version:3465\nlang:en_us\nfullscreen:false\nfov:0.0\nguiScale:2\n"
        "skipMultiplayerWarning:false\ndarkMojangStudiosBackground:false\n"
        "soundCategory_music:1\nsoundCategory_ambient:1\nsoundCategory_record:1\n"
    )
    (defaults / "options_defaults.txt").write_bytes(b"guiScale:2\r\n")
    apply_cte2_defaults(tmp_path)
    apply_cte2_defaults(tmp_path)
    for name in ("options.txt", "options_defaults.txt"):
        assert "guiScale:3" in (defaults / name).read_text().splitlines()


@pytest.mark.parametrize(
    "platform", ["macos-arm64", "macos-x64", "windows-x64", "linux-x64"]
)
def test_dj2_mac_defaults_keep_inventory_and_chat_unmodified(tmp_path, platform):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="dj2", platform=platform)
    prepare_client_defaults(release, folder)
    options = dict(
        line.split(":", 1)
        for line in (folder / "options.txt").read_text(encoding="utf-8").splitlines()
    )
    assert "maxFps" not in options and "enableVsync" not in options
    if not platform.startswith("macos-"):
        assert "renderDistance" not in options and "key_key.inventory" not in options
        assert not (folder / "knownkeys.txt").exists()
        return
    assert options["renderDistance"] == "6"
    assert options["fancyGraphics"] == options["entityShadows"] == "false"
    assert options["particles"] == "1"
    assert options["key_key.inventory"] == "18:NONE"
    assert options["key_key.chat"] == "20:NONE"
    assert options["key_key.open_wireless_crafting_terminal.desc"] == "18:CONTROL"
    assert options["key_key.open_wireless_terminal.desc"] == "34:CONTROL"
    assigned = [value for value in options.values() if value.endswith(":CONTROL")]
    assert len(assigned) == len(set(assigned)) == 9
    assert set(assigned).isdisjoint({"17:CONTROL", "20:CONTROL", "33:CONTROL"})
    known = (folder / "knownkeys.txt").read_text(encoding="utf-8").splitlines()
    assert set(known) == {
        key.removeprefix("key_") for key in options if key.startswith("key_")
    }


def test_mac_personal_graphics_and_keys_survive_repair(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="dj2", platform="macos-arm64")
    personal = (
        "renderDistance:12\nparticles:0\nmaxFps:140\nenableVsync:false\n"
        "key_key.inventory:23:NONE\nkey_key.open_wireless_terminal.desc:25:SHIFT\n"
    )
    path = folder / "options.txt"
    path.write_text(personal, encoding="utf-8")
    known = folder / "knownkeys.txt"
    known.write_bytes(b"key.journeymap\r\nkey.inventory")
    prepare_client_defaults(release, folder)
    first = path.read_text(encoding="utf-8")
    assert first.startswith(personal)
    prepare_client_defaults(release, folder)
    assert path.read_text(encoding="utf-8") == first
    seen = known.read_bytes().splitlines()
    assert seen[:2] == [b"key.journeymap", b"key.inventory"]
    assert len(seen) == len(set(seen))


def test_previous_mac_install_migrates_shipped_shortcuts_once(tmp_path):
    folder, release = setup(tmp_path)
    release = replace(release, pack_id="dj2", platform="macos-arm64")
    path = folder / "options.txt"
    original = (
        "key_key.inventory:18:NONE\nkey_key.chat:20:NONE\n"
        "key_key.open_wireless_crafting_terminal.desc:18:SHIFT\n"
        "key_key.open_wireless_terminal.desc:20:SHIFT\n"
        "key_key.open_wireless_pattern_terminal.desc:23:SHIFT\n"
        "key_key.open_wireless_fluid_terminal.desc:33:SHIFT\n"
        "key_custom.action:38:CONTROL\n"
    )
    path.write_text(original, encoding="utf-8")
    prepare_client_defaults(release, folder)
    migrated = path.read_text(encoding="utf-8")
    assert "key_key.inventory:18:NONE\n" in migrated
    assert "key_key.chat:20:NONE\n" in migrated
    assert "key_key.open_wireless_crafting_terminal.desc:18:CONTROL\n" in migrated
    assert "key_key.open_wireless_terminal.desc:34:CONTROL\n" in migrated
    assert "key_key.open_wireless_pattern_terminal.desc:23:SHIFT\n" in migrated
    assert "key_key.open_wireless_fluid_terminal.desc:33:SHIFT\n" in migrated
    assert "key_custom.action:38:CONTROL\n" in migrated
    restored = migrated.replace("18:CONTROL", "18:SHIFT")
    path.write_text(restored, encoding="utf-8")
    prepare_client_defaults(release, folder)
    assert path.read_text(encoding="utf-8") == restored


@pytest.mark.parametrize(
    "options",
    [
        [],
        {"fullscreen": True},
        {"bobView": 0},
        {"autoJump": "false"},
        {"gamma": True},
        {"gamma": float("nan")},
        {"gamma": float("inf")},
        {"gamma": 2},
        {"guiScale": True},
        {"guiScale": 2.0},
        {"guiScale": 4},
        {"guiScale\nfullscreen": 2},
        {"fov": 80},
        {"fov": True},
        {"fov": float("nan")},
    ],
)
def test_unreviewed_or_invalid_initial_options_are_rejected(options):
    with pytest.raises(ValueError):
        ClientDefaults.parse({"initial_options": options})


@pytest.mark.parametrize("minimum", [None, "0.3.0.dev12", "0.3.0.dev13"])
def test_signed_initial_options_require_a_capable_launcher(tmp_path, minimum):
    _, release = setup(tmp_path)
    payload = {
        "schema": 1 if minimum is None else 2,
        "pack_id": release.pack_id,
        "version": release.version,
        "minecraft": release.minecraft,
        "platform": release.platform,
        "loader": "forge",
        "launch": copy.deepcopy(release.launch),
        "files": [
            {"path": name, "sha256": "a" * 64, "size": 1}
            for name in [
                release.launch["java"],
                release.launch["agent"],
                *release.launch["classpath"],
            ]
        ],
    }
    payload["launch"]["client_defaults"] = {"initial_options": OPTIONS}
    if minimum is not None:
        payload["minimum_launcher_version"] = minimum
    if minimum != "0.3.0.dev13":
        with pytest.raises(ReleaseError):
            Release.parse(payload, {})
    else:
        parsed = Release.parse(payload, {})
        parsed.require_launcher("0.3.0.dev13")
        with pytest.raises(ReleaseError, match="обновление"):
            parsed.require_launcher("0.3.0.dev12")


def test_dj2_profile_has_reviewed_initial_game_options():
    profile = Path(__file__).resolve().parents[3] / "profiles/client-defaults/dj2.json"
    assert json.loads(profile.read_text(encoding="utf-8"))["initial_options"] == OPTIONS
