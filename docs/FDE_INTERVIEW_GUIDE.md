# AI Forward Deployed Engineer: interview and skills guide

This guide uses this repository as the practice ground. Each skill or production issue below points to
where the repo already shows it, or names an exercise that extends the repo so you can practise it.

How to read the status column used throughout:

| Status | Meaning |
|---|---|
| In repo | The code already does this; read it until you can explain every line |
| Partial | A simple version exists; the exercise makes it production-grade |
| Not yet | Nothing in the repo; the exercise adds it |

---

## 1. What an AI FDE does, and what interviews probe

This is a general picture. Interview loops differ by company and by team, so read the specific job
posting and ask the recruiter what each round covers.

An AI forward deployed engineer sits between a product (models, APIs, a platform) and a customer who
needs it to work on their data, in their environment, under their constraints. The work is roughly:

- understand a customer problem that arrives vague ("we want a chatbot over our documents")
- build a working prototype quickly, then harden what survives contact with real data
- debug failures across the whole stack: data, retrieval, prompts, model behaviour, infrastructure
- explain trade-offs to people who are not engineers, and feed what you learn back to the product team

Rounds you are likely to meet, in some combination:

| Round | What it usually probes | How this repo helps |
|---|---|---|
| Coding (Python) | Clean, working code under time pressure: parsing, data structures, an API client, a small pipeline | `rag_kb/chunking.py`, `rag_kb/http.py` are the size and style of typical exercises |
| System design for an LLM application | Can you design ingestion, retrieval, generation, evaluation and operations, and name the trade-offs | The whole pipeline, `docs/ARCHITECTURE.md`, and section 3 below |
| Customer or scenario round | A vague or changing request; do you ask good questions, scope, and communicate | Section 5 exercises |
| Take-home or live build | Build something small end to end and defend the decisions | This project is exactly that; `docs/DIFFICULTIES.md` is the "what went wrong" story |
| Debugging round | Given a broken system or a bad answer, find the cause methodically | Section 3 table, used as a checklist |
| Behavioural | Ownership, conflict, ambiguity, a failure you learned from | Section 5 |

---

## 2. Python skills

### 2.1 Core language and data structures

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| Dicts, sets, sorting, comprehensions | You pick the right structure without thinking and can state the complexity | Reciprocal rank fusion in `rag_kb/retrieval.py` (rank dicts, set union, sort by key) | In repo | Rewrite `Retriever.search` from memory in 15 minutes |
| String and text processing, regex | You can write and explain a regex, and know when not to use one | `build_keyword_re` in `rag_kb/config.py`; heading and fence detection in `rag_kb/chunking.py` | In repo | Add support for Setext headings (`Title` followed by `====`) to `split_sections` |
| Generators and iterators | You know why streaming code yields instead of returning a list | `answer_stream` in `rag_kb/generate.py` | In repo | Make `Embedder.embed_documents` yield batches so a huge document never sits fully in memory |
| State machines over lines | You can parse semi-structured text with explicit state | `split_sections`, `split_blocks` (the `in_fence` flag), `wiki_extract_to_markdown` in `rag_kb/parsing.py` | In repo | Keep Markdown tables in one block the way code fences are kept |
| Hashing and identity | You can explain content-addressing and why it enables caching | `content_hash` in `rag_kb/parsing.py`, `Chunk.hash` in `rag_kb/chunking.py` | In repo | Explain out loud why the hash is taken over cleaned text, not raw HTML |
| Error handling | Narrow `except`, deliberate choice of what stops a run and what does not | Per-page `try` in `index_source` (`rag_kb/indexer.py`); exception chain in `rag_kb/generate.py` | In repo | Add a custom `ExtractionError` and separate it from network errors in the run statistics |
| Complexity reasoning | You can say what breaks first as data grows | Brute-force `matrix @ query` in `rag_kb/retrieval.py` | In repo | Measure search latency at 1k, 10k, 100k synthetic chunks and write down the curve |

