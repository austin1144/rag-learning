"""Hybrid retrieval: dense vectors (meaning) + BM25 keywords (exact terms), fused by reciprocal rank."""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from .config import ABSTAIN_THRESHOLD
from .embeddings import Embedder
from .store import Store

RRF_K = 60
CANDIDATES = 30
_STOPWORDS = set(
    "a an and are as at be by do does for from how i in is it of on or that the this to was what when where which who why with".split()
)


@dataclass
class Hit:
    chunk_id: int
    score: float
    source: str
    url: str
    title: str
    heading: str
    body: str
    last_changed: str
    vector_rank: int | None
    keyword_rank: int | None
    similarity: float | None


class Retriever:
    def __init__(self, store: Store, embedder: Embedder):
        self.store, self.embedder = store, embedder
        self._version = -1
        self._matrix = np.zeros((0, 0), dtype=np.float32)
        self._ids: list[int] = []
        self._sources: np.ndarray = np.array([])

    def _refresh(self) -> None:
        """Reload vectors when the index changed (cheap check, so new content is searchable at once)."""
        version = self.store.index_version()
        if version != self._version:
            self._matrix, self._ids, sources = self.store.load_vectors()
            self._sources = np.array(sources)
            self._version = version

    def _vector_search(self, query: str, sources: list[str] | None, limit: int) -> list[tuple[int, float]]:
        if not self._ids:
            return []
        sims = self._matrix @ self.embedder.embed_query(query)  # brute force: exact, and fast below ~100k chunks
        if sources:
            sims = np.where(np.isin(self._sources, sources), sims, -np.inf)
        top = np.argsort(-sims)[:limit]
        return [(self._ids[i], float(sims[i])) for i in top if np.isfinite(sims[i])]

    def _keyword_search(self, query: str, sources: list[str] | None, limit: int) -> list[int]:
        terms = [t for t in re.findall(r"[A-Za-z0-9]+", query.lower()) if t not in _STOPWORDS]
        if not terms:
            return []
        # Quote every term (FTS5 has its own query syntax) and OR them; bm25 ranks chunks matching more terms higher.
        return self.store.keyword_search(" OR ".join(f'"{t}"' for t in terms), sources, limit)

    def top_similarity(self, query: str, sources: list[str] | None = None) -> float | None:
        """The single highest dense cosine similarity for the query, or None if there are no vectors.
        This is the confidence signal the abstention gate reads - the same number the eval fits the
        threshold on, so what is measured and what is enforced are identical."""
        self._refresh()
        top = self._vector_search(query, sources, 1)
        return top[0][1] if top else None

    def search(self, query: str, *, k: int = 6, sources: list[str] | None = None, mode: str = "hybrid") -> list[Hit]:
        self._refresh()
        vector = self._vector_search(query, sources, CANDIDATES) if mode in ("hybrid", "vector") else []
        keyword = self._keyword_search(query, sources, CANDIDATES) if mode in ("hybrid", "keyword") else []
        v_rank = {cid: i + 1 for i, (cid, _) in enumerate(vector)}
        k_rank = {cid: i + 1 for i, cid in enumerate(keyword)}
        sims = dict(vector)
        # Reciprocal rank fusion: scores from the two retrievers are not comparable, ranks are.
        fused = {
            cid: (1 / (RRF_K + v_rank[cid]) if cid in v_rank else 0) + (1 / (RRF_K + k_rank[cid]) if cid in k_rank else 0)
            for cid in v_rank.keys() | k_rank.keys()
        }
        best = sorted(fused, key=fused.get, reverse=True)[:k]
        rows = self.store.get_chunks(best)
        return [
            Hit(
                chunk_id=cid, score=fused[cid], source=r["source"], url=r["url"], title=r["title"], heading=r["heading"],
                body=r["body"], last_changed=r["last_changed"], vector_rank=v_rank.get(cid), keyword_rank=k_rank.get(cid),
                similarity=sims.get(cid),
            )
            for cid in best
            if (r := rows.get(cid)) is not None
        ]


def in_domain(similarity: float | None, threshold: float = ABSTAIN_THRESHOLD) -> bool:
    """Whether a top cosine similarity clears the abstention gate. None (no dense signal, e.g. a
    keyword-only search) is treated as in-domain: there is nothing to judge against, so do not
    abstain. A threshold of 0 disables the gate."""
    return similarity is None or similarity >= threshold
