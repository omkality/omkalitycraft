"""Recognize startup milestones when DJ2 runs without Forge's loading screen."""

import re

from launcher.pack.client_defaults import disables_forge_splash
from launcher.releases import Release

_CLIENT = re.compile(
    r"^\[[^\]\r\n]{1,48}\] \[Client thread/(?:INFO|WARN|ERROR|FATAL)\]:? "
)
_MILESTONES = (
    ("[FML]: Forge Mod Loader has identified ", "Загружаем моды"),
    (
        "[net.minecraft.client.resources.SimpleReloadableResourceManager]: Reloading ResourceManager:",
        "Загружаем ресурсы",
    ),
    ("[FML]: Itemstack injection complete", "Готовим текстуры"),
    ("[net.minecraft.client.renderer.texture.TextureMap]: Created:", "Собираем модели"),
    ("[Chisel]: Loading recipes...", "Загружаем рецепты"),
    ("[AbyssalCraft]: Post-initializing integrations!", "Связываем моды"),
    ("[jei]: Starting JEI...", "Запускаем JEI"),
    ("[jei]: Building ingredient filter...", "Готовим поиск"),
    ("[jei]: Starting JEI took ", "Открываем меню"),
)
STAGES: tuple[str, ...] = ("Запускаем игру", *(label for _, label in _MILESTONES))

# Universal Tweaks logs completion while the client is still clearing the window.
# Mouse Tweaks logs FATAL on successful startup. Match explicit exit messages only.
_FINISHED = (
    "[Ender's Modpack Tweaks]: Startup took:",
    "[VintageFix]: Game launch took ",
    "[net.minecraft.client.multiplayer.GuiConnecting]: Connecting to ",
    "Connecting to ",
    "[net.minecraft.client.Minecraft]: Stopping!",
    "[net.minecraft.client.Minecraft]: Reported exception thrown!",
    "[net.minecraft.client.Minecraft]: Unreported exception thrown!",
    "[FML]: The game window is being closed by the player, exiting.",
    "[FML]: Java has been asked to exit ",
)


class Dj2Startup:
    """Track one launch from the diagnostics reader without retaining game output."""

    def __init__(self) -> None:
        self._stage = 0

    @property
    def stage(self) -> int:
        """Return the index into STAGES, or len(STAGES) to dismiss the display."""
        return self._stage

    def observe(self, line: str) -> None:
        """Advance on recognized client messages, skipping missed or repeated steps."""
        if self._stage == len(STAGES):
            return
        prefix = _CLIENT.match(line)
        if not prefix:
            return
        if line.startswith(_FINISHED, prefix.end()):
            self._stage = len(STAGES)
            return
        for index in range(self._stage, len(_MILESTONES)):
            if line.startswith(_MILESTONES[index][0], prefix.end()):
                self._stage = index + 1
                return


def for_release(release: Release) -> Dj2Startup | None:
    """Create a tracker only for the affected Apple Silicon installation."""
    if release.platform == "macos-arm64" and disables_forge_splash(release):
        return Dj2Startup()
    return None
