# Target architecture and technical thinking

[ARCHITECTURE.md](ARCHITECTURE.md) describes the system as it is built. This document describes
where it should go to become a knowledge base that refreshes itself and can be trusted, the
reasoning behind that design, the assumptions it rests on, and the specific errors that would make
us change the chunking or the indexing.

Statements here are of three kinds, and are labelled where it matters:

- **Measured**: observed on the current index (76 pages, 2,054 chunks, laptop CPU).
- **Assumed**: believed but not tested. Each assumption has a check that would prove it wrong.
- **Planned**: not built yet.

## 1. Target architecture

```
                      +--------------------- scheduler (hourly / daily per source) ---------------------+
                      |                                                                                 |
                      v                                                                                 |
  sources.yaml --> DISCOVER --> FETCH --> PARSE --> CHUNK --> EMBED --> STAGE --> EVALUATE --> PUBLISH  |
                   sitemaps,    polite,   per-      token-    local or  new       golden set   swap in  |
                   llms.txt,    cached    source    sized,    hosted    version   must not     atomically
                   feeds, API   raw copy  checks    typed     model     beside    regress                |
                      |            |                                    live one      |                  |
                      |            v                                                  v                  |
                      |        raw page archive                              alert on failure -----------+
                      v        (re-process without re-crawling)
               relevance check
               on page content

                                        +---------------- INDEX ----------------+
                                        | documents | chunks | vectors | keyword |
                                        +---------------------------------------+
                                                          ^
                                                          |
  question --> rewrite (optional) --> vector search --+   |
                                  --> keyword search --+--> fuse --> rerank --> threshold --> generate --> answer
                                                                              "nothing        with cited
                                                                               relevant"      spans
                                                                                  |
                                                                                  v
                                                                         query log (question, chunks,
                                                                         ranks, answer, feedback)
```

### What changes from the POC, and why

| Component | POC (built) | Target (planned) | Reason |
|---|---|---|---|
| Trigger | manual command or button | scheduler with a lock per source | freshness must not depend on someone remembering |
| Discovery | keywords on URL / index title | plus feeds and a relevance check on page content | keyword matching admits off-topic pages and misses relevant ones (DIFFICULTIES 2) |
| Raw pages | discarded after parsing | archived on disk, keyed by URL and fetch time | a parsing or chunking change can be re-run without re-crawling four websites |
| Chunk size | characters (1,200 target) | tokens of the embedding model | 9.4% of chunks exceed the model's input limit (section 4, C1) |
| Publish | each page written straight to the live index | build beside the live index, evaluate, then swap | a bad refresh must not reach the query side |
| Evaluation | none | golden question set scored on every refresh and code change | nothing else in this table can be judged without it |
| Ranking | rank fusion, top k, **relevance threshold (abstention) — done** | plus a cross-encoder reranker | a relevance threshold now abstains on out-of-domain questions (DIFFICULTIES 17); a reranker is the remaining step |
| Citations | `[n]` by prompt instruction | spans verified against the source text | a number in brackets does not prove the sentence is supported |
| Observability | run table | alerts, per-source freshness, query log | failures are silent today |
| Storage | one SQLite file, brute-force search | unchanged until a trigger in section 5 fires | see assumption A7 |

The order of work is: evaluation set, scheduler and alerts, token-based chunking, raw archive,
staged publish, reranker and threshold. Storage changes come last and only on evidence.

## 2. Technical thinking

These are the principles the design follows. Each one is a position that could have gone the other
way, so each says what it costs.

**1. The index is the product; the pipelines are replaceable.** Ingestion and query share nothing
except the index. Any stage can be rewritten as long as what lands in the index keeps its shape.
Cost: the index schema is the hardest thing to change, so it deserves the most thought.

**2. Detect change at the cheapest level that can prove it.** Version hint, then HTTP validator,
then text hash, then chunk hash. Cost: four mechanisms to keep correct instead of one. Measured
payoff: a refresh with nothing changed takes about 40 seconds and embeds nothing; the first build
took about three minutes for three of the four sources.