### 2.2 Typing, dataclasses, validation

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| Type hints | Signatures are typed; you use `X | None`, generics, `Callable`, `Iterator` correctly | Every module | In repo | Add `mypy` or `pyright` to the dev dependencies and fix what it reports |
| `dataclasses` | You know `field(default_factory=...)`, `asdict`, properties, and when a dataclass beats a dict | `DocRef`, `FetchResult` (`rag_kb/crawlers.py`), `RunStats` (`rag_kb/indexer.py`), `Hit` (`rag_kb/retrieval.py`) | In repo | Make `Chunk` frozen and explain what that buys |
| Pydantic and schema validation | You validate external input (config, API payloads, model output) at the boundary | `load_config` in `rag_kb/config.py` reads YAML with no validation | Not yet | Replace the raw YAML dicts with pydantic models so a typo in `sources.yaml` fails with a clear message |
| Enums and literals | No stringly-typed status values | `FetchResult.status` is a plain string | Partial | Change it to `Literal["ok", "not_modified", "gone", "error"]` or an `Enum` |

### 2.3 HTTP, concurrency, async

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| HTTP fundamentals | Status codes, redirects, headers, content types, caching validators | `rag_kb/http.py` (`ETag`, `If-None-Match`, `Last-Modified`, 304, 404/410, 429) | In repo | Explain the difference between a 304 and an unchanged content hash, and why the indexer uses both |
| Retries and backoff | Exponential backoff, `Retry-After`, which errors are retryable, idempotency | `PoliteClient.get` | In repo | Add jitter to the backoff and explain why it matters with many workers |
| Rate limiting | You can implement a per-host limiter and explain token buckets | `PoliteClient._wait` (minimum interval per host) | Partial | Replace it with a token bucket that allows short bursts |
| Politeness and robots.txt | You know the rules of crawling someone else's site | `PoliteClient.allowed` | In repo | Honour `Crawl-delay` when a site sets it |
| `asyncio` | You can convert blocking I/O to async and bound concurrency with a semaphore | Everything is synchronous by design | Not yet | Write an async `PoliteClient` with `httpx.AsyncClient` and fetch the four sources concurrently while keeping the per-host limit |
| Threads vs processes vs async | You can say which fits I/O-bound and CPU-bound work, and what the GIL changes | Embedding is CPU-bound, crawling is I/O-bound | Not yet | Run the four crawlers in a `ThreadPoolExecutor` and explain why the SQLite writes still need care |

### 2.4 Data handling: SQL, SQLite, numpy

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| SQL | Joins, aggregates, indexes, upserts, parameterised queries | `rag_kb/store.py` (`ON CONFLICT ... DO UPDATE`, `GROUP BY`, joins across three tables) | In repo | Write a query listing documents not changed in 90 days, with their chunk counts |
| Transactions | You can say exactly what is atomic and why | `Store.replace_document` (one `with self.db:` block swaps registry row, chunks, vectors, keyword rows) | In repo | Kill the process in the middle of an ingest and prove the index is still consistent |
| Schema design | Keys, foreign keys, cascade, what belongs in a column vs a JSON blob | `SCHEMA` in `rag_kb/store.py` | In repo | Add a `chunks.token_count` column with a migration that does not rebuild the database |
| Full-text search | BM25, tokenisers, stemming, query-syntax escaping | `chunks_fts` (FTS5, porter stemmer); term quoting in `Retriever._keyword_search` | In repo | Show a query that breaks FTS5 if terms are not quoted |
| numpy | Vectorised operations, shapes, dtypes, `argsort`, masking | `Store.load_vectors`, `Retriever._vector_search`, `_normalize` in `rag_kb/embeddings.py` | In repo | Replace `argsort` with `argpartition` for top-k and measure the difference |
| Binary serialisation | You know how vectors become bytes and back | `tobytes()` in `rag_kb/indexer.py`, `np.frombuffer` in `rag_kb/store.py` | In repo | Store vectors as float16 and measure the recall change on a small golden set |
| pandas (often asked) | Load, filter, group, join a CSV quickly | Not used | Not yet | Load the `runs` table into a DataFrame and plot chunks embedded per run |

