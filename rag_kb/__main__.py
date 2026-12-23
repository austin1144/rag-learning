"""Command line: `uv run python -m rag_kb {ingest,query,stats}`."""
from __future__ import annotations

import argparse
import json

from .config import load_config
from .store import Store


def main() -> None:
    parser = argparse.ArgumentParser(prog="rag_kb")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="crawl and index; later runs only process what changed")
    p.add_argument("--source", action="append", help="limit to this source (repeatable)")
    p.add_argument("--full", action="store_true", help="ignore change detection and re-fetch every page")
    p = sub.add_parser("query", help="search the knowledge base")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=6)
    p.add_argument("--mode", choices=["hybrid", "vector", "keyword"], default="hybrid")
    p.add_argument("--source", action="append")
    p.add_argument("--answer", action="store_true", help="also write an answer with Claude")
    p = sub.add_parser("whats-new", help="pages most recently added or changed")
    p.add_argument("-n", type=int, default=15)
    p.add_argument("--source")
    p = sub.add_parser("eval", help="measure retrieval quality against eval/questions.yaml (no API calls)")
    p.add_argument("--mode", action="append", choices=["hybrid", "vector", "keyword"])
    p.add_argument("--json", help="also write the full results to this path")
    p = sub.add_parser("fetch-db", help="download the prebuilt index from the latest GitHub release (no crawl needed)")
    p.add_argument("--force", action="store_true", help="overwrite an existing index")
    sub.add_parser("stats", help="what is in the index and what the last runs did")
    args = parser.parse_args()

    if args.cmd == "fetch-db":
        from .release import fetch_db

        fetch_db(force=args.force)
        return

    store = Store()
    if args.cmd == "ingest":
        from .indexer import run_ingest

        run_ingest(load_config(), store, only=args.source, full=args.full)
    elif args.cmd == "query":
        from .config import ABSTAIN_THRESHOLD
        from .embeddings import Embedder
        from .retrieval import Retriever, in_domain

        retriever = Retriever(store, Embedder())
        hits = retriever.search(args.question, k=args.k, sources=args.source, mode=args.mode)
        confidence = retriever.top_similarity(args.question, args.source)
        if confidence is not None:
            verdict = "in domain" if in_domain(confidence) else f"OUT OF DOMAIN (< {ABSTAIN_THRESHOLD:.2f})"
            print(f"retrieval confidence: {confidence:.3f}  [{verdict}]")
        for i, h in enumerate(hits, 1):
            sim = f"{h.similarity:.3f}" if h.similarity is not None else "-"
            print(f"\n[{i}] {h.heading}\n    {h.url}\n    vector rank {h.vector_rank or '-'} (cos {sim}), keyword rank {h.keyword_rank or '-'}")
            print("    " + h.body[:300].replace("\n", " ") + ("..." if len(h.body) > 300 else ""))
        if args.answer and hits:
            from .generate import GenerationUnavailable, answer_stream

            print("\n--- answer ---")
            try:
                for piece in answer_stream(args.question, hits, confidence=confidence):
                    print(piece, end="", flush=True)
                print()
            except GenerationUnavailable as e:
                print(e)
    elif args.cmd == "whats-new":
        rows = store.recent_documents(limit=args.n, source=args.source)
        if not rows:
            print("Nothing indexed yet. Run `ingest` first.")
        for r in rows:
            tag = "NEW  " if r["is_new"] else "upd  "
            print(f"{tag}{r['last_changed']}  {r['source']:12} {r['title']}")
            print(f"       {r['url']}")
    elif args.cmd == "eval":
        from pathlib import Path

        from .embeddings import Embedder
        from .evaluate import MODES, run_eval

        run_eval(
            store, Embedder(),
            modes=tuple(args.mode) if args.mode else MODES,
            out_json=Path(args.json) if args.json else None,
        )
    elif args.cmd == "stats":
        for r in store.stats():
            print(f"{r['source']:14} {r['docs']:4} docs {r['chunks']:6} chunks   checked {r['last_checked']}   changed {r['last_changed']}")
        print("\nrecent runs:")
        for r in store.runs(8):
            s = json.loads(r["stats"])
            s.pop("error_details", None)
            print(f"  {r['started']} {r['source']:14} {s}")


if __name__ == "__main__":
    main()
