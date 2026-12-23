# Difficulties log

What went wrong or was harder than expected while building this, in the order it came up. Each entry
says what happened, why, and what was done. Entries marked **open** are not solved.

Measurements are from the first build on a laptop CPU (no GPU): 76 pages, 2,054 chunks.

## Crawling and discovery

### 1. My own robots.txt check blocked Wikipedia

**What happened.** The first full run indexed three sources and reported `discovery failed` for
Wikipedia. The crawler was refusing to call `https://en.wikipedia.org/w/api.php`.

**Why.** Wikipedia's robots.txt disallows `/w/` to keep page crawlers out of edit and history URLs.
The API lives under the same path, and it is the route Wikimedia asks programs to use.

**Fix.** API calls skip the robots check (`WikipediaCrawler._api`); page fetches on every other site
still go through it. The lesson is that robots.txt describes rules for crawling pages, and an
official API has its own etiquette (identify yourself, keep the request rate low).

**Also exposed.** The error message was just the URL, because the exception carried nothing else.
The run log now records the exception type too.

### 2. "Which pages are about RAG?" has no clean answer

**What happened.** Matching keywords against URLs found `storage`, `leverage` and `average` for
"rag". After switching to whole-word matching, the DeepLearning.AI crawl still picked up an article
on "Grounding DINO" (object detection), and the OpenAI crawl picked up an "Admin APIs" page.

**Why.** A URL slug is a weak description of a page, and words like "grounding", "retrieval" and
"citations" have other meanings.

**Done.** Whole-word matching with `-`/`_` treated as spaces; "grounding" removed from the keyword
list; for `llms.txt` sources the match runs over title + description, which is much better than the
URL; important pages are pinned explicitly in `sources.yaml`.

**Open.** It is still a keyword filter. Some off-topic pages are in the index and some relevant ones
are surely missing. The next step is a relevance check on the page's content (embedding similarity
to a description of the topic, or a cheap LLM classification) at discovery time.

### 3. Every site needs a different discovery strategy

Wikipedia has an API with revision ids. DeepLearning.AI has one large sitemap (8,754 URLs, most of
them per-lesson pages that had to be excluded) with `<lastmod>` on only about a third of entries.
Anthropic's docs and OpenAI's docs publish `llms.txt` indexes with Markdown versions of each page;
OpenAI's index is nested three levels deep and the top level lists only six pages. The result is one
Wikipedia-specific crawler plus one configurable crawler with three discovery kinds. There is no
single crawler that works everywhere without configuration.

### 4. The same page has several addresses

Docs pages exist as `/page` (HTML) and `/page.md` (Markdown), with and without trailing slashes, and
old domains redirect to new ones (`platform.openai.com` now redirects to `developers.openai.com`).
Without one canonical URL per page, the same content is indexed twice and incremental updates treat
a changed address as "one page deleted, one page added". `_canonical()` strips fragments, query
strings, trailing slashes and the `.md` suffix. **Open:** redirects are followed but the stored URL
is the one from the index, so a site-wide domain move would still re-index everything once.

### 5. Being polite makes the crawl slow, by design

One request per second per host means the fetch time is roughly the page count in seconds. That is
acceptable for tens of pages and is the main reason step 1 of change detection (skip the request
entirely) matters more than any other optimisation.

## Parsing

### 6. Titles taken from inside code blocks

**What happened.** The prompt-caching docs page was indexed with the title "Request 2 caches its
request content (not the response)".

**Why.** The Markdown parser took the first line starting with `# ` as the title. On that page the
first such line is a comment inside a Python code block.

**Fix.** An H1 is trusted only on the first line of the document; otherwise the title comes from the
site's index entry, then the URL slug. Because the title is part of every chunk's heading path, this
bug had been written into the embedding of every chunk on the page.

### 7. HTML extraction is a heuristic

`trafilatura` guesses which part of a page is the article. It worked on the pages checked by hand,
but nothing verifies it. A page whose extraction fails mostly shows up as a very short text, so
anything under 300 characters is rejected as an error instead of being indexed. **Open:** partial
failures (article extracted but tables or code dropped) are not detected.

## Chunking

### 8. Code changes are invisible to content hashes

**What happened.** After fixing the title bug (entry 6), re-running the ingest did nothing: every
page was "unchanged".

**Why.** Change detection compares the website with what is stored. The website had not changed; my
parsing code had.