### 2.5 Testing

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| pytest basics | Fixtures, parametrisation, `tmp_path`, clear assertions | `tests/test_pipeline.py` | Partial | Parametrise chunking tests over: empty document, only headings, one huge paragraph, code fence containing `#` |
| Fakes over mocks | You inject a fake dependency instead of patching internals | `FakeCrawler` and `FakeEmbedder` in `tests/test_pipeline.py` drive `index_source` through every incremental path, offline | Yes | Add a fake that returns `not_modified` and `gone`, and one whose `fetch` raises, and assert the stored state is untouched |
| Testing I/O boundaries | Network is never hit in unit tests | `PoliteClient` wraps `httpx` | Not yet | Use `httpx.MockTransport` to test 304, 429 with `Retry-After`, and 404 handling |
| Property and regression tests | You can state an invariant and test it | Chunking invariants | Not yet | Assert that no chunk exceeds `CHUNK_MAX_CHARS` plus the heading and that no source text is lost |

### 2.6 Packaging, environment, CLI, configuration

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| Environments and lock files | Reproducible install from a clean machine | `pyproject.toml`, `uv.lock` | In repo | Clone into a fresh directory and get to a working query using only the README |
| Project layout | A package with small, single-purpose modules | `rag_kb/` (one module per pipeline stage) | In repo | Draw the import graph and check that no arrow points "backwards" in the pipeline |
| CLI design | Subcommands, flags, help text, exit codes | `rag_kb/__main__.py` (`argparse`) | In repo | Return a non-zero exit code when a run has errors, so a scheduler can alert |
| Configuration | Config in files and environment, secrets never in code | `sources.yaml`, `RAG_KB_*` environment variables in `rag_kb/config.py` | In repo | Add a `--config` flag and document precedence: flag, environment, default |

### 2.7 Logging and observability

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| Structured logging | Levels, context fields, no `print` in library code | `log: Callable[[str], None] = print` in `rag_kb/indexer.py` | Partial | Switch to the `logging` module with JSON output and a run id on every line |
| Run metrics | Counters you can alert on | `RunStats` persisted to the `runs` table | In repo | Add duration per stage (discover, fetch, embed, write) to `RunStats` |
| Tracing a request | You can reconstruct why one answer was produced | `Hit` carries `vector_rank`, `keyword_rank`, `similarity` | Partial | Log every query with retrieved chunk ids, ranks, model, token usage and latency to a `queries` table |

### 2.8 LLM SDK usage

| Skill | Interview-ready means | Where in this repo | Status | Practice exercise |
|---|---|---|---|---|
| Messages API basics | System prompt vs user turn, `max_tokens`, reading content blocks, stop reasons | `rag_kb/generate.py` | In repo | Explain what each `stop_reason` handled there means for the user |
| Streaming | You stream to the UI and still get the final message object | `client.beta.messages.stream` with `text_stream` and `get_final_message()` | In repo | Show time to first token and total time in the UI |
| Typed error handling | Most-specific-first exception chain, no string matching | `answer_stream` | In repo | Add a distinct message for `BadRequestError` (for example, context too long) |
| Retries | You know what the SDK already retries and do not double-wrap it | SDK default retries are relied on | In repo | Set `max_retries` explicitly and explain worst-case wall-clock time with the timeout |
| Token and cost accounting | You read `usage`, estimate cost before sending, and budget context | Not recorded | Not yet | Record `final.usage` per query; show cost per answer; cap the context by token count using the token-counting endpoint |
| Prompt caching | You know caching is a prefix match and what invalidates it | System prompt is stable; no cache breakpoints | Not yet | Add a cache breakpoint on the system prompt and verify `cache_read_input_tokens` on the second call |
| Structured outputs | You get schema-valid JSON from a model and validate it | Not used | Not yet | Add a query-rewriting step that returns `{"queries": [...]}` through structured output |
| Tool use | You can define a tool, run the loop, return results | Retrieval is always called by code, never by the model | Not yet | Expose `search` as a tool so the model decides when and what to search (agentic RAG), then compare answers with the fixed pipeline |
| Citations | Answers are traceable to sources | `[n]` markers by prompt instruction | Partial | Use the API's search-result content blocks with citations so each claim carries a verifiable span |
| Prompt design | Clear role, grounding rules, behaviour when context is missing | `SYSTEM` in `rag_kb/generate.py` | In repo | Write three variants and compare them on ten fixed questions |

