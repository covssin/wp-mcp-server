"""Application configuration loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WP_MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8765
    db_path: Path = Path("./data/wp_mcp.db")

    encryption_key: str = ""
    bearer_token: str = ""
    admin_token: str = ""

    http_timeout: float = 20.0
    log_retention_days: int = 30


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
