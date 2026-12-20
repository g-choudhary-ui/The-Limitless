import pytest
from pydantic import ValidationError

from app.core.config import Settings


VALID_DB_URL = "postgresql+psycopg2://postgres:password@localhost:5432/limitless"
VALID_JWT_SECRET = "a_very_secure_secret_key_123"


def test_valid_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valid required fields populate Settings with expected defaults."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    settings = Settings(
        _env_file=None,
        DATABASE_URL=VALID_DB_URL,
        JWT_SECRET_KEY=VALID_JWT_SECRET,
    )

    assert settings.APP_NAME == "Limitless AI 2.0"
    assert settings.ENVIRONMENT == "development"
    assert settings.DATABASE_URL == VALID_DB_URL
    assert settings.JWT_SECRET_KEY == VALID_JWT_SECRET
    assert settings.JWT_ALGORITHM == "HS256"
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 60


def test_missing_required_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing required env vars fail fast when .env loading is disabled."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///test.db",
        "postgresql_typo://u:p@localhost/db",
        "mysql://u:p@localhost/db",
    ],
)
def test_invalid_database_url_rejected(bad_url: str) -> None:
    """Non-PostgreSQL or malformed PostgreSQL URLs are rejected at startup."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL=bad_url,
            JWT_SECRET_KEY=VALID_JWT_SECRET,
        )


@pytest.mark.parametrize(
    "weak_secret",
    [
        "short",
        "123456789012345",  # 15 chars (below 16 minimum)
        "                ",  # 16 spaces -> stripped length is 0
    ],
)
def test_short_or_whitespace_jwt_secret_rejected(weak_secret: str) -> None:
    """Short or whitespace-only JWT secrets are rejected."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL=VALID_DB_URL,
            JWT_SECRET_KEY=weak_secret,
        )
