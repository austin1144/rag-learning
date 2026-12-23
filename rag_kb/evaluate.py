"""Retrieval evaluation. No API calls: this measures the retriever, not the generator.

A small labelled set lives in eval/questions.yaml. It has two parts:

  questions   each names the page(s) that should be retrieved to answer it (by a substring of the
              URL, 'gold'). A retrieval is correct for recall@k if a chunk from a gold page is in
              the top k.
  negatives   questions the KB should NOT be able to answer (out of domain). They have no gold
              page; they exist to measure whether the retriever can tell "I have this" from "I
              don't", which page-level recall cannot.

We report:

  recall@k    share of questions whose gold page is in the top k           (did we find it at all?)
  MRR         mean of 1/rank of the first gold chunk                       (how high did it rank?)
  separation  gap between the top cosine similarity on in-domain questions and on out-of-domain
              ones, plus the single threshold that best splits them and its accuracy
              (can a score threshold decide when to abstain?)

MRR (mean reciprocal rank) rewards putting the right chunk near the top, which matters because only
the top few chunks are shown to the model.

Why separation matters: on this corpus page-level recall@5 saturates at 1.00 for the dense modes, so
it can no longer tell a good change from a bad one. Separation does not saturate - it measures a
different axis (precision of the score, not coverage) and is what an abstention threshold keys on.

A positive question whose gold page is not in the index is 'ungradeable' and excluded, so a stale
label never silently counts as a miss.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import ABSTAIN_THRESHOLD, ROOT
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


def load_eval(path: Path = EVAL_FILE) -> tuple[list[Question], list[str]]:
    """Return (positive questions, negative questions). Accepts either a bare list of positives
    (the old format) or a mapping with `questions:` and optional `negatives:`."""
    raw = yaml.safe_load(path.read_text())
    if isinstance(raw, list):
        items, negatives = raw, []
    else:
        items = raw.get("questions", [])
        negatives = [n["q"] if isinstance(n, dict) else n for n in raw.get("negatives", [])]
    questions = [Question(q=item["q"], gold=list(item["gold"])) for item in items]
    return questions, negatives


def load_questions(path: Path = EVAL_FILE) -> list[Question]:
    return load_eval(path)[0]


def _first_gold_rank(hits, gold: list[str]) -> int | None:
    for i, h in enumerate(hits, 1):
        if any(g in h.url for g in gold):
            return i
    return None


def _top_similarity(retriever: Retriever, query: str) -> float | None:
    """The best dense cosine similarity for a query, independent of any gold label. The abstention
    gate at serve time reads this exact signal (Retriever.top_similarity), so the threshold is fitted
    and enforced on the same number."""
    return retriever.top_similarity(query)


def _best_threshold(pos: list[float], neg: list[float]) -> dict:
    """Pick the single cosine-similarity cut that best separates in-domain (answer: above) from
    out-of-domain (abstain: below), and report how well it does. A classic max-balanced-accuracy
    sweep over the midpoints between observed scores."""
    if not pos or not neg:
        return {}
    mean_pos, mean_neg = sum(pos) / len(pos), sum(neg) / len(neg)
    candidates = sorted(set(pos + neg))
    cuts = [(candidates[i] + candidates[i + 1]) / 2 for i in range(len(candidates) - 1)]
    cuts = cuts or [(mean_pos + mean_neg) / 2]
    best = max(
        cuts,
        key=lambda t: (sum(1 for s in pos if s >= t) + sum(1 for s in neg if s < t)),
    )
    correct = sum(1 for s in pos if s >= best) + sum(1 for s in neg if s < best)
    return {
        "mean_pos": mean_pos,
        "mean_neg": mean_neg,
        "separation": mean_pos - mean_neg,
        "threshold": best,
        "accuracy": correct / (len(pos) + len(neg)),
        "n_pos": len(pos),
        "n_neg": len(neg),
    }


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
    questions, negatives = load_eval(path)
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

    # Abstention: top dense similarity on in-domain vs out-of-domain questions.
    pos_sims = [s for q in gradeable if (s := _top_similarity(retriever, q.q)) is not None]
    neg_sims = [s for q in negatives if (s := _top_similarity(retriever, q)) is not None]
    abstention = _best_threshold(pos_sims, neg_sims)
    # Performance at the threshold actually shipped (config.ABSTAIN_THRESHOLD), not just the best-fit
    # one: false_abstain = in-domain questions it would wrongly refuse; false_answer = out-of-domain
    # ones it would wrongly answer. This is what the running system does, so it is what to watch.
    configured = None
    if pos_sims or neg_sims:
        false_abstain = sum(1 for s in pos_sims if s < ABSTAIN_THRESHOLD)
        false_answer = sum(1 for s in neg_sims if s >= ABSTAIN_THRESHOLD)
        configured = {
            "threshold": ABSTAIN_THRESHOLD,
            "false_abstain": false_abstain,
            "false_answer": false_answer,
            "n_pos": len(pos_sims),
            "n_neg": len(neg_sims),
        }
        if abstention:
            abstention["configured"] = configured

    log(f"\nEvaluated {len(gradeable)} questions ({len(ungradeable)} ungradeable, gold page not indexed).\n")
    header = f"{'mode':9}" + "".join(f"  recall@{k:<3}" for k in ks) + "   MRR"
    log(header)
    log("-" * len(header))
    for mode in modes:
        s = scores[mode]
        log(f"{mode:9}" + "".join(f"   {s.recall[k]:.2f}   " for k in ks) + f"  {s.mrr:.3f}")

    if abstention:
        a = abstention
        log(f"\nAbstention ({a['n_pos']} in-domain vs {a['n_neg']} out-of-domain questions):")
        log(f"  top cosine similarity   in-domain {a['mean_pos']:.3f}   out-of-domain {a['mean_neg']:.3f}   gap {a['separation']:.3f}")
        log(f"  best threshold {a['threshold']:.3f} splits them with accuracy {a['accuracy']:.2f}")
    if configured:
        c = configured
        log(f"  at the configured threshold {c['threshold']:.2f}: "
            f"{c['false_abstain']}/{c['n_pos']} in-domain wrongly refused, "
            f"{c['false_answer']}/{c['n_neg']} out-of-domain wrongly answered")
    elif negatives:
        log("\nAbstention: could not score (no in-domain or no out-of-domain similarities).")

    if per_question:
        misses = {q: r for q, r in per_question.items() if r is None}
        if misses:
            log("\nHybrid misses (gold not in top %d):" % top)
            for q in misses:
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
        "abstention": abstention,
        "hybrid_ranks": per_question,
    }


def run_eval(store: Store, embedder: Embedder | None = None, out_json: Path | None = None, **kw) -> dict:
    result = evaluate(store, embedder or Embedder(), **kw)
    if out_json:
        out_json.write_text(json.dumps(result, indent=2))
        print(f"\nWrote {out_json}")
    return result
