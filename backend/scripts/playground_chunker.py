"""Visual inspection playground for structure-aware RAG chunking."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.chunker import chunk_pages
from app.rag.ingestion import extract_pages_from_text

SAMPLE_CS_NOTES = """# Binary Search Trees & Invariant Proofs

## Core Global Invariant
A Binary Search Tree is not validated by comparing a node only with its immediate left and right children. Every node in the left subtree must remain strictly smaller than every ancestor where the path turned left, and every node in the right subtree must remain strictly larger than every ancestor where the path turned right.

### Common Student Mistakes
- Checking only `node.left.val < node.val` misses sneaky violations deeper down the tree.
- Example: Root `20`, Left child `10`, Right child of `10` = `25`. Although `25 > 10`, `25` lives inside `20`'s left subtree!
- Always propagate explicit `(low, high)` bounds down recursive calls.

## Reference Validator Implementation
Here is the clean recursive solution that propagates interval bounds down every call frame:

```python
def is_bst(node, low=float("-inf"), high=float("inf")):
    if node is None:
        return True
    if not (low < node.val < high):
        return False
    return (
        is_bst(node.left, low, node.val)
        and is_bst(node.right, node.val, high)
    )
```

### Complexity Summary
Time complexity is O(n) because each node is visited once. Space complexity is O(h) for the call stack, where h is the height of the tree (O(log n) balanced, O(n) skewed).
"""


def main() -> None:
    pages = extract_pages_from_text(SAMPLE_CS_NOTES, filename="bst_notes.md")
    chunks = chunk_pages(
        pages,
        chunk_size=400,
        chunk_overlap=80,
        source_name="bst_notes.md",
    )

    print(f"Total chunks produced: {len(chunks)}\n")
    for ch in chunks:
        print(
            f"=== Chunk #{ch.chunk_index} | page={ch.page_number} | "
            f"chars={ch.char_count} | has_code={ch.has_code} | source={ch.source_name} ==="
        )
        print(ch.content)
        print()


if __name__ == "__main__":
    main()
