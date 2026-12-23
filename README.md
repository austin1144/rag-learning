# RAG learning knowledge base

A small retrieval-augmented generation (RAG) system that collects pages about RAG from Wikipedia,
DeepLearning.AI, Anthropic and OpenAI, keeps its index up to date incrementally, and answers
questions from it in a Streamlit app. It is written to be read: no RAG framework, one short module
per stage.

**[Live demo / interactive architecture ↗](https://austin1144.github.io/rag-learning/)**

```mermaid
flowchart LR
    subgraph Ingestion["Ingestion (scheduled or on demand)"]
        A[Discover pages] --> B[Fetch politely] --> C[Parse to Markdown] --> D[Chunk by headings] --> E[Embed locally]
    end
    E --> F[(SQLite: pages, chunks, vectors, keyword index)]
    subgraph Query["Query (every question)"]
        Q[Question] --> V[Vector search]
        Q --> K[Keyword search BM25]
        V --> R[Rank fusion]
        K --> R
        R --> G[Claude writes a cited answer]
    end
    F --> V
    F --> K
```

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works and why it is built this way
- [docs/TARGET_ARCHITECTURE.md](docs/TARGET_ARCHITECTURE.md): where it should go, the assumptions behind the
  design, and which errors would change the chunking or indexing
- [docs/DIFFICULTIES.md](docs/DIFFICULTIES.md): what went wrong while building it, and what is still open
- [docs/FDE_INTERVIEW_GUIDE.md](docs/FDE_INTERVIEW_GUIDE.md): Python skills, production issues, technical
  and soft skills for AI Forward Deployed Engineer interviews, mapped to this code

## Run it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync

# Get the prebuilt index — no crawl, no API key (recommended; ~14 MB from the latest release)
uv run python -m rag_kb fetch-db

# ...or build it yourself (first run: a few minutes; downloads a small embedding model once)
uv run python -m rag_kb ingest

# Ask questions in the browser
uv run streamlit run app.py
```

`fetch-db` downloads the ready-made SQLite index from the latest [GitHub release](https://github.com/austin1144/rag-learning/releases/latest)
and verifies its checksum, so you can query straight away without re-crawling the sources. What needs
what:

| Capability | Needs a crawl? | Needs the embedding model? | Needs a Claude API key? |
|---|---|---|---|
| Keyword (BM25) search | no (use `fetch-db`) | no | no |
| Vector / hybrid search | no (use `fetch-db`) | yes — downloaded once, automatically | no |
| A written, cited answer | no | — | **yes** |

The app has four tabs: **Ask** (search and a cited answer), **What's new** (pages added or changed
most recently), **Indexed pages**, and **Update history** (what each refresh did).

Search works without any API key: embeddings run locally on CPU. To also get written answers with
citations, give the app Claude credentials before starting it:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Or put the key in a file named `.env` in the project folder (it is git-ignored and never committed):

```
ANTHROPIC_API_KEY=your-key-here
```

## Keep it fresh

Run the same command again, or press "Update index now" in the app. Only new or changed pages are
fetched and embedded; pages that disappeared are removed.

```bash
uv run python -m rag_kb ingest                 # all sources, incremental
uv run python -m rag_kb ingest --source openai # one source
uv run python -m rag_kb ingest --full          # ignore change detection
uv run python -m rag_kb stats                  # index size and what recent runs did
```

To run it every morning, add a cron entry such as
`0 7 * * * cd /path/to/repo && uv run python -m rag_kb ingest >> data/ingest.log 2>&1`.

## Other commands

```bash
uv run python -m rag_kb query "how does hybrid search work" --mode hybrid -k 6
uv run python -m rag_kb query "what is HNSW" --answer    # needs Claude credentials
uv run python -m rag_kb whats-new -n 15                  # pages most recently added or changed
uv run python -m rag_kb eval                             # measure retrieval quality (no API calls)
uv run pytest                                            # offline tests
```

What gets crawled is defined in [sources.yaml](sources.yaml): keywords, sitemaps, `llms.txt`
indexes and pinned URLs per source.

## Security

- **No secrets in the repository.** The API key is read from the environment or from a git-ignored
  `.env` file. Crawled data (`data/`) is also git-ignored. GitHub secret scanning and push
  protection are enabled on this repository.
- **Run it locally.** The app has no login. Anyone who can open it can spend the configured API key
  and trigger crawls, so do not expose it to the internet as it is.
- **Crawled text is untrusted input.** Web pages can contain text written to manipulate a language
  model (prompt injection). The answer prompt marks excerpts as reference material, and the model
  has no tools and cannot take actions, which limits the effect to a wrong answer. It is not a
  complete defence.
- **Questions leave your machine.** Searching is local. When written answers are enabled, the
  question and the retrieved excerpts are sent to the Claude API.

To report a security problem, open an issue on this repository without including any secret values.

## Disclaimer

- This is a personal learning project and a proof of concept, not a product. It comes with no
  warranty and no support.
- It is not affiliated with, sponsored by or endorsed by the Wikimedia Foundation, DeepLearning.AI,
  Anthropic or OpenAI. Their names are used only to identify the public pages the crawler reads.
- Answers are generated by an AI model and can be wrong, incomplete or out of date, even when they
  carry citations. Check the linked source before relying on an answer.
- This repository contains code only. It does not include or redistribute any crawled content. If
  you run the crawler, you are responsible for following each site's terms of use and robots.txt,
  and for respecting the licence of the content you collect. Wikipedia text, for example, is
  licensed under CC BY-SA 4.0 and requires attribution if you reuse it.
- The code was written with the help of an AI coding assistant (Claude Code) and reviewed by the
  author.

## License

Released under the [MIT License](LICENSE). Note that the MIT License covers this code only, not the
crawled content, which remains under the licences of its original sources (see the disclaimer above).

## References

Content sources read by the crawler (not redistributed here):

- [Wikipedia](https://en.wikipedia.org/), through the [MediaWiki API](https://www.mediawiki.org/wiki/API:Main_page); text under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)
- [DeepLearning.AI](https://www.deeplearning.ai/): The Batch, course and blog pages
- [Anthropic](https://www.anthropic.com/) research posts and [Claude developer documentation](https://platform.claude.com/docs)
- [OpenAI developer documentation and cookbook](https://developers.openai.com/)

Ideas this design draws on:

- Lewis et al., [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401) (2020)
- Robertson and Zaragoza, The Probabilistic Relevance Framework: BM25 and Beyond (2009)
- Cormack, Clarke and Buettcher, Reciprocal Rank Fusion Outperforms Condorcet and Individual Rank Learning Methods (SIGIR 2009)
- Xiao et al., [C-Pack: Packaged Resources To Advance General Chinese Embedding](https://arxiv.org/abs/2309.07597) (the BGE embedding models)
- Anthropic, [Contextual Retrieval](https://www.anthropic.com/research/contextual-retrieval)

Software:

- [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) embedding model, run with [fastembed](https://github.com/qdrant/fastembed)
- [SQLite FTS5](https://www.sqlite.org/fts5.html) for keyword search
- [trafilatura](https://github.com/adbar/trafilatura) for HTML text extraction
- [Streamlit](https://streamlit.io/) for the app
- [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) for answer generation

## Status

Proof of concept. Crawling, incremental indexing, hybrid search, answer generation, a retrieval
evaluation harness and the app have been run end to end. Page-level recall saturates on this corpus
(hybrid and vector both reach recall@5 = 1.00), so the eval also measures **separation**: the gap
between the top similarity on in-domain questions and on out-of-domain ones (0.86 vs 0.54 here,
threshold 0.65 splitting them cleanly). Unlike page recall this does not saturate, and it is what an
abstention threshold would read. A GitHub Actions workflow runs the test suite on every PR to
`main`, including a hermetic retrieval-quality gate (a real index built from a fixture corpus) that
fails if recall or separation regresses. See the open items in
[docs/DIFFICULTIES.md](docs/DIFFICULTIES.md) and the roadmap in
[docs/TARGET_ARCHITECTURE.md](docs/TARGET_ARCHITECTURE.md).

The crawler identifies itself, follows robots.txt, and makes at most one request per second per
site. Crawled content is stored locally in `data/` and is not part of this repository.
