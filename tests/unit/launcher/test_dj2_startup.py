"""DJ2 startup recognition uses live, redacted client lines from one launch."""

from dataclasses import replace

import pytest

from launcher.pack.dj2_startup import STAGES, Dj2Startup, for_release
from launcher.releases import Artifact
from tests.fixtures.unit.launcher.game_runner import fixture

MOD = Artifact("mods/FullscreenWindowed-1.12-1.6.0-1.jar", "a" * 64, 1)
SPLASH = Artifact("config/splash.properties", "b" * 64, 1)
PREFIX = "[12:34:56.100] [Client thread/INFO] "


@pytest.mark.parametrize(
    "changes",
    [
        {"pack_id": "other"},
        {"minecraft": "1.20.1"},
        {"platform": "macos-x64"},
        {"platform": "windows-x64"},
        {"platform": "linux-x64"},
        {"files": (SPLASH,)},
        {"files": (MOD,)},
    ],
)
def test_tracker_only_replaces_disabled_forge_splash_on_apple_silicon(
    tmp_path, changes
):
    _, release, _ = fixture(tmp_path)
    mac = replace(release, pack_id="dj2", platform="macos-arm64", files=(MOD, SPLASH))
    assert isinstance(for_release(mac), Dj2Startup)
    assert for_release(replace(mac, **changes)) is None


def test_startup_progress_follows_the_client_without_timing_assumptions():
    startup = Dj2Startup()
    assert startup.stage == 0
    messages = [
        "[FML]: Forge Mod Loader has identified 259 mods to load",
        "[net.minecraft.client.resources.SimpleReloadableResourceManager]: Reloading ResourceManager: Default",
        "[FML]: Itemstack injection complete",
        "[net.minecraft.client.renderer.texture.TextureMap]: Created: 8192x8192 textures-atlas",
        "[Chisel]: Loading recipes...",
        "[AbyssalCraft]: Post-initializing integrations!",
        "[jei]: Starting JEI...",
        "[jei]: Building ingredient filter...",
        "[jei]: Starting JEI took 30.12 s",
        "[VintageFix]: Game launch took 254.564 seconds",
    ]
    assert len(messages) == len(STAGES)
    for step, message in enumerate(messages, 1):
        startup.observe(PREFIX + message + "\r\n")
        assert startup.stage == step


def test_repeated_or_missed_messages_do_not_reset_the_display():
    startup = Dj2Startup()
    startup.observe(PREFIX + "[jei]: Building ingredient filter...")
    step = startup.stage
    assert 0 < step < len(STAGES)
    startup.observe(PREFIX + "[jei]: Building ingredient filter...")
    startup.observe(PREFIX + "[FML]: Itemstack injection complete")
    assert startup.stage == step


def test_no_chat_audio_or_unrelated_fatal_log_can_dismiss_the_display():
    startup = Dj2Startup()
    for line in [
        "[12:34:56] [Sound Library Loader/INFO] [SoundManager]: Sound engine started",
        "[12:34:56] [Client thread/FATAL] [mousetweaks]: Mouse Tweaks has been initialized.",
        PREFIX
        + "[net.minecraft.client.Minecraft]: [CHAT] [VintageFix]: Game launch took 2 seconds",
        "[12:34:56] [Server thread/INFO] [jei]: Starting JEI...",
        PREFIX + "[Universal Tweaks]: The game loaded in approximately 254.564 seconds",
        "Unrelated output [redacted] [jei]: Starting JEI...",
    ]:
        startup.observe(line)
    assert startup.stage == 0


@pytest.mark.parametrize(
    "message",
    [
        PREFIX + "[VintageFix]: Game launch took 241.2 seconds",
        PREFIX + "[Ender's Modpack Tweaks]: Startup took: 4m 1s",
        PREFIX
        + "[net.minecraft.client.multiplayer.GuiConnecting]: Connecting to localhost, 25565",
        "[12:34:56] [Client thread/INFO]: Connecting to localhost, 25565",
        PREFIX + "[FML]: The game window is being closed by the player, exiting.",
        "[12:34:56] [Client thread/WARN] [FML]: Java has been asked to exit (code 0)",
        "[12:34:56] [Client thread/FATAL] [net.minecraft.client.Minecraft]: Reported exception thrown!",
    ],
)
def test_ending_without_every_milestone_is_final(message):
    startup = Dj2Startup()
    startup.observe(message)
    startup.observe(PREFIX + "[FML]: Itemstack injection complete")
    assert startup.stage == len(STAGES)
