"""Publish the project Yggdrasil endpoints used by the Horizon profile."""

from litestar import get
from litestar.exceptions import NotFoundException

from api.settings.config import settings


@get("/launcher/horizon/discovery")
async def horizon_discovery() -> dict:
    """Return fixed origin routes for Horizon's join, verification and skin lookup."""
    origin = settings.horizon_auth_origin
    if origin is None:
        raise NotFoundException()
    session = origin + "/session/minecraft"
    return {
        "discovery": {
            "session": {
                "endpoints": {
                    "join": {"uri": session + "/join"},
                    "verify": {"uri": session + "/hasJoined"},
                },
            },
            "profiles": {
                "endpoints": {
                    "getTexture": {
                        "validUris": [
                            origin + "/textures/texture/{textureId}",
                            origin + "/authlib-injector/textures/texture/{textureId}",
                        ],
                    }
                }
            },
        }
    }
