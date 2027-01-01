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
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.tokens.bd/v1"
    openai_backup_api_key: SecretStr = SecretStr("")
    llm_model: str = "openai/gpt-5.6-luna"
    llm_strong_model: str = "openai/gpt-6.3-astra"  # only for cases where we are unsure
    llm_backup_model: str = "claude-haiku-5-5"  # when one of the others is down
    log_level: str = "INFO"
    git_commit: str = "unknown"

    @field_validator("database_url")
    @classmethod
    def use_psycopg(cls, url: str) -> str:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)

    @field_validator("llm_model", "llm_strong_model", "llm_backup_model")
    @classmethod
    def must_have_a_price(cls, model: str) -> str:
        if model not in MODELS:
            raise ValueError(f"add {model} and its price to app/llm/models.py")
        return model


@lru_cache
def get_settings() -> Settings:
    return Settings()
