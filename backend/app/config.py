"""Deployment configuration. All paths/values come from env — nothing hardcoded.

Host install dir and music library are supplied at deploy time (plan §13, §30).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Paths (relative defaults so it runs out-of-box; overridden by env in Docker).
    app_data_path: Path = Field(default=Path("./app-data"))
    music_library_path: Path | None = Field(default=None)

    app_port: int = 8000
    app_timezone: str = "Europe/Berlin"

    # Bootstrap admin, created on first run if no users exist.
    admin_username: str = "admin"
    admin_password: str | None = None  # if None, a random one is generated and logged once

    # AI / processing defaults (stored now, consumed in later phases).
    ai_mode: str = "local_only"
    ai_auto_discovery: bool = True
    ai_cloud_enabled: bool = False
    scan_workers: int = 2
    fingerprint_workers: int = 2
    ai_workers: int = 1
    auto_apply_enabled: bool = False
    metadata_write_enabled: bool = False
    writer_url: str | None = None
    writer_token: str | None = None
    quarantine_path: Path | None = None

    # External music databases (plan §3, §9). Keys optional — providers degrade gracefully.
    app_contact: str = "self-hosted"  # used in the MusicBrainz User-Agent (required by their policy)
    acoustid_api_key: str | None = None

    # CORS origins for the frontend dev server.
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    @property
    def musicbrainz_user_agent(self) -> str:
        from app import __version__

        return f"MusicIntelligence/{__version__} ( {self.app_contact} )"

    @property
    def database_path(self) -> Path:
        return self.app_data_path / "database" / "app.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