---

## 3. Production issues for RAG and LLM systems

"POC" says what this repository does today.

### 3.1 Ingestion

| Symptom | Likely cause | How to detect | Mitigation | POC |
|---|---|---|---|---|
| A source suddenly returns nothing, or 403/429 | Bot protection, changed robots rules, rate limit, IP block | Per-source error counts; discovered count drops against the last run | Identify yourself, slow down, use official APIs or feeds, ask for permission; never evade blocks | Partial: robots check, per-host delay, backoff, failed discovery leaves the index untouched (`rag_kb/http.py`, `rag_kb/indexer.py`) |
| Pages index as empty or as a cookie banner | Content rendered by JavaScript | Extracted length far below page size; `MIN_DOC_CHARS` rejections | Prefer Markdown twins, `llms.txt`, APIs; headless browser as a last resort | Partial: Markdown and API paths preferred (`rag_kb/crawlers.py`); no headless browser |
| Chunks fill with navigation, footers, "related posts" | Site layout changed; extractor heuristics now wrong | Sudden change in average chunk length; identical text across many documents | Per-source extraction tests on saved fixtures; boilerplate fingerprinting | Not handled beyond the generic extractor in `rag_kb/parsing.py` |
| Same content appears several times in results | URL variants, mirrored pages, `.md` twin and HTML page both indexed | Duplicate `content_hash` across documents; near-identical top hits | Canonicalise URLs; deduplicate by content hash; near-duplicate detection | Partial: `_canonical` in `rag_kb/crawlers.py`; no cross-document deduplication |
| Deleted or retracted pages still get cited | No deletion handling | Compare the registry with fresh discovery | Tombstones; delete after confirmation; guard against a broken discovery wiping the index | Handled: two-run rule and the 50 percent guard in `rag_kb/indexer.py` |
| One bad page aborts the whole run | Unhandled exception in the loop | Run ends early; later sources are stale | Isolate failures per document; retry next run; record the error | Handled: per-page `try`, `error_details` in the `runs` table |
| Re-embedding everything on every run | No change detection | Embedding count per run equals corpus size | Version hints, conditional GET, content and chunk hashes | Handled: the four-step ladder in `rag_kb/indexer.py` |
| Every page looks "changed" every run | Volatile boilerplate (timestamps, counters) in the hashed text | High update count with tiny diffs | Hash cleaned main content; strip volatile parts | Partial: hash is over extracted text, which removes most page chrome |
| Mid-run crash leaves half-written state | Writes to several stores without a transaction | Chunk count does not match the registry; keyword and vector results disagree | One transactional store, or an outbox and reconciliation job | Handled: single SQLite transaction per document (`Store.replace_document`) |

### 3.2 Chunking and retrieval quality

