"""Turn whatever a site returns (HTML, Markdown, Wikipedia plain text) into clean Markdown."""
from __future__ import annotations

import hashlib
import re

import trafilatura

_WIKI_HEADING = re.compile(r"^(=+)\s*(.+?)\s*=+\s*$")
_WIKI_DROP = {"see also", "references", "external links", "further reading", "notes", "citations", "sources", "bibliography"}
_FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\u00a0", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def html_to_markdown(html: str) -> tuple[str | None, str]:
    """Strip navigation, footers and scripts; keep headings, lists, tables and code."""
    body = trafilatura.extract(
        html, output_format="markdown", include_links=False, include_tables=True, include_comments=False
    )
    meta = trafilatura.extract_metadata(html)
    return (meta.title if meta else None), normalize(body or "")


def clean_markdown(md: str) -> tuple[str | None, str]:
    md = normalize(_FRONT_MATTER.sub("", md))
    # Only trust an H1 on the first line: a later "# ..." is often a comment inside a code block.
    m = re.match(r"#\s+(.+)", md)
    return (m.group(1).strip() if m else None), md


def title_from_url(url: str) -> str:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"[-_]+", " ", slug).strip().capitalize() or url


def wiki_extract_to_markdown(text: str) -> str:
    """The MediaWiki `extracts` API marks sections as `== Title ==`; convert them to Markdown headings."""
    out: list[str] = []
    skip_level: int | None = None
    for line in text.split("\n"):
        m = _WIKI_HEADING.match(line)
        if m:
            level = len(m.group(1))
            if skip_level is not None and level > skip_level:
                continue
            skip_level = level if m.group(2).lower() in _WIKI_DROP else None
            if skip_level is None:
                out.append(f"\n{'#' * level} {m.group(2)}\n")
        elif skip_level is None:
            out.append(line)
    return normalize("\n".join(out))