**3. Prefer structure the author gave over structure we guess.** Headings, sitemaps, `llms.txt`
indexes, revision ids and Markdown twins are all information the publisher already produced. Using
them beats inferring the same thing with a model. Cost: every source needs its own configuration.

**4. Deterministic before model-driven.** Crawlers are programs, not LLM agents; relevance is a
keyword filter before it is a classifier. A model is added only where a rule has been shown to
fail. Cost: rules are brittle at the edges, and we accept some wrong pages until that is measured.

**5. One store until two are forced on us.** Text, vectors and the keyword index in one SQLite file
give atomic updates for free. Cost: brute-force search and a single writer.

**6. Deleting needs more evidence than adding.** A wrongly added page costs a little noise. A wrong
deletion, repeated across a broken sitemap, empties the index. Cost: removed pages stay searchable
for one extra run.

**7. Every identity is derived from content.** Chunk identity is the hash of its text, so an
unchanged chunk keeps its vector through any re-processing. Cost: anything that touches the text,
even a title fix, changes identity and forces a re-embed (458 chunks after the title fix).

**8. No tuning without a measurement.** Chunk sizes, the fusion constant and `k` are currently
defaults, not results. Until the evaluation set exists, they stay as they are.

## 3. Assumptions

If an assumption is wrong, the design choice that depends on it is wrong too. The last column says
how to find out.

### About the sources

| # | Assumption | Depends on it | How it would be proven wrong |
|---|---|---|---|
| A1 | The sites keep publishing sitemaps, `llms.txt` indexes and Markdown twins, and keep allowing crawlers in robots.txt | deterministic crawlers, no headless browser | discovery count for a source drops sharply, or fetches return 403 |
| A2 | The main text is in the HTML the server sends, not rendered by JavaScript | `trafilatura` extraction | extracted text is far shorter than the page; rejections under 300 characters rise |
| A3 | A URL identifies one page for its lifetime | change detection, deletion logic | many pages "deleted" and "new" in the same run with the same content hash |
| A4 | Revision ids, `<lastmod>` and ETags do not stay the same when the text changes | skipping fetches at steps 1 and 2 | a periodic `--full` run finds changed text on pages the normal run skipped |
| A5 | Pages change rarely compared with how often we check | cost of each refresh is near zero | update counts per run stay high; pages re-embed on most runs |

### About the content

| # | Assumption | Depends on it | How it would be proven wrong |
|---|---|---|---|
| A6 | Headings mark topic boundaries | splitting at headings, heading-path prefix | chunks that mix unrelated topics, or one topic spread over many small sections |
| A7 | The corpus stays in the thousands of chunks (2,054 now) | brute-force search, SQLite, loading all vectors in memory | chunk count past roughly 100k, or query latency above what feels instant |
| A8 | About four characters per token | sizing chunks in characters | **already wrong for code-heavy pages** (section 4, C1) |
| A9 | The content is English prose with some code | English-only embedding model, Porter stemming in the keyword index | non-English pages or heavy code content in the sources |
| A10 | Keywords in a URL or index title indicate that a page is about RAG | discovery filter | hand review of indexed titles finds off-topic pages (already seen: DIFFICULTIES 2) |

### About retrieval and use

| # | Assumption | Depends on it | How it would be proven wrong |
|---|---|---|---|
| A11 | A general-purpose small embedding model separates RAG topics well enough | `bge-small-en-v1.5` | evaluation shows the right page is found by keyword search but ranked low by vectors |
| A12 | Questions are single-topic and answerable from a handful of chunks | one retrieval pass, `k` around 6 | questions that need comparison across sources get partial answers |
| A13 | One user, one machine, no private documents | no access control, no auth, single writer | a second user, or any non-public source |
| A14 | The newest version of a page is the only one worth keeping | overwrite on update | a need to ask "what did this page say last month" |

## 4. Errors that would change the chunking

Each row is a failure that can be observed, the test that detects it, and the change it leads to.
The current method is: split at headings, pack whole paragraphs to about 1,200 characters, prefix
the heading path.

