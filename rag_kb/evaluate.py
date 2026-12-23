"""Retrieval evaluation. No API calls: this measures the retriever, not the generator.

A small labelled set lives in eval/questions.yaml. Each question names the page(s) that should be
retrieved to answer it (by a substring of the URL). A retrieval counts as correct for recall@k if a
chunk from a gold page is in the top k. We report:

  recall@k  share of questions whose gold page is in the top k           (did we find it at all?)
  MRR       mean of 1/rank of the first gold chunk                        (how high did it rank?)

MRR (mean reciprocal rank) rewards putting the right chunk near the top, which matters because only
the top few chunks are shown to the model.

A question whose gold page is not in the index is 'ungradeable' and excluded, so a stale label never
silently counts as a miss.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import ROOT
from .embeddings import Embedder
from .retrieval import Retriever
from .store import Store

EVAL_FILE = ROOT / "eval" / "questions.yaml"
MODES = ("hybrid", "vector", "keyword")
KS = (1, 3, 5, 10)


@dataclass
class Question:
    q: str
    gold: list[str]


@dataclass
class ModeScore:
    n: int = 0
    recall: dict[int, float] = field(default_factory=dict)
    mrr: float = 0.0


def load_questions(path: Path = EVAL_FILE) -> list[Question]:
    raw = yaml.safe_load(path.read_text())
    return [Question(q=item["q"], gold=list(item["gold"])) for item in raw]


def _first_gold_rank(hits, gold: list[str]) -> int | None:
    for i, h in enumerate(hits, 1):
        if any(g in h.url for g in gold):
            return i
    return None


def evaluate(
    store: Store,
    embedder: Embedder,
    *,
    path: Path = EVAL_FILE,
    modes=MODES,
    ks=KS,
    log: Callable[[str], None] = print,
) -> dict:
    retriever = Retriever(store, embedder)
    questions = load_questions(path)
    indexed_urls = [d["url"] for d in store.documents()]

    gradeable: list[Question] = []
    ungradeable: list[Question] = []
    for question in questions:
        if any(any(g in u for g in question.gold) for u in indexed_urls):
            gradeable.append(question)
        else:
            ungradeable.append(question)

    top = max(ks)
    scores: dict[str, ModeScore] = {}
    per_question: dict[str, int | None] = {}  # hybrid ranks, for the failure list
    for mode in modes:
        ranks = [_first_gold_rank(retriever.search(q.q, k=top, mode=mode), q.gold) for q in gradeable]
        if mode == "hybrid":
            per_question = {q.q: r for q, r in zip(gradeable, ranks)}
        n = len(ranks)
        scores[mode] = ModeScore(
            n=n,
            recall={k: sum(1 for r in ranks if r and r <= k) / n if n else 0.0 for k in ks},
            mrr=sum(1 / r for r in ranks if r) / n if n else 0.0,
        )

    log(f"\nEvaluated {len(gradeable)} questions ({len(ungradeable)} ungradeable, gold page not indexed).\n")
    header = f"{'mode':9}" + "".join(f"  recall@{k:<3}" for k in ks) + "   MRR"
    log(header)
    log("-" * len(header))
    for mode in modes:
        s = scores[mode]
        log(f"{mode:9}" + "".join(f"   {s.recall[k]:.2f}   " for k in ks) + f"  {s.mrr:.3f}")

    misses = [q for q, r in per_question.items() if r is None or r > max(ks) // 1]
    if misses:
        log("\nHybrid misses (gold not in top %d):" % top)
        for q, r in sorted(per_question.items(), key=lambda kv: (kv[1] is not None, kv[1] or 0)):
            if r is None:
                log(f"  [not found] {q}")
    if ungradeable:
        log("\nUngradeable (gold page not in the index - fix the label or crawl the page):")
        for q in ungradeable:
            log(f"  {q.q}  (gold: {', '.join(q.gold)})")

    return {
        "n_gradeable": len(gradeable),
        "n_ungradeable": len(ungradeable),
        "ks": list(ks),
        "modes": {m: {"n": s.n, "recall": s.recall, "mrr": s.mrr} for m, s in scores.items()},
        "hybrid_ranks": per_question,
    }


def run_eval(store: Store, embedder: Embedder | None = None, out_json: Path | None = None, **kw) -> dict:
    result = evaluate(store, embedder or Embedder(), **kw)
    if out_json:
        out_json.write_text(json.dumps(result, indent=2))
        print(f"\nWrote {out_json}")
    return result
