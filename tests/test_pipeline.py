"""Offline tests: a fake crawler and a fake embedder exercise chunking and every incremental path."""
from __future__ import annotations

import hashlib

import numpy as np

from rag_kb.chunking import chunk_document
from rag_kb.config import build_keyword_re
from rag_kb.crawlers import DocRef, FetchResult
from rag_kb.indexer import index_source
from rag_kb.parsing import wiki_extract_to_markdown
from rag_kb.retrieval import Retriever
from rag_kb.store import Store

PARA = "Retrieval-augmented generation combines a retriever with a generator so answers can cite sources. " * 4


class FakeEmbedder:
    model_name = "fake"

    def __init__(self):
        self.embedded = 0

    def _vec(self, text: str) -> np.ndarray:
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], "little")
        v = np.random.default_rng(seed).normal(size=8).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_documents(self, texts):
        self.embedded += len(texts)
        return np.array([self._vec(t) for t in texts], dtype=np.float32).reshape(len(texts), -1)

    def embed_query(self, text):
        return self._vec(text)

    def count_tokens(self, text):  # char-based stand-in, so chunk boundaries stay deterministic
        return len(text)


class FakeCrawler:
    name = "fake"

    def __init__(self, pages: dict[str, tuple[str | None, str]]):
        self.pages = pages  # url -> (version hint, markdown)
        self.fetched: list[str] = []
        self.discovery_error = False

    def discover(self):
        if self.discovery_error:
            raise RuntimeError("sitemap down")
        return [DocRef(url=u, title=u, version_hint=hint) for u, (hint, _) in self.pages.items()]

    def fetch(self, ref, etag=None, last_modified=None):
        self.fetched.append(ref.url)
        return FetchResult("ok", title=ref.url, text=self.pages[ref.url][1])


def doc(*sections: str) -> str:
    return "\n\n".join(f"## Section {i}\n\n{s}" for i, s in enumerate(sections))


def test_keyword_regex_matches_whole_words_only():
    kw = build_keyword_re(["rag", "vector database"])
    assert kw.search("building-agentic-rag-with-llamaindex")
    assert kw.search("Vector-Database basics")
    assert not kw.search("storage-and-leverage")


def test_chunks_keep_heading_path_and_code_blocks_whole():
    code = "```python\n" + "\n".join(f"line_{i} = {i}" for i in range(40)) + "\n```"
    chunks = chunk_document("Page", f"# Page\n\nIntro. {PARA}\n\n## Setup\n\n{PARA}\n\n### Code\n\n{PARA}\n\n{code}\n")
    assert chunks[0].heading == "Page"
    assert any(c.heading == "Page > Setup > Code" for c in chunks)
    assert sum(c.body.count("```") for c in chunks) == 2 and all(c.body.count("```") in (0, 2) for c in chunks)
    assert all(len(c.body) <= 1800 * 2 for c in chunks)


def test_chunking_respects_a_token_measure_and_caps_headings():
    words = lambda s: len(s.split())  # a stand-in "token" counter: one token per whitespace word
    md = "# Page\n\n" + doc(*[PARA + f" item{i}" for i in range(6)])
    chunks = chunk_document(
        "Page", md, words, target=40, limit=60, min_size=5, overlap_max=10, heading_max=4
    )
    assert chunks, "expected at least one chunk"
    # Every chunk's full text (heading + body) stays within the measured limit.
    assert all(words(c.text) <= 60 for c in chunks)
    # Long heading paths are truncated to the heading budget.
    deep = chunk_document(
        "Title", "# Title\n\n## A\n\n### B\n\n#### C\n\n" + PARA, words,
        target=40, limit=60, min_size=5, overlap_max=10, heading_max=3,
    )
    assert all(words(c.heading) <= 3 for c in deep)


def test_wikipedia_extract_drops_reference_sections():
    md = wiki_extract_to_markdown("Lead.\n\n== History ==\nOld.\n\n== References ==\n[1] x\n\n=== Sub ===\ny\n\n== Uses ==\nNew.")
    assert "## History" in md and "## Uses" in md and "[1] x" not in md and "Sub" not in md


def test_incremental_indexing_paths():
    store, emb = Store(":memory:"), FakeEmbedder()
    crawler = FakeCrawler({"a": ("v1", doc(PARA + "alpha", PARA + "beta", PARA + "gamma")), "b": (None, doc(PARA + "delta"))})

    first = index_source(crawler, store, emb, log=lambda _: None)
    assert first.new == 2 and first.chunks_embedded == 4

    # Nothing changed: "a" is skipped by its version hint without a fetch, "b" by its content hash.
    crawler.fetched.clear()
    emb.embedded = 0
    second = index_source(crawler, store, emb, log=lambda _: None)
    assert (second.unchanged_hint, second.unchanged_content, second.new, second.updated) == (1, 1, 0, 0)
    assert crawler.fetched == ["b"] and emb.embedded == 0

    # One section of "a" edited: only that chunk is embedded again, the other two vectors are reused.
    crawler.pages["a"] = ("v2", doc(PARA + "alpha", PARA + "beta EDITED", PARA + "gamma"))
    third = index_source(crawler, store, emb, log=lambda _: None)
    assert third.updated == 1 and third.chunks_embedded == 1 and third.chunks_reused == 2

    # Keyword index follows the update, and the retriever sees it without a restart.
    retriever = Retriever(store, emb)
    assert [h.url for h in retriever.search("EDITED", mode="keyword")] == ["a"]

    # A page that disappears is deleted on the second run it is missing, not the first.
    del crawler.pages["b"]
    assert index_source(crawler, store, emb, log=lambda _: None).deleted == 0
    assert index_source(crawler, store, emb, log=lambda _: None).deleted == 1
    assert [d["url"] for d in store.documents()] == ["a"]
    assert retriever.search("delta", mode="keyword") == []

    # Broken discovery must never be read as "everything was deleted".
    crawler.discovery_error = True
    assert index_source(crawler, store, emb, log=lambda _: None).errors == 1
    assert len(store.documents()) == 1