| # | Error observed | How to detect it | Decision |
|---|---|---|---|
| C1 | **Chunks longer than the embedding model can read.** The tail of the chunk is not in its vector | count tokens per chunk with the model's tokenizer | size chunks in tokens with a hard cap below the model limit |
| C2 | The right page is retrieved but the answer sits in a different chunk of it | evaluation: page-level recall high, chunk-level recall low | smaller chunks, or retrieve small chunks and send the surrounding section to the model |
| C3 | A chunk is retrieved but is unintelligible alone ("this improves on it by 35%") | read a random sample of chunks without their page | add a model-written sentence of context per chunk (contextual retrieval) |
| C4 | The answer needs two adjacent chunks and only one is retrieved | evaluation failures where the expected text straddles a boundary | larger overlap, or expand each hit with its neighbours at query time |
| C5 | Code blocks or tables cut in the middle | scan chunks for unbalanced code fences or partial table rows | treat code and tables as their own chunk type with their own size limit |
| C6 | One long page fills the top results | count distinct pages in the top k | cap chunks per page in results, or summarise long pages at index time |
| C7 | Pages without headings become a few shapeless chunks | pages where chunk count is 1-2 but text is long | fall back to semantic splitting (split where consecutive sentences stop being similar) |
| C8 | The heading path uses up the chunk's token budget | token length of the heading prefix | shorten the prefix to title plus the last one or two levels |
| C9 | Near-identical chunks appear several times in results | duplicate or near-duplicate hashes across pages | deduplicate at index time, keep one copy with several source URLs |

### What the current index shows (measured)

- **C1 was happening, now fixed.** 194 of 2,054 chunks (9.4%) exceeded 512 tokens, with about 17%
  of their tokens never seen by the embedding model; 185 were OpenAI pages, 148 contained code or
  tables. The cause was assumption A8 (OpenAI 3.5 chars/token vs Wikipedia 4.9). Chunks are now
  sized with the model's tokenizer; after re-indexing, over-512 chunks fell to 0.3% (7 of 2,090)
  and the longest chunk to 529 tokens. See DIFFICULTIES.md entry 9.
- **C8 was happening, now fixed.** The longest heading prefix was 265 tokens, over half the model's
  input; the heading path is now capped at 48 tokens (median 17).
- **The retrieval metric did not move.** recall@5 stayed 1.00 for hybrid and vector; MRR ~0.93.
  The fix embeds text that was previously truncated away, but the page-level eval is saturated and
  cannot show it. This is the measure-first discipline working as intended: the change is kept on
  correctness grounds.
- **The eval was then hardened with a non-saturating axis: separation.** Page recall cannot rank
  changes once it reads 1.00, so the eval now also reports the gap between the top dense similarity
  on in-domain questions and on eight out-of-domain ones it should not answer (in-domain 0.86,
  out-of-domain 0.54, gap 0.32; one threshold at 0.65 splits them with accuracy 1.00). That gap is
  the signal an abstention threshold (DIFFICULTIES 17) reads, and it degrades when retrieval does.
  A GitHub Actions workflow runs the suite on every PR to `main`, including a hermetic
  retrieval-quality gate (`tests/test_eval.py`, a real index over a fixture corpus) that fails on a
  recall or separation regression — so a bad retrieval change is caught before it reaches `main`.
  Chunk-level grading (C2) remains the next step when a change needs that finer signal.
- **C6 is visible but not yet judged.** "How does prompt caching work" returns six chunks from one
  page, which is correct for that question. "What is hybrid search" returns five pages in six
  results. The current eval is page-level and saturated, so it does not judge this.
- **C9 is negligible.** One duplicate chunk hash in the whole index.
- **C2, C3, C4, C5, C7 are still unknown.** The eval that exists grades at the page level, so it
  cannot see whether the answer sits in the retrieved chunk. A chunk-level eval would.

## 5. Errors that would change the indexing

"Indexing" here covers three things: how vectors are stored and searched, how keywords are indexed,
and how the index is kept up to date.

### Storage and search

