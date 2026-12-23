"""Local embeddings (fastembed / ONNX on CPU). Vectors are L2-normalised, so dot product == cosine."""
from __future__ import annotations

import glob
from functools import cached_property

import numpy as np

from .config import DATA_DIR, EMBEDDING_MODEL


class Embedder:
    def __init__(self, model_name: str = EMBEDDING_MODEL):
        from fastembed import TextEmbedding  # imported lazily: loading ONNX takes a second or two

        self.model_name = model_name
        self._model = TextEmbedding(model_name, cache_dir=str(DATA_DIR / "models"))

    @cached_property
    def _counter(self):
        """A standalone tokenizer for counting. Loaded from the model's own tokenizer.json with
        truncation disabled, so counts are the true length. It is separate from the tokenizer the
        embedding pipeline uses, so disabling truncation here never changes what gets embedded."""
        from tokenizers import Tokenizer

        paths = glob.glob(str(DATA_DIR / "models" / "**" / "tokenizer.json"), recursive=True)
        if not paths:
            return None
        tok = Tokenizer.from_file(paths[0])
        tok.no_truncation()
        tok.no_padding()
        return tok

    def count_tokens(self, text: str) -> int:
        """Token length as the embedding model sees it. Falls back to a ~4-chars-per-token estimate
        only if the tokenizer file cannot be found."""
        tok = self._counter
        return len(tok.encode(text).ids) if tok is not None else max(1, len(text) // 4)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        return _normalize(np.array(list(self._model.embed(texts, batch_size=32)), dtype=np.float32))

    def embed_query(self, text: str) -> np.ndarray:
        # bge models are trained with a different prefix for queries than for passages;
        # query_embed adds it. Using embed() for queries silently costs recall.
        return _normalize(np.array(list(self._model.query_embed([text])), dtype=np.float32))[0]


def _normalize(m: np.ndarray) -> np.ndarray:
    return m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)
