"""Fetch the prebuilt index from a GitHub Release, so a fresh clone can query without re-crawling.

The index is one SQLite file (pages, chunks, vectors, keyword index). It is published as a release
asset rather than committed, because it is a ~14 MB binary that changes on every refresh. A clone
runs `python -m rag_kb fetch-db` once and can then search immediately:

  - keyword (BM25) search works offline, with nothing else to download;
  - vector / hybrid search also needs no API key - the query is embedded locally - but the first
    query downloads the embedding model (~90 MB) once, via fastembed;
  - only "write an answer with Claude" needs an API key.

The asset is downloaded from the `latest` release by a stable URL, so this code needs no tag and no
GitHub API token for a public repo. A companion `.sha256` asset is verified before the file is put
in place, so a truncated or corrupted download never replaces a good index.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .config import DB_PATH

REPO = os.environ.get("RAG_KB_REPO", "austin1144/rag-learning")
ASSET = "kb.sqlite"
BASE_URL = f"https://github.com/{REPO}/releases/latest/download"


def _download(url: str, dest: Path) -> None:
    """Stream a URL to a file. A generic User-Agent, so no personal data is sent."""
    req = urllib.request.Request(url, headers={"User-Agent": "rag-kb-fetch"})
    with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as out:  # noqa: S310 (fixed https host)
        while chunk := resp.read(1 << 16):
            out.write(chunk)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def fetch_db(
    dest: Path = DB_PATH,
    *,
    force: bool = False,
    base_url: str = BASE_URL,
    log: Callable[[str], None] = print,
    download: Callable[[str, Path], None] = _download,
) -> Path:
    """Download the published index to `dest`, verifying its checksum. Refuses to clobber an existing
    index unless `force=True`."""
    dest = Path(dest)
    if dest.exists() and not force:
        log(f"{dest} already exists. Use --force to overwrite, or delete it first.")
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    log(f"Downloading {ASSET} from the latest release of {REPO} ...")
    # Temp dir beside dest so os.replace is an atomic same-filesystem rename, never a cross-device copy.
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        tmp_db = Path(tmp) / ASSET
        tmp_sum = Path(tmp) / f"{ASSET}.sha256"
        download(f"{base_url}/{ASSET}", tmp_db)
        download(f"{base_url}/{ASSET}.sha256", tmp_sum)

        expected = tmp_sum.read_text().split()[0].strip()
        actual = _sha256(tmp_db)
        if actual != expected:
            raise RuntimeError(f"checksum mismatch: expected {expected}, got {actual}. Not installing.")

        size_mb = tmp_db.stat().st_size / 1e6
        os.replace(tmp_db, dest)
    log(f'Installed {dest} ({size_mb:.1f} MB, sha256 verified). Try: python -m rag_kb query "what is HNSW"')
    return dest
