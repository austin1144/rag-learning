"""Everything lives in one SQLite file: document registry, chunks, vectors and the keyword index.

One file means one transaction can replace a document's chunks, vectors and keyword rows
together, so a crash mid-update can never leave the vector index and the text out of sync.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .chunking import Chunk
from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    title TEXT,
    version_hint TEXT,      -- revision id / sitemap lastmod seen at the last successful index
    etag TEXT,
    last_modified TEXT,
    content_hash TEXT,      -- hash of the cleaned text, not of the raw HTML
    n_chunks INTEGER DEFAULT 0,
    first_seen TEXT,
    last_checked TEXT,
    last_changed TEXT,
    missing_runs INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    heading TEXT,
    body TEXT NOT NULL,
    hash TEXT NOT NULL,
    embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, started TEXT, finished TEXT, source TEXT, stats TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path: Path | str = DB_PATH):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    # --- meta -------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def index_version(self) -> int:
        """Bumped on every content change; lets readers know their in-memory matrix is stale."""
        return int(self.get_meta("index_version") or 0)

    def _bump(self) -> None:
        self.db.execute(
            "INSERT INTO meta VALUES ('index_version','1') "
            "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1"
        )

    # --- documents --------------------------------------------------------
    def get_document(self, url: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM documents WHERE url=?", (url,)).fetchone()

    def documents(self, source: str | None = None) -> list[sqlite3.Row]:
        if source:
            return self.db.execute("SELECT * FROM documents WHERE source=? ORDER BY title", (source,)).fetchall()
        return self.db.execute("SELECT * FROM documents ORDER BY source, title").fetchall()

    def chunk_embeddings(self, doc_id: int) -> dict[str, bytes]:
        rows = self.db.execute("SELECT hash, embedding FROM chunks WHERE doc_id=?", (doc_id,)).fetchall()
        return {r["hash"]: r["embedding"] for r in rows}

    def mark_checked(self, url: str, **fields: str | None) -> None:
        """The page was looked at and its content is unchanged; refresh validators only."""
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.db:
            self.db.execute(
                f"UPDATE documents SET last_checked=?, missing_runs=0{', ' + sets if sets else ''} WHERE url=?",
                (now(), *fields.values(), url),
            )

    def replace_document(
        self,
        *,
        source: str,
        url: str,
        title: str,
        version_hint: str | None,
        etag: str | None,
        last_modified: str | None,
        content_hash: str,
        chunks: list[Chunk],
        embeddings: list[bytes],
    ) -> None:
        """Atomically swap in the new version of a document (registry row + chunks + vectors + keywords)."""
        ts = now()
        with self.db:  # one transaction
            row = self.get_document(url)
            if row:
                doc_id = row["id"]
                self._delete_chunks(doc_id)
                self.db.execute(
                    "UPDATE documents SET source=?, title=?, version_hint=?, etag=?, last_modified=?, content_hash=?, "
                    "n_chunks=?, last_checked=?, last_changed=?, missing_runs=0 WHERE id=?",
                    (source, title, version_hint, etag, last_modified, content_hash, len(chunks), ts, ts, doc_id),
                )
            else:
                doc_id = self.db.execute(
                    "INSERT INTO documents (source,url,title,version_hint,etag,last_modified,content_hash,n_chunks,"
                    "first_seen,last_checked,last_changed) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (source, url, title, version_hint, etag, last_modified, content_hash, len(chunks), ts, ts, ts),
                ).lastrowid
            for chunk, emb in zip(chunks, embeddings, strict=True):
                chunk_id = self.db.execute(
                    "INSERT INTO chunks (doc_id,ord,heading,body,hash,embedding) VALUES (?,?,?,?,?,?)",
                    (doc_id, chunk.ord, chunk.heading, chunk.body, chunk.hash, emb),
                ).lastrowid
                self.db.execute("INSERT INTO chunks_fts (rowid, text) VALUES (?,?)", (chunk_id, chunk.text))
            self._bump()

    def _delete_chunks(self, doc_id: int) -> None:
        self.db.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id=?)", (doc_id,))
        self.db.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))

    def delete_document(self, url: str) -> None:
        with self.db:
            row = self.get_document(url)
            if row:
                self._delete_chunks(row["id"])
                self.db.execute("DELETE FROM documents WHERE id=?", (row["id"],))
                self._bump()

    def note_missing(self, url: str) -> int:
        with self.db:
            self.db.execute("UPDATE documents SET missing_runs=missing_runs+1, last_checked=? WHERE url=?", (now(), url))
        return self.get_document(url)["missing_runs"]

    def clear_chunks(self) -> None:
        """Used when the embedding model changes: old vectors are not comparable with new ones."""
        with self.db:
            self.db.execute("DELETE FROM chunks_fts")
            self.db.execute("DELETE FROM chunks")
            self.db.execute("UPDATE documents SET content_hash=NULL, version_hint=NULL, etag=NULL, last_modified=NULL, n_chunks=0")
            self._bump()

    # --- reading for retrieval -------------------------------------------
    def load_vectors(self) -> tuple[np.ndarray, list[int], list[str]]:
        rows = self.db.execute(
            "SELECT c.id, c.embedding, d.source FROM chunks c JOIN documents d ON d.id=c.doc_id ORDER BY c.id"
        ).fetchall()
        if not rows:
            return np.zeros((0, 0), dtype=np.float32), [], []
        matrix = np.frombuffer(b"".join(r["embedding"] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        return matrix, [r["id"] for r in rows], [r["source"] for r in rows]

    def keyword_search(self, fts_query: str, sources: list[str] | None, limit: int) -> list[int]:
        sql = (
            "SELECT c.id FROM chunks_fts f JOIN chunks c ON c.id=f.rowid JOIN documents d ON d.id=c.doc_id "
            "WHERE chunks_fts MATCH ?"
        )
        args: list = [fts_query]
        if sources:
            sql += f" AND d.source IN ({','.join('?' * len(sources))})"
            args += sources
        sql += " ORDER BY bm25(chunks_fts) LIMIT ?"
        return [r["id"] for r in self.db.execute(sql, (*args, limit)).fetchall()]

    def get_chunks(self, ids: list[int]) -> dict[int, sqlite3.Row]:
        if not ids:
            return {}
        rows = self.db.execute(
            "SELECT c.id, c.ord, c.heading, c.body, d.source, d.url, d.title, d.last_changed "
            f"FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id IN ({','.join('?' * len(ids))})",
            ids,
        ).fetchall()
        return {r["id"]: r for r in rows}

    # --- runs & stats -----------------------------------------------------
    def record_run(self, source: str, started: str, stats: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO runs (started,finished,source,stats) VALUES (?,?,?,?)", (started, now(), source, json.dumps(stats)))

    def runs(self, limit: int = 30) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def recent_documents(self, limit: int = 15, source: str | None = None) -> list[sqlite3.Row]:
        """Pages most recently added or changed, newest first - the basis of 'what's new'.
        `is_new` is 1 when the page was first seen in the same run that last changed it."""
        sql = (
            "SELECT source, title, url, first_seen, last_changed, n_chunks, "
            "(first_seen = last_changed) AS is_new FROM documents"
        )
        args: list = []
        if source:
            sql += " WHERE source = ?"
            args.append(source)
        sql += " ORDER BY last_changed DESC, first_seen DESC LIMIT ?"
        return self.db.execute(sql, (*args, limit)).fetchall()

    def stats(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT source, COUNT(*) AS docs, COALESCE(SUM(n_chunks),0) AS chunks, MAX(last_checked) AS last_checked, "
            "MAX(last_changed) AS last_changed FROM documents GROUP BY source ORDER BY source"
        ).fetchall()
