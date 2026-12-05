"""Interactive CLI playground for testing Gemini raw JSON vs. structured Pydantic output."""

from pathlib import Path
import sys
import time

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.core.exceptions import LLMServiceError
from app.llm.gemini_client import GeminiStructuredClient


class ConceptBreakdown(BaseModel):
    concept: str
    one_sentence_intuition: str
    common_mistake: str
    quick_check_question: str
    confidence_level: int = Field(..., ge=1, le=5)


def main() -> None:
    settings = get_settings()
    api_key = settings.GEMINI_API_KEY.strip()

    if not api_key:
        print("GEMINI_API_KEY is not set in backend/.env.")
        print("How to test with a real Gemini model:")
        print("  1. Create a free API key at https://aistudio.google.com/apikey")
        print("  2. Open backend/.env and set: GEMINI_API_KEY=your_key_here")
        print("  3. Re-run: .\\.venv\\Scripts\\python.exe scripts/playground_llm.py")
        return

    default_prompt = "Explain why checking only node.left < node fails to validate a Binary Search Tree."
    user_prompt = input(f"Enter a concept prompt (Enter for default):\n> ").strip() or default_prompt

    print("\n--- 1. Raw JSON Mode (response_mime_type='application/json') ---")
    raw_client = genai.Client(api_key=api_key)
    start = time.perf_counter()
    try:
        raw_resp = raw_client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=(
                f"Explain this concept simply and return JSON with keys "
                f"'intuition' and 'mistake': {user_prompt}"
            ),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.2,
            ),
        )
        raw_ms = int((time.perf_counter() - start) * 1000)
        raw_tokens = getattr(getattr(raw_resp, "usage_metadata", None), "total_token_count", None)
        print(f"Latency: {raw_ms} ms | Tokens: {raw_tokens}")
        print(f"Raw JSON:\n{raw_resp.text}")
    except errors.APIError as exc:
        print(f"Raw JSON call failed: {exc}")

    print("\n--- 2. Structured Schema Mode (GeminiStructuredClient + Pydantic) ---")
    try:
        structured_client = GeminiStructuredClient(settings=settings)
        result = structured_client.generate_structured(
            prompt=user_prompt,
            response_model=ConceptBreakdown,
            system_instruction="You are Limitless AI, an encouraging computer science tutor.",
            temperature=0.2,
        )
        print(f"Model: {result.model} | Latency: {result.latency_ms} ms | Tokens: {result.total_tokens}")
        print(f"Parsed Pydantic Output:\n{result.data.model_dump_json(indent=2)}")
    except LLMServiceError as exc:
        print(f"Structured generation failed: {exc}")


if __name__ == "__main__":
    main()
