import re

from app.rag.schemas import PageText, TextChunk


def _validate_chunk_params(chunk_size: int, chunk_overlap: int) -> None:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than 0.")
    if chunk_overlap < 0:
        raise ValueError("chunk_overlap must be >= 0.")
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be strictly less than chunk_size.")


def _split_prose_and_code_blocks(text: str) -> list[tuple[bool, str]]:
    """Split text into ordered (is_code, block_text) segments keeping fenced code atomic."""
    segments: list[tuple[bool, str]] = []
    prose_lines: list[str] = []
    code_lines: list[str] = []
    in_code = False

    for line in text.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            if not in_code:
                prose_block = "\n".join(prose_lines).strip()
                if prose_block:
                    segments.append((False, prose_block))
                prose_lines = []
                code_lines = [line]
                in_code = True
            else:
                code_lines.append(line)
                code_block = "\n".join(code_lines).strip()
                if code_block:
                    segments.append((True, code_block))
                code_lines = []
                in_code = False
        elif in_code:
            code_lines.append(line)
        else:
            prose_lines.append(line)

    if in_code and code_lines:
        # Unclosed fence: still close cleanly so code stays grouped.
        code_lines.append("```")
        segments.append((True, "\n".join(code_lines).strip()))
    elif prose_lines:
        prose_block = "\n".join(prose_lines).strip()
        if prose_block:
            segments.append((False, prose_block))

    return segments


def _split_oversized_code_block(code_block: str, chunk_size: int) -> list[str]:
    """Split an oversized fenced code block along logical boundaries and re-wrap fences."""
    if len(code_block) <= chunk_size:
        return [code_block]

    lines = code_block.split("\n")
    opening_fence = lines[0] if lines[0].lstrip().startswith("```") else "```"
    closing_fence = "```"
    if len(lines) >= 2 and lines[-1].strip() == "```":
        inner_lines = lines[1:-1]
    else:
        inner_lines = lines[1:]

    fence_overhead = len(opening_fence) + 1 + 1 + len(closing_fence)
    inner_budget = max(20, chunk_size - fence_overhead)

    # First expand any single line exceeding inner_budget into sub-lines.
    normalized_lines: list[str] = []
    for line in inner_lines:
        if len(line) <= inner_budget:
            normalized_lines.append(line)
        else:
            for idx in range(0, len(line), inner_budget):
                normalized_lines.append(line[idx : idx + inner_budget])

    wrapped_chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in normalized_lines:
        added_len = len(line) if not current_lines else len(line) + 1
        if current_lines and current_len + added_len > inner_budget:
            body = "\n".join(current_lines).strip("\n")
            if body:
                wrapped_chunks.append(f"{opening_fence}\n{body}\n{closing_fence}")
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        body = "\n".join(current_lines).strip("\n")
        if body:
            wrapped_chunks.append(f"{opening_fence}\n{body}\n{closing_fence}")

    return wrapped_chunks


def _split_by_separator(text: str, sep: str) -> list[str]:
    if sep in ("\n## ", "\n### "):
        heading_marker = sep.lstrip("\n")
        parts = re.split(rf"(?=\n{re.escape(heading_marker)})", text)
        return [p.strip() for p in parts if p.strip()]
    if sep == ". ":
        parts = re.split(r"(?<=\.)\s+", text)
        return [p.strip() for p in parts if p.strip()]
    if sep == "":
        return [ch for ch in text]
    return [p.strip() for p in text.split(sep) if p.strip()]


PROSE_SEPARATORS: tuple[str, ...] = (
    "\n## ",
    "\n### ",
    "\n\n",
    "\n",
    ". ",
    " ",
    "",
)


def _recursive_split_prose(text: str, chunk_size: int, sep_index: int = 0) -> list[str]:
    """Recursively break prose into atomic segments each <= chunk_size."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    if sep_index >= len(PROSE_SEPARATORS):
        return [cleaned[i : i + chunk_size] for i in range(0, len(cleaned), chunk_size)]

    sep = PROSE_SEPARATORS[sep_index]
    if sep == "":
        return [cleaned[i : i + chunk_size] for i in range(0, len(cleaned), chunk_size)]

    parts = _split_by_separator(cleaned, sep)
    if len(parts) <= 1:
        return _recursive_split_prose(cleaned, chunk_size, sep_index + 1)

    pieces: list[str] = []
    for part in parts:
        if len(part) <= chunk_size:
            pieces.append(part)
        else:
            pieces.extend(_recursive_split_prose(part, chunk_size, sep_index + 1))
    return pieces


def _extract_overlap_tail(chunk: str, max_overlap: int) -> str:
    if max_overlap <= 0 or not chunk:
        return ""
    if len(chunk) <= max_overlap:
        return chunk

    tail = chunk[-max_overlap:]
    # Snap forward to a word/line boundary when possible so overlap reads cleanly.
    first_space = tail.find(" ")
    first_newline = tail.find("\n")
    boundaries = [idx for idx in (first_space, first_newline) if idx != -1]
    if boundaries:
        snap = min(boundaries) + 1
        if snap < len(tail):
            tail = tail[snap:]
    return tail.strip()


def _merge_prose_pieces_with_overlap(
    pieces: list[str],
    chunk_size: int,
    chunk_overlap: int,
) -> list[str]:
    """Merge atomic prose pieces up to chunk_size while carrying bounded overlap."""
    if not pieces:
        return []

    chunks: list[str] = []
    current = ""

    for piece in pieces:
        if not current:
            current = piece
            continue

        candidate = f"{current}\n{piece}"
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            chunks.append(current)
            avail = chunk_size - len(piece) - 1
            overlap_budget = min(chunk_overlap, avail)
            overlap = _extract_overlap_tail(current, overlap_budget) if overlap_budget >= 20 else ""
            if overlap and len(overlap) + 1 + len(piece) <= chunk_size:
                current = f"{overlap}\n{piece}"
            else:
                current = piece

    if current:
        chunks.append(current)

    return chunks


def chunk_text(
    text: str,
    *,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
    page_number: int = 1,
    source_name: str | None = None,
    start_index: int = 0,
) -> list[TextChunk]:
    """Split text into structure-aware chunks keeping fenced code blocks intact."""
    _validate_chunk_params(chunk_size, chunk_overlap)
    if not text or not text.strip():
        return []

    segments = _split_prose_and_code_blocks(text)
    raw_chunks: list[str] = []

    for is_code, segment_text in segments:
        if is_code:
            raw_chunks.extend(_split_oversized_code_block(segment_text, chunk_size))
        else:
            pieces = _recursive_split_prose(segment_text, chunk_size)
            raw_chunks.extend(
                _merge_prose_pieces_with_overlap(pieces, chunk_size, chunk_overlap)
            )

    result: list[TextChunk] = []
    for offset, content in enumerate(raw_chunks):
        result.append(
            TextChunk(
                chunk_index=start_index + offset,
                page_number=page_number,
                content=content,
                char_count=len(content),
                has_code="```" in content,
                source_name=source_name,
            )
        )
    return result


def chunk_pages(
    pages: list[PageText],
    *,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
    source_name: str | None = None,
) -> list[TextChunk]:
    """Chunk an ordered list of PageText entries with sequential document-wide indices."""
    _validate_chunk_params(chunk_size, chunk_overlap)

    all_chunks: list[TextChunk] = []
    next_index = 0
    for page in pages:
        page_chunks = chunk_text(
            page.text,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            page_number=page.page_number,
            source_name=source_name,
            start_index=next_index,
        )
        all_chunks.extend(page_chunks)
        next_index += len(page_chunks)
    return all_chunks
