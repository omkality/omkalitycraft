"""Metadata and fixed executable paths for the native Horizon profile."""

import re
from urllib.parse import urlsplit

from omk.shared.profiles import (
    HardwareTier,
    PlatformRequirements,
    ServerProfile,
    SystemRequirements,
)

HORIZON_MINIMUM = "0.3.14.dev1"
HORIZON_MACOS_MINIMUM = "0.3.23.dev1"
HORIZON_BINARIES = {
    "windows-x64": "horizon/horizon-client.exe",
    "linux-x64": "horizon/horizon-client",
    "macos-arm64": "horizon/horizon-client",
}
HORIZON = ServerProfile(
    id="horizon",
    name="Minecraft на Rust · Horizon",
    minecraft="26.3",
    pack_version="nightly-2026-12-06-11cd443",
    loader="horizon",
    utilities_adapter="horizon",
    status="testing",
    description="Клиент и сервер написаны на Rust. Подходит для слабых ПК.",
    project_url="https://playhorizon.dev/",
    version_url="https://gitlab.com/horizon-rust/horizon/-/commit/11cd4438f756aa5ed1fb90802dfde0cf7a9e38be",
    author="Horizon contributors",
    artwork="branding/horizon.png",
    requirements=SystemRequirements(
        state="preliminary",
        scope="Ориентир для 720p и 6 чанков.",
        platforms=PlatformRequirements(
            windows="10 и 11, x64", linux="x64", macos="Apple Silicon"
        ),
        note="Лаунчер установит Java 25 для первой подготовки ресурсов.",
        recommended=HardwareTier(
            cpu="Core i7-7500U / Apple Silicon",
            ram_gb=8,
            graphics="Vulkan, DirectX 12 или Metal",
            storage_gb=4,
        ),
    ),
)


def horizon_minimum(platform: str) -> str:
    """Return the first launcher with a native client for the selected platform."""
    return HORIZON_MACOS_MINIMUM if platform == "macos-arm64" else HORIZON_MINIMUM


def horizon_programs(platform: str) -> tuple[str, str, str]:
    """Return the signed paths of the client, resource preparer and bundled Java."""
    client = HORIZON_BINARIES[platform]
    preparer = client.replace("horizon-client", "horizon-prepare")
    java = "horizon/java/bin/java" + (".exe" if platform == "windows-x64" else "")
    return client, preparer, java


def horizon_address(value: str) -> str:
    """Validate the signed address accepted by Horizon's multiplayer entry point."""
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9.\[\]:-]{1,253}", value
    ):
        raise ValueError("Invalid Horizon address")
    address = urlsplit("//" + value)
    if address.hostname is None or address.port is None or address.port == 0:
        raise ValueError("Expected Horizon host and port")
    return value