**Fix.** `PIPELINE_VERSION` in `config.py`, stored per source. A mismatch forces one full pass.
Chunk-level hashes still apply during that pass, so only chunks whose text really changed are
re-embedded. On the run after the title fix, 1,596 of 2,054 chunk vectors were reused and 458 were
embedded again.

**Open.** Bumping the version is manual. Forgetting to bump it leaves stale chunks in the index
with no warning.

### 9. Chunk size in characters is only an approximation of tokens

The embedding model reads at most 512 tokens and silently ignores the rest. Chunks are sized in
characters (target 1,200, cut above 1,800) on the assumption of about four characters per token.
Code and tables use more tokens per character, and merging tiny sections can push a chunk past the
limit (the largest stored chunk is about 2,100 characters). **Open:** the tail of such a chunk is
not represented in its vector. Keyword search still sees the whole chunk, which hides the problem.
The proper fix is to size chunks with the model's tokenizer.

**Measured.** 194 of 2,054 chunks (9.4%) exceeded 512 tokens, 185 of them from OpenAI pages, where
code brings the average down to 3.5 characters per token. The longest chunk was 892 tokens and the
longest heading path 265 tokens.

**Fixed.** `chunk_document` now sizes every chunk with the embedding model's own tokenizer
(`Embedder.count_tokens`), targeting 350 tokens and capping the total at 450, with the heading path
capped at 48 tokens. The character limits remain only as a fallback when no tokenizer is supplied.
After re-indexing, chunks over 512 tokens fell from 9.4% to 0.3% (194 to 7), the longest chunk from
892 to 529 tokens, and the longest heading from 265 to 48 tokens. The 7 that remain are tables and
merged sections slightly over the cap; a residual, not a regression.

**What it did not do.** Retrieval scores did not move (section on evaluation below, and
TARGET_ARCHITECTURE.md section 4): the page-level eval is saturated at this corpus size. The change
is justified because it embeds text that was previously truncated away, not by a measured recall
gain. This is the honest result, and it is why the eval needs to be made harder before chunking can
be tuned further.

### 10. Long pages dominate the index

Twelve OpenAI pages produce 958 chunks; 26 DeepLearning.AI pages produce 147. One cookbook notebook
alone is 251 chunks. A long, loosely related page has many chances to match any query. **Open:** no
per-document cap or diversity step in retrieval yet.

## Embedding and storage

### 11. Embedding on CPU is the slowest step of a first build

The first build spent most of its time embedding: about 1,600 chunks in under three minutes of wall
time using all cores. This is tolerable once, and it is exactly the cost incremental indexing avoids
afterwards (a run with nothing changed embeds zero chunks and takes about 40 seconds, all of it
polite waiting on discovery requests).

### 12. One store or two

A dedicated vector database is the usual choice. With two stores (documents in one, vectors in
another) an update is two writes, and a crash between them leaves text and vectors disagreeing.
Putting chunks, vectors and the keyword index in one SQLite file makes each document update a single
transaction. The price is brute-force search, which is fine at this size and will not be at a few
hundred thousand chunks.

### 13. Two processes writing at once

During the build, a Wikipedia-only ingest ran while the first full ingest was still finishing. It
worked because each document is one short transaction and SQLite is in WAL mode, but nothing
prevents two runs from processing the same source at the same time. **Open:** no lock per source.

## Incremental indexing

### 14. Deleting is more dangerous than adding

If "not in today's sitemap" meant "delete", one failed sitemap download would empty the index. The
rules are: an explicit 404/410 deletes at once; absence from discovery deletes only on the second
consecutive run; and if discovery returns fewer than half of the known pages, nothing is deleted.
This was exercised for real: after "grounding" was removed from the keywords, the Grounding DINO
article was kept for one run and removed on the next.

### 15. No single change signal can be trusted

Revision ids are exact but exist only on Wikipedia. Sitemap `<lastmod>` is missing on most
DeepLearning.AI entries. ETags are served by the OpenAI docs but not by every page elsewhere, and a
page can change its ETag without changing its text. So the checks are layered, from cheapest to most
certain, ending with a hash of the cleaned text. **Open:** a page with a counter or date in its body
would look changed on every run; the chunk-level diff limits the damage to one chunk.

## Retrieval and answering

### 16. No way to say whether retrieval is good (now partly addressed)

At first the only evidence was a few questions tried by hand returning sensible chunks: an
impression, not a result.

