"""Metadata for the isolated Windows preview of the Pumpkin Rust server."""

from urllib.parse import urlsplit

from omk.shared.profiles import (
    HardwareTier,
    PlatformRequirements,
    ServerProfile,
    SystemRequirements,
)

PUMPKIN = ServerProfile(
    id="pumpkin",
    name="Minecraft на Rust · Pumpkin",
    minecraft="26.3",
    pack_version="0.2.2",
    loader="vanilla",
    utilities_adapter="pumpkin",
    status="testing",
    description="Minecraft Java 26.3 на быстром сервере Pumpkin, написанном на Rust.",
    project_url="https://pumpkinmc.org/",
    version_url="https://github.com/Pumpkin-MC/Pumpkin/releases/tag/0.2.2%2B26.3-26.60",
    author="Pumpkin-MC",
    artwork="branding/pumpkin.png",
    memory_default_mb=4096,
    memory_recommended_mb=4096,
    requirements=SystemRequirements(
        state="preliminary",
        scope=(
            "Ориентиры Mojang для 1080p. Минимум рассчитан на 30 FPS "
            "с быстрой графикой, рекомендуемые требования на 60 FPS "
            "с красивой графикой. При встроенной графике нужно от 12 ГБ ОЗУ."
        ),
        platforms=PlatformRequirements(windows="10 и 11 · x64"),
        note="Лаунчер установит Java 25.",
        minimum=HardwareTier(
            cpu="Core i3-10100 / Ryzen 3 3100",
            ram_gb=8,
            graphics="Vulkan 1.3, от 2 ГБ видеопамяти",
            storage_gb=2,
        ),
        recommended=HardwareTier(
            cpu="Core i5-12400 / Ryzen 5 5600",
            ram_gb=16,
            graphics="RTX 2060 / RX 5600 XT / Arc A580, 6 ГБ",
            storage_gb=4,
        ),
    ),
)
VANILLA_MAIN = "net.minecraft.client.main.Main"
PREVIEW_MINIMUM = "0.3.12.dev1"


def check_preview(auth_url: str, api_url: str, port: int) -> None:
    """Keep the experimental deployment on a single loopback origin."""
    origin = urlsplit(api_url)
    if (
        auth_url.rstrip("/") != api_url.rstrip("/")
        or origin.scheme != "http"
        or origin.hostname != "localhost"
        or origin.username is not None
        or origin.password is not None
        or origin.path not in {"", "/"}
        or origin.query
        or origin.fragment
        or type(port) is not int
        or not 1024 <= port <= 65535
    ):
        raise ValueError(
            "Pumpkin preview requires a shared http://localhost API and auth origin"
        )
