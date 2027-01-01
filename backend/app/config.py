from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything that differs between a laptop and the server comes from the environment."""

    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    app_env: Literal["development", "production"] = "development"
    database_url: str = "postgresql+psycopg://postgres:local@localhost:5432/golden_hour"
    city_url: str = "http://localhost:12027"
    city_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.tokens.bd/v1"
    llm_model: str = "claude-haiku-5-5"
    log_level: str = "INFO"
    git_commit: str = "unknown"

    @field_validator("database_url")
    @classmethod
    def use_psycopg(cls, url: str) -> str:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
