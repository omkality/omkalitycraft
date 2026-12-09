import json
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class ServerStatusTarget(BaseModel):
    """Describe the host and port to probe for Java server-list status."""

    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.:-]+$")
    port: int = Field(default=25565, ge=1, le=65535, strict=True)


class Settings(BaseSettings):
    """CDN settings; authentication is delegated to Drasl."""

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    workers_num: int = Field(default=1, ge=1, le=32)
    api_requests_per_second: int = Field(default=128, ge=1, le=10000)
    client_reports_prune_interval_seconds: int = Field(default=3600, ge=60, le=86400)
    # Compose applies these limits; native launches only validate their syntax/range.
    omk_api_cpus: float = Field(default=1, ge=0.1, le=64)
    omk_api_memory_mib: int = Field(default=1024, ge=128, le=65536)
    omk_api_log_mib: int = Field(default=10, ge=1, le=1024)
    omk_api_log_files: int = Field(default=3, ge=1, le=30)
    content_root: str = "data/content"
    client_reports_root: str | None = None
    client_reports_auth_url: str | None = None
    server_status_state_dir: Path | None = None
    horizon_auth_origin: str | None = None
    server_status_cache_seconds: int = Field(default=15, ge=1, le=300)
    server_status_timeout_seconds: float = Field(default=2, ge=0.1, le=5)
    server_status_targets: Annotated[
        dict[
            Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")],
            ServerStatusTarget,
        ],
        NoDecode,
    ] = Field(default_factory=dict, max_length=8)

    @field_validator("server_status_targets", mode="before")
    @classmethod
    def parse_status_targets(cls, value: object) -> object:
        """Treat an omitted or empty Compose status target value as an empty map."""
        if not isinstance(value, str):
            return value
        if not value:
            return {}
        try:
            result: object = json.loads(value)
        except json.JSONDecodeError:
            raise ValueError("Invalid server status target JSON") from None
        return result

    @field_validator("api_host")
    @classmethod
    def valid_bind_address(cls, value: str) -> str:
        """Normalize the IP address used for the native API listener."""
        return str(ip_address(value))

    @field_validator("horizon_auth_origin")
    @classmethod
    def valid_horizon_origin(cls, origin: str | None) -> str | None:
        """Bind discovery to the configured Yggdrasil origin."""
        if not origin:
            return None
        url = urlsplit(origin)
        if (
            not url.hostname
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname == "127.0.0.1")
            )
        ):
            raise ValueError("Invalid Horizon authentication origin")
        return origin.rstrip("/")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )


settings = Settings()
