from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Read KEY=value lines from a local, git-ignored .env file. Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


_load_dotenv(ROOT / ".env")
DATA_DIR = Path(os.environ.get("RAG_KB_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "kb.sqlite"
SOURCES_FILE = Path(os.environ.get("RAG_KB_SOURCES", ROOT / "sources.yaml"))

# Local CPU embedding model (ONNX via fastembed): no API key, 384 dimensions, 512-token input limit.
EMBEDDING_MODEL = os.environ.get("RAG_KB_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")

# Model that writes the answer from the retrieved chunks.
ANSWER_MODEL = os.environ.get("RAG_KB_ANSWER_MODEL", "claude-opus-5-6")

# Abstention gate. If the single best dense cosine similarity for a question is below this, the KB
# treats the question as out of its domain: it does not let Claude write an answer (which would be a
# confident guess from irrelevant excerpts) and the app flags low confidence instead. This is the
# exact signal and threshold measured by `python -m rag_kb eval` (separation): on this corpus and
# embedding model, in-domain questions score ~0.86 and out-of-domain ~0.54, and 0.65 separated them
# at accuracy 1.00. Re-run eval and re-set this if the corpus or the embedding model changes - the
# threshold is specific to both. Set RAG_KB_ABSTAIN_THRESHOLD=0 to disable the gate.
ABSTAIN_THRESHOLD = float(os.environ.get("RAG_KB_ABSTAIN_THRESHOLD", "0.65"))

# Bump this whenever parsing or chunking code changes what a stored chunk looks like. Content hashes
# only detect changes on the website; this is how a change in *our* code triggers a re-index.
PIPELINE_VERSION = "3"

# Chunk sizes. Sizing in tokens (not characters) because the embedding model reads at most 512
# tokens and silently ignores the rest; characters are a poor proxy (code is ~3.5 chars/token,
# prose ~4.9). The total chunk text (heading path + body) is kept under CHUNK_MAX_TOKENS, which
# leaves headroom under the model's 512-token limit for its special tokens.
CHUNK_TARGET_TOKENS = 350
CHUNK_MAX_TOKENS = 450
MIN_CHUNK_TOKENS = 64
OVERLAP_MAX_TOKENS = 96
HEADING_MAX_TOKENS = 48  # a long heading path must not eat the chunk's whole token budget (C8)

# Character fallbacks, used when no token counter is supplied (keeps chunking usable without a model).
CHUNK_TARGET_CHARS = 1200
CHUNK_MAX_CHARS = 1800
MIN_CHUNK_CHARS = 200
OVERLAP_MAX_CHARS = 300


@dataclass
class Config:
    user_agent: str
    min_interval: float
    keyword_re: re.Pattern[str]
    sources: dict[str, dict]


def build_keyword_re(keywords: list[str]) -> re.Pattern[str]:
    """Whole-word match where a space in the keyword also matches '-' or '_' (URL slugs)."""
    alts = sorted((re.escape(k.strip().lower()).replace(r"\ ", r"[-_ ]") for k in keywords), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")(?![a-z0-9])", re.IGNORECASE)


def load_config(path: Path | None = None) -> Config:
    raw = yaml.safe_load((path or SOURCES_FILE).read_text())
    return Config(
        user_agent=raw.get("user_agent", "rag-learning-kb/0.1"),
        min_interval=float(raw.get("min_seconds_between_requests", 1.0)),
        keyword_re=build_keyword_re(raw["keywords"]),
        sources=raw["sources"],
    )
