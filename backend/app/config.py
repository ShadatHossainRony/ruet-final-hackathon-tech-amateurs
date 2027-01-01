from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.llm.models import MODELS


class Settings(BaseSettings):
    """Everything that differs between a laptop and the server comes from the environment."""

    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    app_env: Literal["development", "production"] = "development"
    database_url: str = "postgresql+psycopg://postgres:local@localhost:5432/golden_hour"
    city_url: str = "http://localhost:12027"
    city_key: SecretStr = SecretStr("")
    llm_api_key: SecretStr = SecretStr("")
    llm_base_url: str = "https://api.tokens.bd/v1"  # works like OpenAI's API
    llm_model: str = "claude-haiku-5-5"
    log_level: str = "INFO"
    git_commit: str = "unknown"

    @field_validator("database_url")
    @classmethod
    def use_psycopg(cls, url: str) -> str:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)

    @field_validator("llm_model")
    @classmethod
    def must_have_a_price(cls, model: str) -> str:
        if model not in MODELS:
            raise ValueError(f"add {model} and its price to app/llm/models.py")
        return model


@lru_cache
def get_settings() -> Settings:
    return Settings()
