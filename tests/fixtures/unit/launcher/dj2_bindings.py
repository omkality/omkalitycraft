"""Active controls observed at the first DJ2 2.23.4-omk.25 menu on 0.3.30.

Only action IDs, contexts and codes. Treat caster focus conservatively as
universal and building gadgets as in-game. No player files or unbound rows.
"""

from dataclasses import replace
from pathlib import Path

from launcher.releases import Artifact
from tests.fixtures.unit.launcher.client_defaults import setup

TEMPLATE = Artifact(
    "config/defaultoptions/keybindings.txt",
    "3e38410b1a0d4abe75e3036e2fcfa443a0ae5b22d8ecc2eff3dfac4a20dd4d99",
    10550,
)
IN_GAME = {
    "key.attack": "-100",
    "key.forward": "17",
    "key.left": "30",
    "key.back": "31",
    "key.right": "32",
    "key.jump": "57",
    "key.sneak": "42",
    "key.sprint": "29",
    "key.chat": "20",
    "key.playerlist": "15",
    "key.command": "53",
    "key.togglePerspective": "63",
    "key.swapHands": "33",
    "key.ftbutilities.trash": "211",
    "key.moreoverlays.lightoverlay.desc": "65",
    "key.moreoverlays.chunkbounds.desc": "67",
    "key.draconicevolution.placeItem": "11",
    "key.draconicevolution.toolConfig": "71",
    "key.settings_menu": "49",
    "key.undo": "22",
    "waila.keybind.wailaconfig": "82",
    "waila.keybind.wailadisplay": "79",
    "waila.keybind.liquid": "80",
    "waila.keybind.recipe": "81",
    "waila.keybind.usage": "75",
    "key.plustic_fruit_salad.desc": "12:CONTROL",
    "key.plustic_mots.desc": "13:CONTROL",
    "key.porterNextDestination": "209",
    "key.porterPrevDestination": "201",
    "keybind.universaltweaks.clear_toasts": "11:CONTROL",
    "keybind.universaltweaks.dismount": "42",
    "key.journeymap.minimap_preset": "43",
    "key.journeymap.create_waypoint": "51",
}
UNIVERSAL = {
    "key.use": "-99",
    "key.drop": "16",
    "key.inventory": "18",
    "key.pickItem": "-98",
    "key.screenshot": "60",
    "key.fullscreen": "87",
    "key.advancements": "38",
    "key.hotbar.1": "2",
    "key.hotbar.2": "3",
    "key.hotbar.3": "4",
    "key.hotbar.4": "5",
    "key.hotbar.5": "6",
    "key.hotbar.6": "7",
    "key.hotbar.7": "8",
    "key.hotbar.8": "9",
    "key.hotbar.9": "10",
    "Change Caster Focus": "47",
    "roots.keybinds.spell_library": "24:CONTROL",
    "quark.keybind.chestMerge": "45",
    "quark.keybind.chestExtract": "44",
    "key.betterquesting.quests": "37",
    "enderutilities.key.togglemode": "47",
    "Галактическая карта": "50",
    "Открыть инвентарь космического корабля": "33",
    "Переключить режим Очков с сенсорами": "88",
    "oreexcavation.key.excavate": "41",
    "oreexcavation.key.shape": "45",
    "AutoRun": "69",
    "key.cofh.multimode": "47",
    "key.toggle_focus.desc": "15",
    "key.open_wireless_terminal.desc": "34:CONTROL",
    "key.open_wireless_crafting_terminal.desc": "18:CONTROL",
    "key.open_wireless_pattern_terminal.desc": "19:CONTROL",
    "key.open_wireless_fluid_terminal.desc": "38:CONTROL",
    "bbw.key.mode": "48",
    "bqtweaker.key.pageback": "14",
    "mekanism.key.mode": "47",
    "Переключить пукание": "25",
    "Открыть продвинутый верстак": "46",
    "invtweaks.key.sort": "74",
    "keybind.simplyjetpacks.gui": "44",
    "keybind.simplyjetpacks.hover": "35",
    "key.simplybackpacks.backpackopen.desc": "46",
    "key.journeymap.zoom_in": "73",
    "key.journeymap.zoom_out": "72",
    "key.journeymap.map_toggle_alt": "36",
    "key.control": "29",
    "Profile GUI": "210",
    "enderio.keybind.inventory": "23",
    "enderio.keybind.glidertoggle": "34",
    "enderio.keybind.nightvision": "25",
    "enderio.keybind.yetawrenchmode": "21",
}
GUI = {
    "key.xu2.searchforitems": "20",
    "keybind.hammercorerenderstack": "77",
    "key.jei.focusSearch": "33:CONTROL",
    "key.jei.showRecipe": "19",
    "key.jei.showUses": "22",
    "key.jei.recipeBack": "14",
    "key.jei.previousPage": "201",
    "key.jei.nextPage": "209",
    "key.jei.bookmark": "30",
    "key.integrateddynamics.logic_programmer_focus_search": "36:CONTROL",
    "key.integrateddynamics.logic_programmer_open_rename": "37:CONTROL",
    "key.jeiutilities.displayRecipe": "29",
    "key.jeiutilities.pickBookmark": "-98",
    "key.jeiutilities.transferRecipe": "17:CONTROL",
    "key.jeiutilities.transferRecipeMax": "20:CONTROL",
    "key.journeymap.fullscreen.north": "200",
    "key.journeymap.fullscreen.south": "208",
    "key.journeymap.fullscreen.east": "205",
    "key.journeymap.fullscreen.west": "203",
}

# Before Mac-specific overrides, Windows and Linux share these template values.
OTHER = {
    "roots.keybinds.spell_library": "24:SHIFT",
    "key.open_wireless_terminal.desc": "20:SHIFT",
    "key.open_wireless_crafting_terminal.desc": "18:SHIFT",
    "key.open_wireless_pattern_terminal.desc": "19:SHIFT",
    "key.open_wireless_fluid_terminal.desc": "33:SHIFT",
    "key.integrateddynamics.logic_programmer_focus_search": "33:ALT",
    "key.integrateddynamics.logic_programmer_open_rename": "19:ALT",
    "key.plustic_fruit_salad.desc": "12:ALT",
    "key.plustic_mots.desc": "13:ALT",
}


def dj2_profile(tmp_path: Path, platform: str):
    """Use the pre-0.3.31 signed defaults, including the old K assignment."""
    folder, release = setup(tmp_path)
    release.launch["client_defaults"]["initial_keybindings"] = {
        "key.betterquesting.quests": 37,
        "Переключить режим Очков с сенсорами": 88,
        "Toggle Sensor Goggles Mode": 88,
    }
    return folder, replace(release, pack_id="dj2", platform=platform, files=(TEMPLATE,))
