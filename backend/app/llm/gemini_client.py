from collections.abc import Callable
import json
import logging
import time
from typing import Any, TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings
from app.core.exceptions import LLMConfigurationError, LLMServiceError
from app.llm.base import StructuredGenerationResult

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def _is_permanent_auth_error(exc: Exception) -> bool:
    """Detect missing/invalid API key or permission errors that should not retry."""
    code = getattr(exc, "code", None)
    if code in (401, 403):
        return True

    message = str(exc).lower()
    auth_markers = (
        "api_key_invalid",
        "api key not valid",
        "invalid api key",
        "unauthorized",
        "permission_denied",
        "permission denied",
    )
    return any(marker in message for marker in auth_markers)


def _is_retryable_error(exc: Exception) -> bool:
    """Return True for transient network/429/5xx failures or malformed LLM output."""
    if isinstance(exc, (ValidationError, json.JSONDecodeError, ValueError, TimeoutError, ConnectionError)):
        return True

    if isinstance(exc, errors.ServerError):
        return True

    code = getattr(exc, "code", None)
    if isinstance(exc, errors.APIError):
        return code == 429 or (code is not None and code >= 500)

    # Covers httpx/socket transient timeouts or connection errors wrapped by SDK
    exc_name = type(exc).__name__.lower()
    return any(tok in exc_name for tok in ("timeout", "connect", "network", "remoteprotocol"))


class GeminiStructuredClient:
    """Typed Gemini client enforcing Pydantic JSON schemas, retries, and latency metrics."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        self._sleep = sleep_fn

        if client is not None:
            self._client = client
            return

        api_key = self.settings.GEMINI_API_KEY.strip()
        if not api_key:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is not configured. Add a valid key to backend/.env."
            )

        timeout_ms = max(1, int(self.settings.LLM_TIMEOUT_SECONDS * 1000))
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    def generate_structured(
        self,
        *,
        prompt: str,
        response_model: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
    ) -> StructuredGenerationResult[T]:
        max_retries = self.settings.LLM_MAX_RETRIES
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=response_model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

        for attempt in range(max_retries + 1):
            start = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=self.settings.GEMINI_MODEL,
                    contents=prompt,
                    config=config,
                )
                raw_text = getattr(response, "text", None)
                if not raw_text or not str(raw_text).strip():
                    raise ValueError("Gemini returned an empty response body.")

                parsed = response_model.model_validate_json(raw_text)
                latency_ms = int((time.perf_counter() - start) * 1000)

                usage = getattr(response, "usage_metadata", None)
                total_tokens = getattr(usage, "total_token_count", None) if usage else None

                return StructuredGenerationResult(
                    data=parsed,
                    model=self.settings.GEMINI_MODEL,
                    latency_ms=latency_ms,
                    total_tokens=total_tokens,
                )
            except Exception as exc:
                if _is_permanent_auth_error(exc):
                    raise LLMConfigurationError(
                        f"Gemini authentication failed: {exc}"
                    ) from exc

                if not _is_retryable_error(exc):
                    raise LLMServiceError(
                        f"Gemini request failed with non-retryable error: {exc}"
                    ) from exc

                if attempt < max_retries:
                    delay = self.settings.LLM_RETRY_BASE_SECONDS * (2**attempt)
                    logger.warning(
                        "Gemini structured call attempt %d/%d failed (%s); retrying in %.2fs",
                        attempt + 1,
                        max_retries + 1,
                        exc,
                        delay,
                    )
                    self._sleep(delay)
                else:
                    raise LLMServiceError(
                        f"Gemini structured generation failed after {max_retries + 1} attempts: {exc}"
                    ) from exc

        raise LLMServiceError("Unexpected retry loop exit in GeminiStructuredClient.")
