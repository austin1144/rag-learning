# Architecture

This is a small retrieval-augmented generation (RAG) system: it collects pages about RAG from four
websites, indexes them, and answers questions from what it collected. It is built to be read. Each
stage is one short module, and there is no framework between you and the mechanics.

## The two pipelines

A RAG system is two separate programs that share an index.

```
INGESTION (offline, run on a schedule or on demand)

  sources.yaml
      |
      v
  discover ----> fetch ----> parse ----> chunk ----> embed ----> store
  what pages     download    HTML/API    split by    text to     one SQLite file:
  exist now?     politely    text to     headings,   384-dim     registry + chunks
                             Markdown    then size   vectors     + vectors + keywords
  crawlers.py    http.py     parsing.py  chunking.py embeddings  store.py
                                                     .py
  \_________________________ indexer.py decides what to skip _________________________/


QUERY (online, every question)

  question --> embed query --> vector search --+
           |                                   +--> rank fusion --> top k chunks --> Claude --> answer
           +-> keyword search (BM25) ----------+                                               with [n]
                                                                                               citations
               retrieval.py                                                      generate.py
```

The index is the contract between them. Anything the query side needs (the text, where it came from,
when it last changed) has to be put there by the ingestion side.

## Stages

### 1. Discover and fetch: `crawlers.py`, `http.py`

There is one crawler per source, each with two methods: `discover()` lists the pages that exist now,
and `fetch()` returns one page as Markdown.

| Source | How pages are found | How a page is read | Cheap change signal |
|---|---|---|---|
| Wikipedia | fixed list of article titles | MediaWiki API, plain-text extract | revision id, 50 pages per request |
| DeepLearning.AI | `sitemap.xml`, filtered by URL and keyword | HTML, main text extracted | sitemap `<lastmod>` where present |
| Anthropic | `llms.txt` docs index + `sitemap.xml` + pinned URLs | Markdown twin of the docs page, or HTML | `<lastmod>`, ETag |
| OpenAI | `llms.txt` indexes (nested) + pinned URLs | Markdown twin of the page | ETag / Last-Modified |

These are ordinary programs, not LLM agents. An LLM browsing agent is the right tool when the path to
the content is unknown or changes per visit. Here every site publishes a machine-readable index, so a
deterministic crawler is cheaper, faster, repeatable, and can say exactly what changed since yesterday.

`PoliteClient` is the only thing that touches the network: one User-Agent, robots.txt checked per
site, at most one request per second per host, retries with backoff on 429/5xx, and conditional GET.

### 2. Parse: `parsing.py`

Everything becomes Markdown, because headings are what the chunker uses. HTML goes through
`trafilatura` to drop navigation, footers and scripts. Markdown from docs sites is used as it is.
Wikipedia's extract marks sections as `== Title ==`, which is converted to headings; reference-only
sections are dropped.

### 3. Chunk: `chunking.py`

A chunk is the unit that gets retrieved and shown to the model, so it has to make sense alone.

1. Split at headings and remember the path, for example `Prompt caching > Pricing > Cache writes`.
2. Inside a section, pack whole paragraphs, tables and code blocks up to about 1,200 characters.
3. Cut inside a block only if that block alone exceeds 1,800 characters.
4. Repeat a short closing paragraph at the start of the next chunk (overlap).
5. Fold sections shorter than 200 characters into a neighbour.
6. Prefix each chunk with its heading path before embedding.

Step 6 matters most. A paragraph that says "it is billed at 1.25x" is unfindable until the text in
front of it says which page and section it belongs to.

### 4. Embed: `embeddings.py`

`BAAI/bge-small-en-v1.5` runs locally on CPU through ONNX (`fastembed`): 384 dimensions, no API key,
512-token input limit. Vectors are normalised, so a dot product is the cosine similarity. Queries are
embedded with `query_embed`, which adds the instruction prefix this model family was trained with.

### 5. Store: `store.py`

One SQLite file holds four things:

| Table | Purpose |
|---|---|
| `documents` | the registry: URL, source, title, version hint, ETag, content hash, timestamps |
| `chunks` | chunk text, heading path, hash, and the vector as a float32 blob |
| `chunks_fts` | FTS5 full-text index over the same chunk text (BM25 keyword search) |
| `runs`, `meta` | history of update runs; embedding model, pipeline version, index version |

Keeping vectors, text and the keyword index in one file means `replace_document()` can swap a
document's old chunks for new ones in a single transaction. With a separate vector database you have
two stores to keep consistent and need your own recovery for a crash between the two writes.