| Symptom | Likely cause | How to detect | Mitigation | POC |
|---|---|---|---|---|
| The right document is retrieved but the wrong part | Chunks too large or too small, or split mid-thought | Golden set: document-level recall high, chunk-level recall low | Structure-aware chunking, overlap, tune sizes against an eval set | Partial: heading-aware packing and overlap in `rag_kb/chunking.py`; sizes not tuned by evaluation |
| A chunk is meaningless alone ("it improves on this by...") | Context lost when the chunk left its document | Read random chunks in isolation | Heading-path prefix; model-written context per chunk (contextual retrieval); parent-document retrieval | Partial: heading path is prefixed (`Chunk.text`); no generated context |
| Answers quote outdated information | Stale index, or old and new versions both present | Age of `last_checked`; freshness shown beside each answer | Scheduled incremental runs; expose dates to the model; prefer newer documents | Partial: incremental ingest exists and `last_changed` is passed to the model; not scheduled |
| Exact terms (error codes, product names, acronyms) are missed | Dense retrieval alone blurs rare tokens | Compare vector, keyword and hybrid modes on such queries | Hybrid search with rank fusion | Handled: `rag_kb/retrieval.py` |
| Paraphrased questions miss | Keyword search alone; vocabulary mismatch | Same comparison, reversed | Dense retrieval; query rewriting or expansion | Partial: dense side handles it; no query rewriting |
| Top results are related but not the best | First-stage retrieval optimises recall, not precision | Recall at 30 high, precision at 5 low | Cross-encoder reranker over the candidates | Not handled |
| Multi-part or comparative questions get half an answer | A single query cannot retrieve for both parts | Per-question failure analysis | Query decomposition; agentic retrieval with a search tool | Not handled |
| Search quality collapses after an upgrade | Embedding model changed; old and new vectors mixed | Similarity scores shift; model name in metadata differs | Version the index; re-embed everything; blue-green index swap | Handled simply: model name stored, full re-embed on change (`run_ingest`); no blue-green swap |
| Query embeddings underperform | Query and passage encoded the same way for a model trained with a query prefix | Recall improves when the prefix is added | Use the model's query mode | Handled: `embed_query` in `rag_kb/embeddings.py` |
| Long chunks are silently truncated by the embedder | Chunk exceeds the model's token limit | Count tokens per chunk | Size chunks in tokens, not characters | Partial: character limits approximate the 512-token limit; dense code or tables can exceed it |

### 3.3 Generation

| Symptom | Likely cause | How to detect | Mitigation | POC |
|---|---|---|---|---|
| Confident answer not supported by the sources | Retrieval returned nothing relevant; model filled the gap | Faithfulness evaluation; citation checks | Instruct the model to say when context is insufficient; similarity threshold; show sources | Partial: prompt rule and visible sources; no threshold, no evaluation |
| Answer ignores the provided context | Context buried, too long, or contradicting the model's prior | Answers lack citations | Fewer and better chunks; clear delimiters; rerank | Partial: numbered, tagged excerpts in `build_context` |
| Retrieved text hijacks the model ("ignore previous instructions") | Prompt injection through indexed content | Red-team documents in the corpus; output monitoring | Mark retrieved text as data; least-privilege tools; never let retrieved text trigger actions unreviewed | Partial: the prompt declares excerpts are reference material; the model has no tools, which limits the damage |
| Request declined | Safety classifier or model refusal | `stop_reason == "refusal"` | Handle the stop reason; fallback model; clear message to the user | Handled in `rag_kb/generate.py` |
| Answer stops mid-sentence | Output limit reached | `stop_reason == "max_tokens"` | Raise the limit; stream; tell the user | Handled |
| Citations point to the wrong excerpt | Citation by instruction is not verified | Spot checks; automated span matching | API-level citations; post-hoc verification | Not handled |
| Format drifts between runs | Free-text output parsed by code | Parser failures | Structured outputs with a schema | Not applicable yet (output is prose) |
| Different answers to the same question | Sampling, changed retrieval set, model update | Regression suite on fixed questions | Pin model version; evaluate on every change | Not handled |

### 3.4 Operations

