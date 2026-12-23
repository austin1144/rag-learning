"""Structure-aware chunking.

1. Split the Markdown at headings, remembering the heading path ("Page > Section > Subsection").
2. Inside a section, pack whole paragraphs / code blocks / tables up to the target size.
3. Only when a single block is larger than the maximum, cut it at sentence or line boundaries.
4. Prefix every chunk with its heading path, so a chunk read alone still says what it is about.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .config import CHUNK_MAX_CHARS, CHUNK_TARGET_CHARS

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
MIN_CHUNK_CHARS = 200
OVERLAP_MAX_CHARS = 300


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


def split_oversized(block: str, limit: int) -> list[str]:
    """Last resort for a block bigger than the limit: lines, then sentences, then a hard cut."""
    pieces = block.split("\n") if "\n" in block else _SENTENCE_END.split(block)
    out: list[str] = []
    cur = ""
    sep = "\n" if "\n" in block else " "
    for piece in pieces:
        while len(piece) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(piece[:limit])
            piece = piece[limit:]
        if cur and len(cur) + len(piece) + 1 > limit:
            out.append(cur)
            cur = piece
        else:
            cur = f"{cur}{sep}{piece}" if cur else piece
    if cur:
        out.append(cur)
    return out


def chunk_document(title: str, md: str, target: int = CHUNK_TARGET_CHARS, limit: int = CHUNK_MAX_CHARS) -> list[Chunk]:
    raw: list[tuple[str, str]] = []
    for path, body in split_sections(md):
        if path and path[0].strip().lower() == title.strip().lower():
            path = path[1:]  # the page's own H1 would only repeat the title
        heading = " > ".join([title, *path])
        blocks = [p for b in split_blocks(body) for p in (split_oversized(b, limit) if len(b) > limit else [b])]
        cur: list[str] = []
        size = 0
        for block in blocks:
            if cur and size + len(block) > target:
                raw.append((heading, "\n\n".join(cur)))
                # Overlap: repeat the previous closing paragraph when it is short, so a thought
                # that straddles the boundary is whole in at least one chunk.
                tail = cur[-1]
                cur = [tail] if len(tail) <= OVERLAP_MAX_CHARS and len(cur) > 1 else []
                size = sum(len(b) for b in cur)
            cur.append(block)
            size += len(block)
        if cur:
            raw.append((heading, "\n\n".join(cur)))

    # A tiny section (one line under a heading) retrieves badly on its own: fold it into its neighbour.
    merged: list[tuple[str, str]] = []
    carry = ""
    for heading, body in raw:
        if carry:
            body = f"{carry}\n\n{body}"
            carry = ""
        if len(body) < MIN_CHUNK_CHARS:
            label = heading.rsplit(" > ", 1)[-1]
            carry = body if label == title else f"{label}: {body}"
            continue
        merged.append((heading, body))
    if carry:
        if merged:
            merged[-1] = (merged[-1][0], f"{merged[-1][1]}\n\n{carry}")
        else:
            merged.append((title, carry))
    return [Chunk(ord=i, heading=h, body=b) for i, (h, b) in enumerate(merged)]
