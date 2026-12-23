"""Structure-aware chunking.

1. Split the Markdown at headings, remembering the heading path ("Page > Section > Subsection").
2. Inside a section, pack whole paragraphs / code blocks / tables up to the target size.
3. Only when a single block is larger than the maximum, cut it at line or sentence boundaries.
4. Prefix every chunk with its heading path, so a chunk read alone still says what it is about.

Every size decision goes through a `measure` callable (text -> size). The indexer passes the
embedding model's token counter, so chunks fit the model's 512-token limit; the default is
`len` (characters), which keeps the chunker usable and testable without loading a model.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from .config import (
    CHUNK_MAX_CHARS,
    CHUNK_TARGET_CHARS,
    MIN_CHUNK_CHARS,
    OVERLAP_MAX_CHARS,
)

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

Measure = Callable[[str], int]


@dataclass
class Chunk:
    ord: int
    heading: str  # "Title > Section > Subsection"
    body: str

    @property
    def text(self) -> str:
        """What gets embedded and keyword-indexed: heading path + body."""
        return f"{self.heading}\n\n{self.body}" if self.heading else self.body

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def split_sections(md: str) -> list[tuple[list[str], str]]:
    """-> [(heading path, section body)]. Headings inside code fences are ignored."""
    sections: list[tuple[list[str], str]] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append(([h for _, h in path], body))
        buf.clear()

    for line in md.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, m.group(2).strip()))
        else:
            buf.append(line)
    flush()
    return sections


def split_blocks(body: str) -> list[str]:
    """Paragraph-level blocks; a fenced code block stays in one piece."""
    blocks: list[str] = []
    buf: list[str] = []
    in_fence = False
    for line in body.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if buf:
                blocks.append("\n".join(buf))
                buf = []
        else:
            buf.append(line)
    if buf:
        blocks.append("\n".join(buf))
    return blocks


def split_oversized(block: str, limit: int, measure: Measure) -> list[str]:
    """Last resort for a block larger than the limit: split into lines, else sentences, pack them,
    and hard-cut any single piece that is still too big."""
    pieces = block.split("\n") if "\n" in block else _SENTENCE_END.split(block)
    sep = "\n" if "\n" in block else " "
    out: list[str] = []
    cur = ""
    for piece in pieces:
        while measure(piece) > limit:
            # Estimate how many characters fit in `limit` tokens for this piece, then cut there.
            approx = max(1, int(len(piece) * limit / max(1, measure(piece))))
            if cur:
                out.append(cur)
                cur = ""
            out.append(piece[:approx])
            piece = piece[approx:]
        if cur and measure(f"{cur}{sep}{piece}") > limit:
            out.append(cur)
            cur = piece
        else:
            cur = f"{cur}{sep}{piece}" if cur else piece
    if cur:
        out.append(cur)
    return out


def _truncate_heading(heading: str, measure: Measure, heading_max: int | None) -> str:
    """Keep a heading path within a size budget: drop middle levels first (keep the page title and
    the deepest level), then hard-truncate the characters if still over."""
    if heading_max is None or measure(heading) <= heading_max:
        return heading
    parts = heading.split(" > ")
    while len(parts) > 2 and measure(" > ".join(parts)) > heading_max:
        del parts[1]
    heading = " > ".join(parts)
    while heading and measure(heading) > heading_max:
        heading = heading[: int(len(heading) * heading_max / max(1, measure(heading)))].rstrip()
    return heading


def chunk_document(
    title: str,
    md: str,
    measure: Measure = len,
    *,
    target: int = CHUNK_TARGET_CHARS,
    limit: int = CHUNK_MAX_CHARS,
    min_size: int = MIN_CHUNK_CHARS,
    overlap_max: int = OVERLAP_MAX_CHARS,
    heading_max: int | None = None,
) -> list[Chunk]:
    raw: list[tuple[str, str]] = []
    for path, body in split_sections(md):
        if path and path[0].strip().lower() == title.strip().lower():
            path = path[1:]  # the page's own H1 would only repeat the title
        heading = _truncate_heading(" > ".join([title, *path]), measure, heading_max)
        # The heading prefix is embedded with every chunk, so it counts against the token budget.
        head_size = measure(heading + "\n\n")
        body_target = max(min_size, target - head_size)
        body_limit = max(min_size, limit - head_size)
        blocks = [
            p
            for b in split_blocks(body)
            for p in (split_oversized(b, body_limit, measure) if measure(b) > body_limit else [b])
        ]
        cur: list[str] = []
        size = 0
        for block in blocks:
            if cur and size + measure(block) > body_target:
                raw.append((heading, "\n\n".join(cur)))
                # Overlap: repeat the previous closing paragraph when it is short, so a thought that
                # straddles the boundary is whole in at least one chunk.
                tail = cur[-1]
                cur = [tail] if measure(tail) <= overlap_max and len(cur) > 1 else []
                size = sum(measure(b) for b in cur)
            cur.append(block)
            size += measure(block)
        if cur:
            raw.append((heading, "\n\n".join(cur)))

    # A tiny section (one line under a heading) retrieves badly on its own: fold it into its
    # neighbour, unless doing so would push the neighbour over the limit.
    merged: list[tuple[str, str]] = []
    carry = ""
    for heading, body in raw:
        combined = f"{carry}\n\n{body}" if carry else body
        if carry and measure(heading + "\n\n" + combined) > limit:
            merged.append((heading, carry))  # merging would overflow: keep the small piece on its own
            combined = body
        carry = ""
        if measure(combined) < min_size:
            label = heading.rsplit(" > ", 1)[-1]
            carry = combined if label == title else f"{label}: {combined}"
            continue
        merged.append((heading, combined))
    if carry:
        if merged:
            merged[-1] = (merged[-1][0], f"{merged[-1][1]}\n\n{carry}")
        else:
            merged.append((title, carry))
    return [Chunk(ord=i, heading=h, body=b) for i, (h, b) in enumerate(merged)]