| Symptom | Likely cause | How to detect | Mitigation | POC |
|---|---|---|---|---|
| Slow answers | Large context, slow model, cold embedder, no streaming | Per-stage timing; time to first token | Stream; cache; smaller context; rerank then trim; keep models warm | Partial: streaming; embedder cached in the app; no timings recorded |
| Bill grows faster than usage | Too many or too large chunks per query; no caching; expensive model for easy queries | Tokens and cost per query | Token budgets, prompt caching, effort and model tuning measured on an eval set | Not handled |
| 429s under load | Provider rate limits | Error rate by status code | Backoff, queueing, concurrency limits, request higher limits | Partial: SDK retries only |
| Keyword and vector results disagree about what exists | Dual writes to separate stores drifted apart | Reconciliation counts | Single transactional store, or idempotent writes plus a reconciler | Handled by design: one SQLite file |
| "database is locked", or readers see stale data | Concurrent writer and readers on SQLite | Lock errors; index version not advancing in readers | WAL mode; a single writer; move to a server database when there are several writers | Partial: WAL and `index_version` refresh in `Retriever._refresh`; nothing prevents two ingests running at once |
| Search slows as the corpus grows | Brute-force similarity is linear; all vectors held in memory | Latency against chunk count; memory use | Approximate nearest neighbour index (HNSW, IVF), quantisation, a vector database | Not handled: fine at this size, stated as a limit |
| A "small" prompt or chunking change makes answers worse and nobody notices | No evaluation set, no regression gate | Only user complaints | Golden questions, retrieval and answer metrics in CI | Not handled; first item on the roadmap below |
| Nobody knows the nightly ingest has been failing | No monitoring or alerting | Age of the last successful run | Exit codes, alerts on errors and on staleness, a dashboard | Partial: `runs` table and the stats command; no alerting |
| Cannot reproduce a bad answer | Query, retrieved chunks and prompt were not logged | Missing trace | Log query, chunk ids, model, prompt version, usage | Not handled |

### 3.5 Security, privacy, compliance

| Symptom | Likely cause | How to detect | Mitigation | POC |
|---|---|---|---|---|
| Personal data appears in answers | Personal data was indexed | Scans at ingestion; audits | Classify and redact at ingestion; retention and deletion process | Not applicable to this public corpus; not handled |
| A user sees content they should not | No per-document access control at retrieval | Permission tests with two users | Store access metadata per chunk; filter before ranking, never after generation | Not handled (single user); the `sources` filter in `rag_kb/retrieval.py` shows where a permission filter would go |
| API key leaked | Key in code, logs or the repository | Secret scanning | Environment or a secret store; rotate; least privilege | Handled: no key in code; credentials come from the environment |
| Complaint from a site owner | Crawling against robots rules or terms; redistributing content | Review before adding a source | Respect robots and licences; identify the crawler; keep crawled content out of public repositories | Partial: robots respected, crawled data is not committed; licence review is manual |
| Customer data sent to a third party unexpectedly | Hosted embedding or generation API in the path | Data-flow diagram | Local models where required; contractual and retention review | Partial: embeddings are local; questions and retrieved excerpts go to the generation API |
| The model performs an unwanted action | Tools with broad permissions plus injected instructions | Tool-call audit log | Human approval for side effects; scoped credentials | Not applicable: no tools |

---

## 4. Technical skills roadmap beyond Python

Follow the order: each step makes the next one measurable. Tick items as you finish them.

### Step 1. Evaluation first

Concepts: golden question sets, recall@k, MRR, precision@k, faithfulness and answer relevance,
LLM-as-judge and its pitfalls (judge bias, need for human-checked samples), regression testing.

- [ ] Write 30 to 50 questions with the URL (and ideally the heading) that should answer each
- [ ] Add `rag_kb/evals.py` that reports recall@k and MRR for vector, keyword and hybrid modes
- [ ] Add an answer-quality check on a subset: is each claim supported by the cited excerpt
- [ ] Record results in a file per commit so you can show a before-and-after table

### Step 2. Retrieval quality

Concepts: BM25 and its parameters, dense retrieval and embedding model choice, hybrid fusion (RRF,
weighted), cross-encoder reranking, query rewriting and expansion, HyDE, multi-query, metadata filters,
contextual retrieval, parent-document and sentence-window retrieval, chunk size trade-offs.

- [ ] Sweep chunk size and overlap in `rag_kb/config.py` and `rag_kb/chunking.py`; keep the best by eval
- [ ] Add a reranker over the 30 candidates in `Retriever.search`; measure precision@5 and latency
- [ ] Add contextual chunk descriptions: one short model-written sentence situating each chunk in its document, prepended before embedding and keyword indexing; measure the change
- [ ] Add query rewriting with structured output; measure on multi-part questions
- [ ] Try a second embedding model and use the existing "model changed" path in `run_ingest`

