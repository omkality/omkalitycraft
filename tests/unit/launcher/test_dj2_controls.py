import json
from dataclasses import replace
from itertools import combinations
from pathlib import Path

import pytest

from launcher.pack.client_defaults import prepare_client_defaults
from launcher.pack.dj2_controls import initial_controls
from tests.fixtures.unit.launcher.dj2_bindings import (
    GUI,
    IN_GAME,
    OTHER,
    TEMPLATE,
    UNIVERSAL,
    dj2_profile,
)

PLATFORMS = ["windows-x64", "linux-x64", "macos-arm64"]


def _controls(folder):
    lines = (folder / "options.txt").read_text(encoding="utf-8").splitlines()
    return dict(line[4:].split(":", 1) for line in lines if line.startswith("key_"))


def _conflicts(keys, mac):
    # Forge compares the active contexts as well as key codes and modifiers.
    modifiers = {
        "SHIFT": {42, 54},
        "CONTROL": {219, 220} if mac else {29, 157},
        "ALT": {56, 184},
        "NONE": set(),
    }
    for a, b in combinations(keys, 2):
        if (a in IN_GAME and b in GUI) or (b in IN_GAME and a in GUI):
            continue
        if {a, b} == {"key.sneak", "keybind.universaltweaks.dismount"}:
            continue  # Universal Tweaks excludes this specific pair.
        x, _, mx = keys[a].partition(":")
        y, _, my = keys[b].partition(":")
        mx, my = mx or "NONE", my or "NONE"
        if (
            int(x) in modifiers[my]
            or int(y) in modifiers[mx]
            or (
                x == y
                and (mx == my or ("NONE" in (mx, my) and not (a in GUI and b in GUI)))
            )
        ):
            yield a, b


@pytest.mark.parametrize("platform", PLATFORMS)
def test_all_active_dj2_bindings_on_first_start_and_repair(tmp_path, platform):
    folder, release = dj2_profile(tmp_path, platform)
    mac = platform.startswith("macos-")
    keys = GUI | IN_GAME | UNIVERSAL
    if not mac:
        keys.update(OTHER)
    assert len(keys) == 104
    assert len(list(_conflicts(keys, mac))) == (24 if mac else 43)
    prepare_client_defaults(release, folder)
    actual = _controls(folder)
    assert actual["key.betterquesting.quests"] == "41"
    assert actual["oreexcavation.key.excavate"] == "37"
    assert actual["key.simplybackpacks.backpackopen.desc"] == "46"
    assert (
        actual["Открыть продвинутый верстак"] == actual["Open Exalted Crafter"] == "40"
    )
    for lang in ("ru", "en"):
        aliases = {
            "Открыть продвинутый верстак": "Open Exalted Crafter",
            "Переключить пукание": "Toggle Farting",
            "Открыть инвентарь космического корабля": "Open Spaceship Inventory",
            "Переключить режим Очков с сенсорами": "Toggle Sensor Goggles Mode",
        }
        active = keys.copy()
        for key in keys:
            name = aliases.get(key, key) if lang == "en" else key
            if name in actual:
                active[key] = actual[name]
        assert all(v.split(":")[0] != "0" for v in active.values())
        assert not list(_conflicts(active, mac))
    known = (folder / "knownkeys.txt").read_text(encoding="utf-8").splitlines()
    assert set(known) == actual.keys()
    prepare_client_defaults(release, folder)
    assert actual == _controls(folder)
    assert known == (folder / "knownkeys.txt").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("platform", PLATFORMS)
def test_personal_layout_wins_even_without_markers(tmp_path, platform):
    folder, release = dj2_profile(tmp_path, platform)
    personal = {
        "key.betterquesting.quests": "0",
        "key.control": "46",
        "key.open_wireless_terminal.desc": "20:SHIFT",
        "Открыть продвинутый верстак": "0:NONE",
        "key.simplybackpacks.backpackopen.desc": "32:ALT",
        "my.other.binding": "41",
        "key.jei.bookmark": "0",
    }
    path = folder / "options.txt"
    path.write_text(
        "".join(f"key_{k}:{v}\n" for k, v in personal.items()), encoding="utf-8"
    )
    (folder / "knownkeys.txt").write_bytes(b"my.other.binding")
    for _ in range(2):
        prepare_client_defaults(release, folder)
        assert _controls(folder) == personal
        assert (
            set((folder / "knownkeys.txt").read_text(encoding="utf-8").splitlines())
            == personal.keys()
        )
    path.unlink()
    prepare_client_defaults(release, folder)
    assert _controls(folder)["key.betterquesting.quests"] == "41"


def test_signed_preset_and_template_scope(tmp_path):
    _, release = dj2_profile(tmp_path, "linux-x64")
    defaults = json.loads(Path("profiles/client-defaults/dj2.json").read_bytes())[
        "initial_keybindings"
    ]
    layout = initial_controls(release)
    for name in ("key.betterquesting.quests", "oreexcavation.key.excavate"):
        assert layout["key_" + name] == str(defaults[name])
    assert not initial_controls(replace(release, pack_id="other"))
    assert not initial_controls(replace(release, minecraft="1.20.1"))
    assert not initial_controls(
        replace(release, files=(replace(TEMPLATE, sha256="b" * 64),))
    )
