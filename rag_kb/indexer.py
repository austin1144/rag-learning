"""Incremental indexing. For every page, stop at the cheapest test that proves nothing changed:

  1. version hint  (Wikipedia revision id, sitemap <lastmod>)  -> no request for the page at all
  2. conditional GET (ETag / Last-Modified -> HTTP 304)        -> no body downloaded
  3. hash of the cleaned text                                   -> no chunking, no embedding
  4. hash of each chunk                                         -> only new or edited chunks are embedded

Pages that disappear are removed only after being absent on two consecutive runs,
and never when discovery itself looks broken.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from .chunking import chunk_document
from .config import (
    CHUNK_MAX_TOKENS,
    CHUNK_TARGET_TOKENS,
    EMBEDDING_MODEL,
    HEADING_MAX_TOKENS,
    MIN_CHUNK_TOKENS,
    OVERLAP_MAX_TOKENS,
    PIPELINE_VERSION,
    Config,
)
from .crawlers import Crawler, build_crawlers
from .embeddings import Embedder
from .http import PoliteClient, RobotsDisallowed
from .parsing import content_hash
from .store import Store, now

MISSING_RUNS_BEFORE_DELETE = 2
MIN_DOC_CHARS = 300  # shorter than this is almost always a failed extraction, not a real page


@dataclass
class RunStats:
    discovered: int = 0
    new: int = 0
    updated: int = 0
    unchanged_hint: int = 0     # skipped at step 1
    unchanged_http: int = 0     # skipped at step 2
    unchanged_content: int = 0  # skipped at step 3
    deleted: int = 0
    errors: int = 0
    chunks_embedded: int = 0
    chunks_reused: int = 0
    error_details: list[str] = field(default_factory=list)


def index_source(
    crawler: Crawler, store: Store, embedder: Embedder, *, full: bool = False, log: Callable[[str], None] = print
) -> RunStats:
    stats = RunStats()
    started = now()
    name = crawler.name
    try:
        refs = crawler.discover()
    except Exception as e:  # discovery down: touch nothing, try again next run
        stats.errors += 1
        stats.error_details.append(f"discover: {type(e).__name__}: {e}")
        log(f"[{name}] discovery failed, leaving the index as it is: {e}")
        store.record_run(name, started, asdict(stats))
        return stats
    stats.discovered = len(refs)
    log(f"[{name}] discovered {len(refs)} pages")

    for ref in refs:
        doc = store.get_document(ref.url)
        indexed = doc is not None and doc["content_hash"] is not None and not full
        try:
            # 1. cheap version hint
            if indexed and ref.version_hint and ref.version_hint == doc["version_hint"]:
                stats.unchanged_hint += 1
                store.mark_checked(ref.url)
                continue
            # 2. conditional GET
            result = crawler.fetch(
                ref, etag=doc["etag"] if indexed else None, last_modified=doc["last_modified"] if indexed else None
            )
            if result.status == "not_modified":
                stats.unchanged_http += 1
                store.mark_checked(ref.url, version_hint=ref.version_hint)
                continue
            if result.status == "gone":
                if doc:
                    store.delete_document(ref.url)
                    stats.deleted += 1
                    log(f"[{name}] - removed (gone): {ref.url}")
                continue
            if result.status == "error" or len(result.text) < MIN_DOC_CHARS:
                raise RuntimeError(result.detail or f"only {len(result.text)} characters extracted")
            # 3. hash of the cleaned text
            digest = content_hash(result.text)
            if indexed and digest == doc["content_hash"]:
                stats.unchanged_content += 1
                store.mark_checked(ref.url, version_hint=ref.version_hint, etag=result.etag, last_modified=result.last_modified)
                continue
            # 4. chunk-level diff: reuse vectors of chunks whose text did not change
            title = result.title or ref.title or ref.url
            chunks = chunk_document(
                title, result.text, embedder.count_tokens,
                target=CHUNK_TARGET_TOKENS, limit=CHUNK_MAX_TOKENS, min_size=MIN_CHUNK_TOKENS,
                overlap_max=OVERLAP_MAX_TOKENS, heading_max=HEADING_MAX_TOKENS,
            )
            old = store.chunk_embeddings(doc["id"]) if doc else {}
            todo = [c for c in chunks if c.hash not in old]
            fresh = dict(zip((c.hash for c in todo), embedder.embed_documents([c.text for c in todo]), strict=True))
            vectors = [old[c.hash] if c.hash in old else fresh[c.hash].tobytes() for c in chunks]
            store.replace_document(
                source=name, url=ref.url, title=title, version_hint=ref.version_hint, etag=result.etag,
                last_modified=result.last_modified, content_hash=digest, chunks=chunks, embeddings=vectors,
            )
            stats.chunks_embedded += len(todo)
            stats.chunks_reused += len(chunks) - len(todo)
            if doc and doc["content_hash"]:
                stats.updated += 1
                log(f"[{name}] ~ updated: {title} ({len(todo)} chunks embedded, {len(chunks) - len(todo)} reused)")
            else:
                stats.new += 1
                log(f"[{name}] + new: {title} ({len(chunks)} chunks)")
        except RobotsDisallowed:
            stats.errors += 1
            stats.error_details.append(f"robots.txt disallows {ref.url}")
        except Exception as e:  # one bad page must not stop the run; it is retried next time
            stats.errors += 1
            stats.error_details.append(f"{ref.url}: {e}")
            log(f"[{name}] ! {ref.url}: {e}")

    # Deletions: pages we have indexed that discovery no longer lists.
    seen = {r.url for r in refs}
    known = [d for d in store.documents(name)]
    missing = [d for d in known if d["url"] not in seen]
    if missing and len(seen) < 0.5 * len(known):
        log(f"[{name}] discovery returned {len(seen)} of {len(known)} known pages; skipping deletions as a precaution")
    else:
        for d in missing:
            if store.note_missing(d["url"]) >= MISSING_RUNS_BEFORE_DELETE:
                store.delete_document(d["url"])
                stats.deleted += 1
                log(f"[{name}] - removed (no longer listed): {d['url']}")

    store.record_run(name, started, asdict(stats))
    log(
        f"[{name}] done: {stats.new} new, {stats.updated} updated, "
        f"{stats.unchanged_hint + stats.unchanged_http + stats.unchanged_content} unchanged, "
        f"{stats.deleted} deleted, {stats.errors} errors; embedded {stats.chunks_embedded} chunks, reused {stats.chunks_reused}"
    )
    return stats


def run_ingest(
    cfg: Config, store: Store, *, only: list[str] | None = None, full: bool = False,
    embedder: Embedder | None = None, log: Callable[[str], None] = print,
) -> dict[str, RunStats]:
    embedder = embedder or Embedder()
    previous = store.get_meta("embedding_model")
    if previous and previous != embedder.model_name:
        log(f"embedding model changed ({previous} -> {embedder.model_name}): re-embedding everything")
        store.clear_chunks()
    store.set_meta("embedding_model", embedder.model_name or EMBEDDING_MODEL)
    client = PoliteClient(cfg.user_agent, cfg.min_interval)
    try:
        results = {}
        for crawler in build_crawlers(cfg, client, only):
            # Each source remembers which pipeline version built it; a mismatch forces one full pass.
            # Chunks whose text is unaffected by the code change still reuse their vectors.
            key = f"pipeline_version:{crawler.name}"
            stale = store.get_meta(key) != PIPELINE_VERSION
            if stale and store.documents(crawler.name):
                log(f"[{crawler.name}] parsing/chunking code changed since the last run: re-processing every page")
            results[crawler.name] = index_source(crawler, store, embedder, full=full or stale, log=log)
            if results[crawler.name].errors == 0:
                store.set_meta(key, PIPELINE_VERSION)
        return results
    finally:
        client.close()