### Step 3. Vector stores and approximate search

Concepts: exact vs approximate nearest neighbour, HNSW (graph, `M`, `ef`), IVF (clusters, `nprobe`),
product and scalar quantisation, the recall, latency and memory triangle, pre-filtering vs
post-filtering, when a dedicated vector database is worth it.

- [ ] Put an interface around `Store.load_vectors` and `Retriever._vector_search`
- [ ] Implement a second backend (for example sqlite-vec, LanceDB, Qdrant or pgvector)
- [ ] Measure ANN recall against the brute-force result as ground truth
- [ ] Write down what you had to give up: single-transaction updates across text and vectors

### Step 4. LLM application patterns

Concepts: workflows vs agents and when each fits, tool use and the agent loop, structured outputs,
prompt caching, context budgeting, conversation memory, citations, guardrails, prompt injection
defences, fallbacks, cost and latency levers.

- [ ] Add token usage and cost per query to the UI
- [ ] Add prompt caching and verify cache reads
- [ ] Build the agentic variant: `search` as a tool, the model decides how many searches to run; compare quality, cost and latency with the fixed pipeline using Step 1
- [ ] Add multi-turn chat with follow-up questions rewritten into standalone queries
- [ ] Plant a prompt-injection document in a test corpus and record what happens

### Step 5. Deployment and operations

Concepts: containers, environment configuration, secrets, CI, scheduled jobs, health checks, logs,
metrics, alerting, rollbacks, basic cloud building blocks (compute, object storage, managed database,
identity and access).

- [ ] Write a `Dockerfile` for the app and one for the ingest job
- [ ] Add CI that runs lint, tests and the retrieval eval on every push
- [ ] Schedule the incremental ingest (cron or a workflow scheduler) with a lock so two runs cannot overlap
- [ ] Alert when the last successful run is older than a threshold
- [ ] Deploy the app somewhere reachable and write the runbook: how to redeploy, roll back, rotate the key

### Step 6. Data engineering basics

Concepts: idempotent pipelines, incremental vs full loads, change data capture, backfills, schema
migrations, data quality checks, lineage, orchestration.

- [ ] Add data-quality checks after each run (empty chunks, duplicate hashes, average length drift)
- [ ] Add a new source type (PDF or a Git repository of Markdown) behind the `Crawler` interface in `rag_kb/crawlers.py`
- [ ] Add a migration mechanism to `rag_kb/store.py` instead of `CREATE TABLE IF NOT EXISTS` only

### Step 7. Security and governance

Concepts: authentication and authorisation, document-level access control in retrieval, PII handling,
audit logs, data residency and retention, threat modelling for LLM applications.

- [ ] Add an `access_group` column per document and enforce it in both retrievers
- [ ] Add a login to the app and an audit log of queries
- [ ] Write a one-page threat model for this system

---

## 5. Soft skills

