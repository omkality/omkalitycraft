"""Initial LWJGL 2 bindings for the DJ2 2.23.4 DefaultOptions profile."""

from launcher.releases import Release

_TEMPLATE = "config/defaultoptions/keybindings.txt"
_TEMPLATE_SHA256 = "3e38410b1a0d4abe75e3036e2fcfa443a0ae5b22d8ecc2eff3dfac4a20dd4d99"

# Some mods use translated labels as identifiers. The inactive alias is
# discarded by GameSettings on save and must not be added again on repair.
_BINDINGS = {
    "key.betterquesting.quests": "41",  # Grave, immediately left of 1
    "oreexcavation.key.excavate": "37",  # K
    "oreexcavation.key.shape": "52",  # Period
    "key.simplybackpacks.backpackopen.desc": "46",  # C
    "Открыть продвинутый верстак": "40",  # Apostrophe
    "Open Exalted Crafter": "40",
    "Открыть инвентарь космического корабля": "78",  # Num +
    "Open Spaceship Inventory": "78",
    "Переключить пукание": "70",  # Scroll Lock
    "Toggle Farting": "70",
    "enderutilities.key.togglemode": "26",  # [
    "key.cofh.multimode": "27",  # ]
    "Change Caster Focus": "39",  # Semicolon, Mekanism keeps V
    "keybind.simplyjetpacks.gui": "76",  # Num 5
    "key.control": "54",  # Right Shift (Forge Multipart)
    "bqtweaker.key.pageback": "199",  # Home
    "key.toggle_focus.desc": "207",  # End
    "keybind.universaltweaks.clear_toasts": "14",  # Backspace in world
    "key.jeiutilities.pickBookmark": "32",  # D in GUI
    # Universal shortcuts conflict with bare E, T, F, R even with modifiers.
    "key.open_wireless_terminal.desc": "62",  # F4
    "key.open_wireless_crafting_terminal.desc": "64",  # F6
    "key.open_wireless_pattern_terminal.desc": "66",  # F8
    "key.open_wireless_fluid_terminal.desc": "68",  # F10
}


def initial_controls(release: Release) -> dict[str, str]:
    """Return options.txt entries only for the reviewed DJ2 binding template."""
    if (
        release.pack_id != "dj2"
        or release.minecraft != "1.12.2"
        or not any(
            item.path == _TEMPLATE and item.sha256 == _TEMPLATE_SHA256
            for item in release.files
        )
    ):
        return {}
    if release.platform.startswith("macos-"):
        # Forge maps CONTROL to Command here. J and K have universal actions.
        extra = {
            "key.integrateddynamics.logic_programmer_focus_search": "31:CONTROL",
            "key.integrateddynamics.logic_programmer_open_rename": "19:CONTROL",
        }
    else:
        # Keep the Ctrl shortcuts of JEI and Shift for sneaking/dismounting.
        extra = {
            "key.jeiutilities.displayRecipe": "42",
            "roots.keybinds.spell_library": "24:ALT",
        }
    return {"key_" + key: value for key, value in (_BINDINGS | extra).items()}
