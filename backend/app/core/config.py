from functools import lru_cache
from pathlib import Path
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Required (no defaults -> app fails on startup if missing)
    DATABASE_URL: str
    JWT_SECRET_KEY: str

    # Optional / Defaulted
    APP_NAME: str = "Limitless AI 2.0"
    ENVIRONMENT: str = "development"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    LLM_RETRY_BASE_SECONDS: float = Field(default=0.5, gt=0.0)
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0)
    SQLALCHEMY_ECHO: bool = False
    LIMITLESS_MCP_USER_ID: str = ""
    LIMITLESS_MCP_USER_EMAIL: str = ""

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("postgresql://", "postgresql+psycopg2://")):
            raise ValueError(
                "DATABASE_URL must start with 'postgresql://' or 'postgresql+psycopg2://'"
            )
        return cleaned

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        if len(value.strip()) < 16:
            raise ValueError(
                "JWT_SECRET_KEY must be at least 16 characters long"
            )
        return value

   
@lru_cache
def get_settings() -> Settings:
    return Settings()