| Skill | What good looks like | Practise it with this project |
|---|---|---|
| Discovery and scoping | You ask who the users are, what a good answer looks like, what data exists, what must not happen, and how success is measured, before proposing anything | Write the ten questions you would ask a customer who says "we want this over our internal wiki". Then answer them for yourself as the customer of this project |
| Explaining trade-offs to non-engineers | One sentence per option: what it gives, what it costs, your recommendation | Explain hybrid search, chunk size, and "why not just put everything in the prompt" to a non-technical friend in two minutes each, without jargon |
| Working under ambiguity | You state assumptions, pick a reversible default, and move | The original request named sources but not which pages. Write down the assumptions made in `sources.yaml` and which would change first with a real customer |
| Demoing | A demo tells a story: problem, working path, one honest limitation, next step | Record a five-minute demo of the app: ask a question, show sources, edit `sources.yaml`, run an incremental update, ask again |
| Writing: design docs | One page: context, goals and non-goals, design, alternatives rejected, risks | Write a one-page design doc for "add a reranker", before building it |
| Writing: incident reports | Timeline, impact, root cause, what detected it, fixes, without blame | Turn one entry of `docs/DIFFICULTIES.md` into a postmortem |
| Saying no and managing scope | You offer a smaller version now and a path to the rest, with reasons | Write a reply to: "Can it also crawl the whole of Wikipedia by Friday?" |
| Debugging in someone else's environment | You gather facts first (versions, logs, a minimal reproduction) and change one thing at a time | Have someone else clone the repo on another machine and fix whatever breaks using only what they can tell you |
| Ownership | You notice the problem nobody assigned, close the loop, and say what is not done | Keep `docs/DIFFICULTIES.md` honest: every known limitation listed, each with an owner (you) and a next step |
| Prioritisation | You can say what you would do with one more day, one more week, and why | Rank the Step 1 to 7 items by value to a hypothetical customer and defend the top three |
| Feedback to product teams | Specific, reproducible, with the customer impact | Write a short issue for any library used here as if reporting a real friction point |
| Estimation and status | You give ranges, name the main risk, and update early | Estimate the reranker task before starting; compare afterwards |

For behavioural questions, prepare three or four stories in the form: situation, what you decided and
why, what happened, what you would change. This project gives you at least: a design trade-off, a bug
you tracked down, a scope decision, and a limitation you chose to document rather than hide.

---

## 6. Interview questions

### 6.1 Questions this project lets you answer from experience

| Question | Where the answer is |
|---|---|
| Walk me through a RAG pipeline you built | `docs/ARCHITECTURE.md`; one module per stage in `rag_kb/` |
| How do you keep an index fresh without re-processing everything | The four-step ladder at the top of `rag_kb/indexer.py` |
| How do you detect that a web page changed | Version hints, ETag and Last-Modified in `rag_kb/http.py`, content hash in `rag_kb/parsing.py` |
| How do you handle deleted documents | Two-run rule and discovery guard at the end of `index_source` |
| What happens if the crawler crashes halfway | `Store.replace_document` is one transaction per document; failed pages are retried next run |
| How do you chunk documents, and why that way | Module docstring and `chunk_document` in `rag_kb/chunking.py` |
| Why hybrid search; how do you combine scores | RRF in `Retriever.search`; ranks are comparable, raw scores are not |
| Why did you not use a vector database | Single-file transaction, corpus size, brute force is exact; see `rag_kb/store.py` docstring and the scaling row in 3.4 |
| What changes when you swap the embedding model | `run_ingest` clears and re-embeds; vectors from different models are not comparable |
| How do you crawl responsibly | `PoliteClient`: identity, robots.txt, per-host delay, backoff |
| Why are the crawlers not LLM agents | Docstring of `rag_kb/crawlers.py`: the pages are at known places, so code is cheaper and more reliable |
| How do you reduce hallucination | Grounding rules and citations in `SYSTEM`, sources shown to the user; be clear that this is not measured yet |
| How do you handle LLM API failures | Exception chain, refusal and truncation handling in `rag_kb/generate.py` |
| How would you test this pipeline | Dependency injection in `index_source`; fakes for crawler and embedder |
| What was hardest | `docs/DIFFICULTIES.md` |
| What would you do next, and in what order | Section 4 of this guide |

### 6.2 Questions it does not yet let you answer from experience

- How do you know retrieval is good? What are your recall@k and MRR? (Step 1)
- How much did reranking or contextual retrieval help on your data? (Step 2)
- How does it behave at ten million chunks? Which ANN index and parameters? (Step 3)
- What does a query cost, and how did you bring that down? (Step 4)
- How does the model decide when to search? Agent or workflow, and why? (Step 4)
- How is it deployed, monitored and rolled back? (Step 5)
- How do you enforce per-user document permissions? (Step 7)
- How do you handle PDFs, tables, images and scanned documents? (Step 6)
- How do you serve many concurrent users and several writers? (Steps 3 and 5)
- Tell me about a time a customer changed the requirements. (Section 5: only real collaboration gives you this one; a study partner playing the customer is the closest practice)
