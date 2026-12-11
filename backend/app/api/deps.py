from functools import lru_cache
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import TokenValidationError, decode_access_token
from app.db.session import get_db
from app.llm.base import StructuredLLMClient
from app.llm.gemini_client import GeminiStructuredClient
from app.models.user import User
from app.rag.embeddings import EmbeddingProvider, SentenceTransformerEmbedder
from app.rag.pipeline import UserVectorIndexManager

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT and resolve the active User strictly from token subject."""
    auth_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise auth_error

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
    except (TokenValidationError, KeyError, ValueError, TypeError):
        raise auth_error

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise auth_error

    return user


def get_optional_llm_client(
    settings: Settings = Depends(get_settings),
) -> StructuredLLMClient | None:
    """Return a configured GeminiStructuredClient or None when GEMINI_API_KEY is unset."""
    if not settings.GEMINI_API_KEY.strip():
        return None
    return GeminiStructuredClient(settings=settings)


@lru_cache
def get_rag_embedder() -> EmbeddingProvider:
    """Return a singleton SentenceTransformerEmbedder cached per worker process."""
    return SentenceTransformerEmbedder()


@lru_cache
def get_vector_manager() -> UserVectorIndexManager:
    """Return a singleton per-user FAISS index manager cached per worker process."""
    return UserVectorIndexManager()
