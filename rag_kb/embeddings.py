"""Local embeddings (fastembed / ONNX on CPU). Vectors are L2-normalised, so dot product == cosine."""
from __future__ import annotations

import numpy as np

from .config import DATA_DIR, EMBEDDING_MODEL


class Embedder:
    def __init__(self, model_name: str = EMBEDDING_MODEL):
        from fastembed import TextEmbedding  # imported lazily: loading ONNX takes a second or two

        self.model_name = model_name
        self._model = TextEmbedding(model_name, cache_dir=str(DATA_DIR / "models"))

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
