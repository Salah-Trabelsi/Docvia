"""Environment configuration for the standalone AI service."""

from pathlib import Path

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Docvia AI"
    environment: str = "development"

    # Required environment variables
    backend_api_base_url: HttpUrl
    frontend_origin: HttpUrl

    # Optional configuration with defaults
    connect_timeout_seconds: float = Field(default=5, gt=0, le=60)
    read_timeout_seconds: float = Field(default=15, gt=0, le=120)
    openai_api_key: SecretStr | None = None
    openai_model: str = Field(default="gpt-4.1-mini", min_length=1)
    openai_temperature: float = Field(default=0, ge=0, le=2)
    chat_service_token: SecretStr | None = None

    @field_validator("backend_api_base_url", "frontend_origin")
    @classmethod
    def validate_service_url(cls, value: HttpUrl) -> HttpUrl:
        if value.username or value.password or value.query or value.fragment:
            raise ValueError(
                "Service URLs must not contain credentials, queries or fragments."
            )
        return value

    @field_validator("frontend_origin")
    @classmethod
    def validate_origin(cls, value: HttpUrl) -> HttpUrl:
        if value.path not in (None, "/"):
            raise ValueError("Frontend origin must not contain a path.")
        return value

    model_config = SettingsConfigDict(
        env_prefix="DOCVIA_AI_",
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
