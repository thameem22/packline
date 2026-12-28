from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Every field can be set as ``PACKLINE_<NAME>``."""

    model_config = SettingsConfigDict(env_prefix="PACKLINE_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    database_url: str
    max_package_bytes: int = 50 * 1024 * 1024
    max_unpacked_bytes: int = 250 * 1024 * 1024
