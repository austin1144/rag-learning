"""Streamlit UI: `uv run streamlit run app.py`."""
from __future__ import annotations

import json

import streamlit as st

from rag_kb.config import ABSTAIN_THRESHOLD, ANSWER_MODEL, load_config
from rag_kb.embeddings import Embedder
from rag_kb.generate import GenerationUnavailable, answer_stream
from rag_kb.indexer import run_ingest
from rag_kb.retrieval import Retriever, in_domain
from rag_kb.store import Store

st.set_page_config(page_title="RAG knowledge base", layout="wide")


@st.cache_resource(show_spinner="Loading the embedding model...")
def resources() -> tuple[Store, Embedder, Retriever]:
    store, embedder = Store(), Embedder()
    return store, embedder, Retriever(store, embedder)


store, embedder, retriever = resources()
cfg = load_config()
stats = {r["source"]: r for r in store.stats()}

with st.sidebar:
    st.header("Search settings")
    sources = st.multiselect("Sources", list(cfg.sources), default=list(cfg.sources))
    mode = st.radio(
        "Retrieval", ["hybrid", "vector", "keyword"], horizontal=True,
        help="hybrid = vector and keyword results fused by rank. Switch modes on the same question to see what each one finds.",
    )
    k = st.slider("Excerpts to retrieve", 3, 12, 6)
    generate = st.toggle("Write an answer with Claude", value=True, help=f"Uses {ANSWER_MODEL}. Off = show retrieved excerpts only.")
    st.divider()
    st.header("Index")
    if stats:
        st.dataframe(
            [{"source": s, "pages": r["docs"], "chunks": r["chunks"], "last checked (UTC)": r["last_checked"]} for s, r in stats.items()],
            hide_index=True,
        )
    else:
        st.info(
            "The index is empty. Get the prebuilt one with `python -m rag_kb fetch-db` "
            "(no crawl, no API key), then restart — or click *Update index now* to crawl the sources yourself."
        )
    if st.button("Update index now", help="Incremental: only new or changed pages are fetched and embedded."):
        with st.status("Checking the sources for changes...", expanded=True) as status:
            results = run_ingest(cfg, store, only=sources or None, embedder=embedder, log=st.write)
            changed = sum(r.new + r.updated + r.deleted for r in results.values())
            status.update(label=f"Update finished: {changed} page(s) changed", state="complete")

search_tab, new_tab, pages_tab, runs_tab = st.tabs(["Ask", "What's new", "Indexed pages", "Update history"])

with search_tab:
    st.title("RAG knowledge base")
    question = st.chat_input("Ask about RAG, e.g. How does hybrid search combine BM25 and embeddings?")
    if question:
        st.session_state["question"] = question
    question = st.session_state.get("question")
    if question:
        st.subheader(question)
        hits = retriever.search(question, k=k, sources=sources or None, mode=mode)
        confidence = retriever.top_similarity(question, sources or None)
        low_confidence = not in_domain(confidence)
        if not hits:
            st.warning("Nothing was retrieved. Check that the index is not empty and that at least one source is selected.")
        elif low_confidence:
            # Out of domain: don't let Claude answer from irrelevant excerpts. Say so, show the weak
            # matches labelled, and skip the API call.
            st.warning(
                f"⚠️ This looks outside what's indexed — retrieval confidence {confidence:.2f}, below the "
                f"{ABSTAIN_THRESHOLD:.2f} threshold. No answer was written; the closest matches are shown "
                "below but may not be relevant. Try rephrasing, or add a source that covers this."
            )
        elif generate:
            try:
                st.write_stream(answer_stream(question, hits, confidence=confidence))
                st.caption(f"Written by an AI model ({ANSWER_MODEL}) from the excerpts below. It can be wrong; check the sources.")
            except GenerationUnavailable as e:
                st.warning(
                    f"{e}\n\nThe retrieved excerpts are shown below. To get written answers, run `ant auth login` "
                    "or set `ANTHROPIC_API_KEY`, then restart the app."
                )
        if hits:
            st.markdown("#### Retrieved excerpts")
            for i, h in enumerate(hits, 1):
                found_by = []
                if h.vector_rank:
                    found_by.append(f"vector #{h.vector_rank} (cosine {h.similarity:.2f})")
                if h.keyword_rank:
                    found_by.append(f"keyword #{h.keyword_rank}")
                with st.expander(f"[{i}] {h.heading}  ·  {h.source}", expanded=not generate and i <= 3):
                    st.caption(f"{h.url}  ·  found by {' and '.join(found_by)}  ·  page last changed {h.last_changed}")
                    st.markdown(h.body)

with new_tab:
    st.subheader("What's new")
    st.caption(
        "The pages added or changed most recently, newest first. Press 'Update index now' in the "
        "sidebar to check the sources, then refresh this tab."
    )
    recent = store.recent_documents(limit=25, source=None)
    if not recent:
        st.info("Nothing indexed yet.")
    for r in recent:
        badge = ":green[new]" if r["is_new"] else ":blue[updated]"
        st.markdown(f"{badge} **[{r['title']}]({r['url']})** — {r['source']}  \n{r['last_changed']} UTC")

with pages_tab:
    docs = store.documents()
    st.caption(f"{len(docs)} pages indexed")
    st.dataframe(
        [
            {"source": d["source"], "title": d["title"], "chunks": d["n_chunks"], "last changed (UTC)": d["last_changed"],
             "last checked (UTC)": d["last_checked"], "url": d["url"]}
            for d in docs
        ],
        hide_index=True,
        column_config={"url": st.column_config.LinkColumn("url")},
    )

with runs_tab:
    st.caption("Each row is one source in one update run. 'skipped' counts show which change test ended the work early.")
    rows = []
    for r in store.runs(60):
        s = json.loads(r["stats"])
        rows.append(
            {
                "started (UTC)": r["started"], "source": r["source"], "discovered": s["discovered"], "new": s["new"],
                "updated": s["updated"], "skipped: version hint": s["unchanged_hint"], "skipped: HTTP 304": s["unchanged_http"],
                "skipped: same text": s["unchanged_content"], "deleted": s["deleted"], "errors": s["errors"],
                "chunks embedded": s["chunks_embedded"], "chunks reused": s["chunks_reused"],
            }
        )
    st.dataframe(rows, hide_index=True)