| # | Error observed | How to detect it | Decision |
|---|---|---|---|
| I1 | Queries become slow as the corpus grows | query latency over time; chunk count | approximate search (HNSW) through sqlite-vec, pgvector or a vector database |
| I2 | Vectors no longer fit comfortably in memory | process memory of the app | quantise vectors (float32 to int8 or binary), or move search out of process |
| I3 | Two writers corrupt or block each other | "database is locked" errors; overlapping runs in the run table | a lock per source first; a client-server database if several machines write |
| I4 | Several users, or the app runs on more than one machine | deployment requirement, not an error | Postgres with pgvector, so text and vectors still share one transaction |
| I5 | Filters by source or date are needed on large result sets | filtered queries return too few results after an approximate search | a store that filters during the vector search, not after it |

### Retrieval quality

| # | Error observed | How to detect it | Decision |
|---|---|---|---|
| I6 | Exact terms (`cache_control`, `HNSW`) are missed | evaluation: keyword-only beats hybrid on identifier questions | weight the keyword list higher in fusion; index code identifiers without stemming |
| I7 | Paraphrased questions are missed | evaluation: vector-only beats hybrid, or both miss | a stronger embedding model, or rewrite the question before searching |
| I8 | The right chunk is in the top 30 but not in the top k | recall@30 high, recall@6 low | add a cross-encoder reranker over the fused candidates |
| I9 | The right chunk is not in the top 30 at all | recall@30 low | this is a chunking or embedding problem (section 4), not a ranking one |
| I10 | Confident answers to questions the corpus does not cover | questions with no expected source still return an answer with citations | **done:** a similarity threshold (`ABSTAIN_THRESHOLD`) abstains and returns an explicit "nothing relevant" result (DIFFICULTIES 17) |
| I11 | Old content outranks newer content on the same topic | answers citing superseded pages | store the page date per chunk and prefer newer in ranking |

### Keeping it up to date

| # | Error observed | How to detect it | Decision |
|---|---|---|---|
| I12 | Pages look changed on every run | the same pages in "updated" run after run | strip the volatile part (dates, counters) before hashing |
| I13 | Real changes are missed | a periodic `--full` run finds differences | stop trusting that source's version hint; fall through to the text hash |
| I14 | A refresh makes answers worse | evaluation score drops after a run | staged publish: build the new version beside the live one and swap only if the score holds |
| I15 | A code change leaves stale chunks | chunks whose stored text differs from re-chunking the same page | derive the pipeline version from a hash of the parsing and chunking code |
| I16 | Changing the embedding model means hours of downtime | time to rebuild all vectors | build the new index beside the old one and switch when complete |
| I17 | New pages take too long to appear | time between a page's publish date and its first index date | feeds or change APIs for news-style sources; shorter schedule for those only |

### What the current index shows (measured)

- **I1 is not happening.** A full hybrid query, including embedding the question, takes about
  38 ms (median of 20 queries). Brute-force search stays.
- **I2 is not happening.** The whole database is 13 MB.
- **I3 has happened once without damage** (two ingest runs overlapped during the build). The lock
  per source is cheap and should be added with the scheduler.
- **I15 is a known gap.** The pipeline version is bumped by hand (it was bumped for the
  token-chunking change, which re-indexed every source and reused the vectors of chunks whose text
  was unchanged).
- **I6 to I11 and I14 are still unknown.** The page-level eval is saturated (recall@5 = 1.00), so
  it cannot yet rank these; a harder eval is the prerequisite.

## 6. How a decision gets made

1. Write the failure down as a question with the page that should have answered it, and add it to
   the evaluation set.
2. Find the stage that lost the answer, working backwards: was the page crawled, was the text
   extracted, is the answer inside one chunk, was that chunk in the top 30, was it in the top k,
   did the model use it.
3. Change that stage only, and re-run the whole evaluation set, not just the failing question.
4. Keep the change if the score improves and nothing else regresses. Record it in
   [DIFFICULTIES.md](DIFFICULTIES.md) either way.

Step 2 is the reason the stages are separate modules with their own stored outputs: each one can be
inspected alone.
