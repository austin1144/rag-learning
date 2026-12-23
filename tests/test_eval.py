"""Eval-harness tests.

Two pure, fast tests cover the new abstention metric and the loader. The third is the retrieval
quality gate: it builds a real index (real embedding model) from a small fixture corpus and asserts
that retrieval still finds the right page and still separates in-domain from out-of-domain
questions. It is what CI fails on when a change regresses retrieval; the full crawled index is not
in the repo, so this stands in for it hermetically.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from rag_kb.crawlers import DocRef, FetchResult
from rag_kb.evaluate import _best_threshold, evaluate, load_eval

FIXTURES = Path(__file__).parent / "fixtures"


def test_best_threshold_separates_and_scores():
    # In-domain scores clearly above out-of-domain: one cut classifies everything correctly.
    out = _best_threshold(pos=[0.9, 0.85, 0.8], neg=[0.4, 0.5, 0.45])
    assert out["accuracy"] == 1.0
    assert out["separation"] == pytest.approx(0.85 - 0.45)
    assert 0.5 < out["threshold"] < 0.8

    # Fully overlapping scores: no cut can do better than chance, and separation is ~0.
    mixed = _best_threshold(pos=[0.5, 0.6], neg=[0.55, 0.65])
    assert mixed["accuracy"] < 1.0
    assert mixed["separation"] < 0

    assert _best_threshold([], [0.5]) == {}  # nothing to measure


def test_loader_accepts_both_formats(tmp_path):
    # Old format: a bare list of positives, no negatives.
    old = tmp_path / "old.yaml"
    old.write_text("- q: what is bm25?\n  gold: ['/bm25']\n")
    questions, negatives = load_eval(old)
    assert [q.q for q in questions] == ["what is bm25?"] and negatives == []

    # New format: a mapping with questions and negatives.
    new = tmp_path / "new.yaml"
    new.write_text("questions:\n- q: what is bm25?\n  gold: ['/bm25']\nnegatives:\n- q: how do I bake bread?\n")
    questions, negatives = load_eval(new)
    assert questions[0].gold == ["/bm25"] and negatives == ["how do I bake bread?"]


class _CorpusCrawler:
    """Feeds the fixture pages to index_source as if they had been crawled."""

    name = "fixtures"

    def __init__(self, docs: list[dict]):
        self._docs = docs

    def discover(self):
        return [DocRef(url=d["url"], title=d["title"], version_hint="v1") for d in self._docs]

    def fetch(self, ref, etag=None, last_modified=None):
        md = next(d["md"] for d in self._docs if d["url"] == ref.url)
        return FetchResult("ok", title=ref.title, text=md)


def test_fixture_corpus_retrieval_quality():
    """Regression gate: real embeddings over the fixture corpus must still find the right page and
    keep in-domain questions well above out-of-domain ones."""
    pytest.importorskip("fastembed")
    from rag_kb.embeddings import Embedder
    from rag_kb.indexer import index_source
    from rag_kb.store import Store

    try:
        embedder = Embedder()
    except Exception as e:  # model cannot be loaded/downloaded in this environment
        pytest.skip(f"embedding model unavailable: {e}")

    docs = yaml.safe_load((FIXTURES / "corpus.yaml").read_text())["docs"]
    store = Store(":memory:")
    result = index_source(_CorpusCrawler(docs), store, embedder, log=lambda _: None)
    assert result.new == len(docs)

    out = evaluate(
        store, embedder,
        path=FIXTURES / "eval.yaml",
        modes=("hybrid", "vector"),
        ks=(1, 3),
        log=lambda _: None,
    )

    # Every paraphrased question must find its page in the top 3 (semantic match, not string overlap).
    assert out["n_gradeable"] == 6
    assert out["modes"]["hybrid"]["recall"][3] == 1.0
    assert out["modes"]["vector"]["recall"][3] == 1.0

    # Abstention must stay strongly separable: in-domain top similarity well above out-of-domain,
    # and one threshold classifies every question correctly. These floors are generous (observed
    # gap ~0.3); a real regression collapses them.
    a = out["abstention"]
    assert a["n_pos"] == 6 and a["n_neg"] == 4
    assert a["separation"] >= 0.12
    assert a["accuracy"] == 1.0
