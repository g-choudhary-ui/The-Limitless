import pymupdf
import pytest

from app.core.exceptions import InvalidSubmissionError
from app.rag.chunker import chunk_pages, chunk_text
from app.rag.ingestion import clean_extracted_text, extract_pages_from_pdf_bytes, extract_pages_from_text


@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap"),
    [
        (0, 0),
        (-10, 0),
        (100, -1),
        (100, 100),
        (100, 150),
    ],
)
def test_chunk_parameter_guards(chunk_size: int, chunk_overlap: int) -> None:
    """Invalid chunk_size or chunk_overlap combinations fail fast with ValueError."""
    with pytest.raises(ValueError):
        chunk_text("Some sample prose.", chunk_size=chunk_size, chunk_overlap=chunk_overlap)


def test_fenced_code_block_stays_atomic() -> None:
    """A fenced Python function surrounded by prose remains unbroken inside a single chunk."""
    code_fn = (
        "```python\n"
        "def is_bst(node, low=float('-inf'), high=float('inf')):\n"
        "    if node is None:\n"
        "        return True\n"
        "    if not (low < node.val < high):\n"
        "        return False\n"
        "    left_ok = is_bst(node.left, low, node.val)\n"
        "    right_ok = is_bst(node.right, node.val, high)\n"
        "    # Both subtrees must satisfy inherited bounds\n"
        "    # Never rely solely on immediate child checks\n"
        "    return left_ok and right_ok\n"
        "```"
    )
    doc = (
        "Binary Search Trees require global bounds propagated from every ancestor.\n\n"
        f"{code_fn}\n\n"
        "Time complexity is linear in the number of nodes."
    )

    chunks = chunk_text(doc, chunk_size=450, chunk_overlap=60, source_name="bst.md")

    code_chunks = [c for c in chunks if c.has_code]
    assert len(code_chunks) == 1
    assert code_chunks[0].content == code_fn
    assert code_chunks[0].char_count == len(code_fn)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_oversized_code_block_splits_and_rewraps_fences() -> None:
    """A code block exceeding chunk_size splits cleanly and re-wraps ``` fences on every piece."""
    lines = ["```python"] + [f"val_{i} = {i} * 2  # keep step clear" for i in range(18)] + ["```"]
    oversized = "\n".join(lines)

    chunks = chunk_text(oversized, chunk_size=220, chunk_overlap=40)

    assert len(chunks) > 1
    for ch in chunks:
        assert ch.has_code is True
        assert ch.content.startswith("```python\n")
        assert ch.content.endswith("\n```")
        assert len(ch.content) <= 220


def test_prose_overlap_continuity_and_bounds() -> None:
    """Multi-paragraph prose respects chunk_size and preserves trailing-to-leading overlap."""
    paragraphs = [
        "First paragraph explains why local parent-child tree comparisons fail on deep subtrees. "
        "Every left descendant must stay strictly smaller than every left-turn ancestor above it.",
        "Second paragraph introduces interval propagation using explicit low and high bounds. "
        "Whenever recursion branches left, the upper bound tightens to the current node value.",
        "Third paragraph covers recursion base cases and termination guarantees for empty nodes. "
        "Returning True at null leaves keeps the base step clean and avoids null dereference.",
    ]
    prose = "\n\n".join(paragraphs)

    chunks = chunk_text(prose, chunk_size=260, chunk_overlap=60)

    assert len(chunks) >= 3
    for ch in chunks:
        assert ch.has_code is False
        assert len(ch.content) <= 260
        assert ch.char_count == len(ch.content)

    # Adjacent chunks share trailing overlap words from the preceding chunk
    for prev_chunk, next_chunk in zip(chunks, chunks[1:]):
        prev_words = set(prev_chunk.content[-80:].split())
        next_words = set(next_chunk.content[:80].split())
        assert prev_words & next_words, "Expected overlapping boundary words between adjacent prose chunks"


def test_pdf_bytes_extraction_and_error_handling() -> None:
    """In-memory PDF extraction keeps 1-based page numbers, skips blank pages, and rejects bad PDFs."""
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Page one introduces algo-\nrithm analysis and BST bounds.")
    doc.new_page()  # Page 2 intentionally blank
    p3 = doc.new_page()
    p3.insert_text((72, 72), "Page three covers dynamic programming memoization.")
    pdf_bytes = doc.tobytes()
    doc.close()

    pages = extract_pages_from_pdf_bytes(pdf_bytes, filename="study_notes.pdf")
    assert [p.page_number for p in pages] == [1, 3]
    assert "algorithm analysis" in pages[0].text
    assert "memoization" in pages[1].text

    chunks = chunk_pages(pages, chunk_size=300, chunk_overlap=50, source_name="study_notes.pdf")
    assert [c.chunk_index for c in chunks] == [0, 1]
    assert [c.page_number for c in chunks] == [1, 3]
    assert all(c.source_name == "study_notes.pdf" for c in chunks)

    # Empty, corrupted, and blank/image-only PDFs raise InvalidSubmissionError
    with pytest.raises(InvalidSubmissionError):
        extract_pages_from_pdf_bytes(b"", filename="empty.pdf")

    with pytest.raises(InvalidSubmissionError):
        extract_pages_from_pdf_bytes(b"not a pdf stream", filename="broken.pdf")

    blank_doc = pymupdf.open()
    blank_doc.new_page()
    blank_bytes = blank_doc.tobytes()
    blank_doc.close()
    with pytest.raises(InvalidSubmissionError):
        extract_pages_from_pdf_bytes(blank_bytes, filename="scanned_empty.pdf")


def test_text_cleaning_and_markdown_extraction() -> None:
    """clean_extracted_text normalizes line endings & hyphenation while keeping indentation."""
    raw = "Line one algo-\r\nrithm  \r\n\r\n\r\n\r\n    indented_code = True   \n"
    cleaned = clean_extracted_text(raw)
    assert cleaned == "Line one algorithm\n\n    indented_code = True"

    pages = extract_pages_from_text("# Title\n\nSome content", filename="notes.md")
    assert len(pages) == 1 and pages[0].page_number == 1

    with pytest.raises(InvalidSubmissionError):
        extract_pages_from_text("   \n\n\t  ", filename="blank.md")
