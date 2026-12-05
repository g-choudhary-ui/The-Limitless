from types import SimpleNamespace
from typing import Any

from google.genai import errors
from pydantic import BaseModel
import pytest

from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError, LLMServiceError
from app.llm.gemini_client import GeminiStructuredClient


class ConceptSummary(BaseModel):
    topic: str
    key_rule: str
    confidence: int


def _make_settings(
    *,
    api_key: str = "test-gemini-key-123456",
    max_retries: int = 2,
    retry_base: float = 0.5,
) -> Settings:
    return Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://postgres:password@localhost:5432/limitless",
        JWT_SECRET_KEY="a_very_secure_secret_key_123",
        GEMINI_API_KEY=api_key,
        GEMINI_MODEL="gemini-2.5-flash",
        LLM_MAX_RETRIES=max_retries,
        LLM_RETRY_BASE_SECONDS=retry_base,
        LLM_TIMEOUT_SECONDS=10.0,
    )


class _StubModels:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _fake_response(text: str, total_tokens: int | None = 142) -> Any:
    usage = SimpleNamespace(total_token_count=total_tokens) if total_tokens is not None else None
    return SimpleNamespace(text=text, usage_metadata=usage)


def test_missing_api_key_fails_fast() -> None:
    """Constructing GeminiStructuredClient without GEMINI_API_KEY raises LLMConfigurationError."""
    settings = _make_settings(api_key="   ")
    with pytest.raises(LLMConfigurationError):
        GeminiStructuredClient(settings=settings)


def test_happy_path_returns_structured_result_and_metrics() -> None:
    """Valid JSON response is parsed via Pydantic and returns model, latency, and token metrics."""
    stub_models = _StubModels(
        [
            _fake_response(
                '{"topic": "BST", "key_rule": "Left < ancestor bounds < Right", "confidence": 95}',
                total_tokens=210,
            )
        ]
    )
    stub_client = SimpleNamespace(models=stub_models)
    sleeps: list[float] = []

    llm = GeminiStructuredClient(
        settings=_make_settings(),
        client=stub_client,
        sleep_fn=sleeps.append,
    )
    result = llm.generate_structured(
        prompt="Explain BST invariant.",
        response_model=ConceptSummary,
        system_instruction="Be concise.",
        temperature=0.1,
        max_output_tokens=256,
    )

    assert result.data == ConceptSummary(
        topic="BST",
        key_rule="Left < ancestor bounds < Right",
        confidence=95,
    )
    assert result.model == "gemini-2.5-flash"
    assert result.latency_ms >= 0
    assert result.total_tokens == 210
    assert sleeps == []

    call_cfg = stub_models.calls[0]["config"]
    assert call_cfg.response_mime_type == "application/json"
    assert call_cfg.response_schema is ConceptSummary
    assert call_cfg.system_instruction == "Be concise."
    assert call_cfg.temperature == 0.1
    assert call_cfg.max_output_tokens == 256


def test_retries_transient_validation_error_with_exponential_backoff() -> None:
    """Malformed JSON/schema outputs retry up to max_retries with exponential backoff."""
    stub_models = _StubModels(
        [
            _fake_response("not valid json"),
            _fake_response('{"topic": "BST"}'),  # missing required fields -> ValidationError
            _fake_response('{"topic": "BST", "key_rule": "Propagate bounds", "confidence": 90}', 155),
        ]
    )
    sleeps: list[float] = []

    llm = GeminiStructuredClient(
        settings=_make_settings(max_retries=2, retry_base=0.5),
        client=SimpleNamespace(models=stub_models),
        sleep_fn=sleeps.append,
    )
    result = llm.generate_structured(prompt="Explain BST", response_model=ConceptSummary)

    assert result.data.topic == "BST"
    assert result.total_tokens == 155
    assert len(stub_models.calls) == 3
    assert sleeps == [0.5, 1.0]


def test_retries_429_rate_limit_and_raises_after_exhaustion() -> None:
    """Transient 429 rate-limit errors retry with backoff and raise LLMServiceError when exhausted."""
    rate_limit_err = errors.APIError(429, {"error": {"message": "Quota exceeded"}})
    stub_models = _StubModels([rate_limit_err, rate_limit_err, rate_limit_err])
    sleeps: list[float] = []

    llm = GeminiStructuredClient(
        settings=_make_settings(max_retries=2, retry_base=0.5),
        client=SimpleNamespace(models=stub_models),
        sleep_fn=sleeps.append,
    )

    with pytest.raises(LLMServiceError):
        llm.generate_structured(prompt="Explain BST", response_model=ConceptSummary)

    assert len(stub_models.calls) == 3
    assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize("status_code", [401, 403])
def test_permanent_auth_error_does_not_retry(status_code: int) -> None:
    """Permanent 401/403 authentication errors fail immediately without sleeping or retrying."""
    auth_err = errors.APIError(status_code, {"error": {"message": "API key not valid"}})
    stub_models = _StubModels([auth_err, _fake_response('{"topic":"X","key_rule":"Y","confidence":1}')])
    sleeps: list[float] = []

    llm = GeminiStructuredClient(
        settings=_make_settings(max_retries=2, retry_base=0.5),
        client=SimpleNamespace(models=stub_models),
        sleep_fn=sleeps.append,
    )

    with pytest.raises(LLMConfigurationError):
        llm.generate_structured(prompt="Explain BST", response_model=ConceptSummary)

    assert len(stub_models.calls) == 1
    assert sleeps == []
