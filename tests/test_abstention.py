"""Abstention gate: the KB must refuse to answer when retrieval is out of its domain."""
from __future__ import annotations

import numpy as np

from rag_kb.config import ABSTAIN_THRESHOLD
from rag_kb.generate import abstention_message, answer_stream
from rag_kb.retrieval import Retriever, in_domain
from rag_kb.store import Store


class _FakeEmbedder:
    model_name = "fake"

    def embed_query(self, text):
        return np.ones(8, dtype=np.float32) / np.sqrt(8)

    def embed_documents(self, texts):
        return np.ones((len(texts), 8), dtype=np.float32) / np.sqrt(8)

    def count_tokens(self, text):
        return len(text)


def test_in_domain_gate():
    assert in_domain(0.86) is True              # clearly in domain
    assert in_domain(0.54) is False             # clearly out
    assert in_domain(ABSTAIN_THRESHOLD) is True  # the boundary answers
    assert in_domain(None) is True              # no dense signal -> don't abstain
    assert in_domain(0.1, threshold=0.0) is True  # threshold 0 disables the gate


def test_answer_stream_abstains_without_calling_the_api():
    # Confidence below the threshold: answer_stream must yield the abstention text and never build an
    # API client, so this passes with no credentials and no network.
    out = "".join(answer_stream("how do I roast a chicken?", hits=[], confidence=0.3))
    assert out == abstention_message(0.3)
    assert "won't guess" in out and "0.30" in out


def test_top_similarity_is_none_on_an_empty_index():
    retriever = Retriever(Store(":memory:"), _FakeEmbedder())
    assert retriever.top_similarity("anything") is None
    assert in_domain(retriever.top_similarity("anything")) is True  # empty index does not abstain