**Built.** `eval/questions.yaml` holds 24 questions, each labelled with the page that should be
retrieved; `rag_kb/evaluate.py` reports recall@k and MRR, with no API calls. Run it with
`python -m rag_kb eval`.

**What it showed, and the catch.** Hybrid and vector both reach recall@5 = 1.00 and MRR ~0.93;
keyword alone is weaker (recall@5 = 0.92, MRR ~0.85). Two honest findings:

1. **The eval is saturated.** With 24 distinct topics over ~2,000 chunks, finding the right *page*
   in the top 5 is easy, so the metric is near 1.00 and cannot distinguish chunking or fusion
   changes.
2. **Hybrid did not beat vector here** — vector-only MRR (0.938) is a hair above hybrid (0.931),
   because the weaker keyword arm dilutes the fusion on these questions. Hybrid earns its place on
   exact-term queries (identifiers, code) and larger corpora, neither of which this eval stresses.
   "Hybrid is always better" would be the wrong lesson to take from this project as it stands.

The questions were written by the author with the corpus in mind, so the set measures "can the
retriever find a page I know is there", not real user questions. That is a weaker claim than it
looks, and it is noted at the top of the eval file.

**Hardening (what was done about the saturation).** Rather than reach first for chunk-level grading
(which needs brittle per-chunk gold labels), the eval now measures a different, non-saturating axis:
**separation**. It adds `negatives` — eight out-of-domain questions (cooking, football, car repair)
the KB should *not* answer — and reports the gap between the top dense cosine similarity on
in-domain vs out-of-domain questions, the single threshold that best splits them, and that split's
accuracy. On the live corpus: in-domain 0.86, out-of-domain 0.54, gap 0.32, threshold 0.65,
accuracy 1.00. This is the signal an abstention threshold (entry 17) would key on, and it moves when
retrieval degrades even though page recall cannot. A GitHub Actions workflow runs the test suite on
every PR to `main`; `tests/test_eval.py` builds a real index from a six-page fixture corpus
(`tests/fixtures/`) with the real embedding model and fails if recall@3 drops below 1.00 or the
in-/out-of-domain separation collapses — a retrieval regression gate that needs no crawled data and
no network. Chunk-level grading is still the right *next* step once a retrieval change needs it.

### 17. The knowledge base does not know what it lacks (now addressed)

Asking about something no indexed page covers returned loosely related chunks, because retrieval
always returns its top k. The answer prompt told the model to say when the excerpts do not contain
the answer, but there was no hard gate — a confident answer from irrelevant excerpts was one weak
model moment away.

**Fixed with an abstention gate.** The separation measurement (entry 16) gave a signal that actually
separates in-domain from out-of-domain questions: the top dense cosine similarity. `config.py` now
holds `ABSTAIN_THRESHOLD` (0.65, the value the eval found separates the two at accuracy 1.00), and:

- `Retriever.top_similarity(query)` returns that signal — **the same number the eval fits the
  threshold on, so what is measured is what is enforced**;
- `answer_stream` refuses to call Claude when confidence is below the threshold (so a low-confidence
  query costs no API call and cannot produce a confident hallucination), yielding a plain "I don't
  have indexed material for this" instead;
- the CLI prints the confidence and an in/out-of-domain verdict; the app shows a low-confidence
  banner and skips generation, still showing the weak matches clearly labelled;
- `python -m rag_kb eval` now also reports performance **at the configured threshold** (how many
  in-domain questions it would wrongly refuse, how many out-of-domain it would wrongly answer),
  currently 0/24 and 0/8 — so the number the system runs on is the number measured, not a best-fit
  one you never ship.

The threshold is specific to this corpus and embedding model; the eval reports the current best cut,
so re-running it after a model or corpus change is how you re-tune. A single cut is still blunt — a
two-threshold "answer / unsure / abstain" band and a cross-encoder reranker (TARGET_ARCHITECTURE I8)
remain sensible next steps.

### 18. Answer generation was untested during the first build (since verified)

No Claude credentials were available during the build, so the answer step (`generate.py`) has not
been run against the API. What was verified: the request parameters exist in the installed SDK, and
the app degrades to showing excerpts when credentials are missing. That check found a real bug: with
no credentials the SDK raises a plain `TypeError`, which the first version did not catch, so the app
crashed instead of showing the excerpts.

**Later.** With a key configured, a test question returned a streamed answer with `[n]` citations.