Vector search is brute force: load all vectors into one numpy matrix and multiply. It is exact, and
at this size (a few thousand chunks) a query takes a few milliseconds. See "When to change this".

### 6. Retrieve: `retrieval.py`

Two retrievers answer every question, because they fail differently:

- Vector search finds text that means the same thing in other words, and misses exact identifiers.
- Keyword search (BM25) finds exact terms such as `HNSW` or `cache_control`, and misses paraphrases.

Each returns its top 30. Their scores are on unrelated scales, so they are combined by rank, not by
score (reciprocal rank fusion: each list contributes `1 / (60 + rank)`). The top `k` go to the model.
The Streamlit app lets you switch between hybrid, vector-only and keyword-only on the same question.

### 7. Generate: `generate.py`

The retrieved chunks are numbered and sent to Claude with the question. The system prompt asks for
`[n]` citations, for a plain statement when the excerpts do not contain the answer, and for a note
when sources disagree or one is older. The answer streams into the UI. Without credentials the app
still works as a search tool and shows the excerpts.

## Incremental indexing: `indexer.py`

The goal is that a daily update costs almost nothing when almost nothing changed. For each page the
indexer stops at the first test that proves there is nothing to do:

| Step | Test | What is saved when it passes |
|---|---|---|
| 1 | version hint equals the stored one (revision id, `<lastmod>`) | the page request itself |
| 2 | conditional GET returns `304 Not Modified` | the download |
| 3 | hash of the cleaned text equals the stored hash | chunking and embedding |
| 4 | per chunk: hash already stored for this document | embedding that chunk |

The other half of incremental indexing is everything that is not "page edited":

- **New pages.** Discovery runs every time, so a new article matching the keywords appears by itself.
- **Deleted pages.** A page that returns 404/410 is removed at once. A page that discovery stops
  listing is removed after two consecutive runs. If discovery returns fewer than half of the known
  pages, no deletions happen at all; a broken sitemap must not empty the index.
- **Failures.** One page failing does not stop the run. Its stored state is left untouched, so the
  next run retries it.
- **Our own code changing.** Content hashes only see changes on the website. `PIPELINE_VERSION`
  (`config.py`) is stored per source; when it differs, every page of that source is re-processed
  once. Chunks whose text is unaffected keep their vectors (step 4 still applies).
- **Embedding model changing.** Vectors from different models are not comparable, so all chunks are
  dropped and rebuilt.
- **Readers.** Every write bumps `index_version`; the retriever checks it per query and reloads its
  matrix, so the running app sees new content without a restart.

The "Update history" tab in the app shows, per run and source, how many pages were skipped at each
step and how many chunks were embedded versus reused.

## When to change this

| Today | Change when | To |
|---|---|---|
| Brute-force numpy search | more than roughly 100k chunks, or query latency is noticeable | an ANN index (HNSW) via sqlite-vec, LanceDB, Qdrant or pgvector |
| Keyword filter for relevance | too many off-topic pages, or relevant pages are missed | an LLM or embedding-based relevance check at discovery time |
| RRF over 30+30 candidates | the right chunk is retrieved but not ranked in the top k | a cross-encoder reranker over the fused candidates |
| Heading-path prefix | chunks still lack context | a model-written context sentence per chunk (contextual retrieval) |
| Manual / button-triggered update | you want it fresh every morning | cron or a scheduled job running `python -m rag_kb ingest` |
| No evaluation set | before changing any of the above | 30-50 question/expected-source pairs and recall@k |

The last row comes first in practice: without a way to measure retrieval, none of the other changes
can be judged.

## Files

```
sources.yaml          what to crawl (keywords, sitemaps, llms.txt indexes, pinned URLs)
rag_kb/config.py      paths, model names, chunk sizes, pipeline version
rag_kb/http.py        polite HTTP client
rag_kb/crawlers.py    Wikipedia crawler and the generic sitemap / llms.txt crawler
rag_kb/parsing.py     HTML / Markdown / Wikipedia text to clean Markdown
rag_kb/chunking.py    heading-aware chunker
rag_kb/embeddings.py  local embedding model
rag_kb/store.py       SQLite schema and all reads/writes
rag_kb/indexer.py     incremental indexing logic
rag_kb/retrieval.py   hybrid search
rag_kb/generate.py    answer generation with Claude
rag_kb/__main__.py    command line
app.py                Streamlit app
tests/                offline tests with a fake crawler and fake embedder
```
