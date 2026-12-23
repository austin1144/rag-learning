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

# Bump this whenever parsing or chunking code changes what a stored chunk looks like. Content hashes
# only detect changes on the website; this is how a change in *our* code triggers a re-index.
PIPELINE_VERSION = "2"

# Chunk sizes are in characters (~4 characters per token for English).
CHUNK_TARGET_CHARS = 1200
CHUNK_MAX_CHARS = 1800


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
