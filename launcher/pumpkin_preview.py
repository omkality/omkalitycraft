"""Metadata for the isolated Windows preview of the Pumpkin Rust server."""

from urllib.parse import urlsplit

from omk.shared.profiles import ServerProfile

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
