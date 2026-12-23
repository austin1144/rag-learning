# RAG learning knowledge base

A small retrieval-augmented generation (RAG) system that collects pages about RAG from Wikipedia,
DeepLearning.AI, Anthropic and OpenAI, keeps its index up to date incrementally, and answers
questions from it in a Streamlit app. It is written to be read: no RAG framework, one short module
per stage.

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

# Crawl and index (first run: a few minutes; downloads a small embedding model once)
uv run python -m rag_kb ingest

# Ask questions in the browser
uv run streamlit run app.py
```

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
uv run pytest                                            # offline tests
```

What gets crawled is defined in [sources.yaml](sources.yaml): keywords, sitemaps, `llms.txt`
indexes and pinned URLs per source.

## Status

Proof of concept. Crawling, incremental indexing, hybrid search and the app have been run end to
end. Answer generation has not been run against the Claude API yet, and there is no retrieval
evaluation set; see the open items in [docs/DIFFICULTIES.md](docs/DIFFICULTIES.md).

The crawler identifies itself, follows robots.txt, and makes at most one request per second per
site. Crawled content is stored locally in `data/` and is not part of this repository.
