import re

import pymupdf

from app.core.exceptions import InvalidSubmissionError
from app.rag.schemas import PageText

HYPHEN_WRAP_PATTERN = re.compile(r"([A-Za-z])-\n([A-Za-z])")
MULTI_NEWLINE_PATTERN = re.compile(r"\n{3,}")


def clean_extracted_text(raw_text: str) -> str:
    """Normalize line endings, unwrap PDF word hyphenation, and preserve structure."""
    if not raw_text:
        return ""

    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\x00", "")

    # Strip trailing whitespace per line without damaging leading code indentation.
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)

    # Rejoin PDF soft line-wrap hyphenation (e.g., "algo-\nrithm" -> "algorithm").
    text = HYPHEN_WRAP_PATTERN.sub(r"\1\2", text)

    # Collapse 3+ consecutive newlines into a clean paragraph separator.
    text = MULTI_NEWLINE_PATTERN.sub("\n\n", text)
    return text.strip()


def extract_pages_from_pdf_bytes(
    pdf_bytes: bytes,
    filename: str = "document.pdf",
) -> list[PageText]:
    """Extract cleaned, 1-indexed non-blank pages from in-memory PDF bytes."""
    if not pdf_bytes:
        raise InvalidSubmissionError(f"Uploaded PDF '{filename}' is empty.")

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise InvalidSubmissionError(
            f"Could not parse PDF '{filename}': {exc}"
        ) from exc

    pages: list[PageText] = []
    try:
        for page_num in range(1, len(doc) + 1):
            raw_page = doc[page_num - 1].get_text("text")
            cleaned = clean_extracted_text(raw_page)
            if cleaned:
                pages.append(PageText(page_number=page_num, text=cleaned))
    finally:
        doc.close()

    if not pages:
        raise InvalidSubmissionError(
            f"PDF '{filename}' contains no extractable text (it may be empty or scanned images)."
        )

    return pages


def extract_pages_from_text(
    text: str,
    filename: str = "notes.md",
) -> list[PageText]:
    """Clean Markdown or plain text input into a single PageText entry."""
    cleaned = clean_extracted_text(text)
    if not cleaned:
        raise InvalidSubmissionError(f"Document '{filename}' contains no readable text.")
    return [PageText(page_number=1, text=cleaned)]
