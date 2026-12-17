"""
Internal Streamlit tool: ask questions about an indexed document and look at
the evaluation results. Not the user-facing web app (that will be React).

Run from backend-ai/:

    streamlit run ui/streamlit_app.py

Tab "Ask" calls app.rag.qa.answer_question directly (no FastAPI/JWT), so every
question uses the Gemini Flash quota (free tier: 20 requests/day; a follow-up
question costs 2 because of the question rewrite).
Tab "Evaluation" only reads files in eval/results/ (no API calls).
"""
import json
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:  # so `streamlit run ui/streamlit_app.py` can import app.*
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.config import rag_settings  # noqa: E402
from app.rag.errors import DocumentNotIndexedError, ModelUnavailableError  # noqa: E402
from app.rag.qa import answer_question  # noqa: E402
from app.rag.vector_store import get_vector_store  # noqa: E402

RESULTS_DIR = BACKEND_DIR / "eval" / "results"
KS = [1, 3, 5]
METRIC_LABELS = {"hit": "Hit@k", "recall": "Recall@k", "rr": "MRR@k"}

st.set_page_config(page_title="RAG Document QA - dev tool", layout="wide")


# ---------- data ----------

@st.cache_data(ttl=60)
def indexed_documents() -> pd.DataFrame:
    """Documents in the Chroma collection with page/chunk counts (reads metadata only, no embedding)."""
    metadatas = get_vector_store().get(include=["metadatas"])["metadatas"]
    if not metadatas:
        return pd.DataFrame(columns=["document_id", "file_name", "pages", "first_page", "last_page", "chunks"])
    df = pd.DataFrame(metadatas)
    return (
        df.groupby(["document_id", "file_name"])
        .agg(pages=("page", "nunique"), first_page=("page", "min"), last_page=("page", "max"), chunks=("page", "size"))
        .reset_index()
        .sort_values("document_id")
    )


def retrieval_runs() -> list[Path]:
    return sorted(RESULTS_DIR.rglob("retrieval_*.csv"))


@st.cache_data
def load_run(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    for col in ("gold_pages", "retrieved_pages"):
        df[col] = df[col].apply(lambda v: json.loads(v) if isinstance(v, str) and v.startswith("[") else [])
    df["error"] = df["error"].astype("string").fillna("")
    return df


def averages(df: pd.DataFrame) -> pd.DataFrame:
    """Long table: metric, k, value (rows with an error are excluded, like run_retrieval.py)."""
    scored = df[df["error"] == ""]
    rows = [
        {"metric": METRIC_LABELS[m], "k": k, "value": scored[f"{m}@{k}"].mean()}
        for m in METRIC_LABELS for k in KS
    ]
    return pd.DataFrame(rows)


def run_label(path: Path) -> str:
    return str(path.relative_to(RESULTS_DIR))


# ---------- tab 1: ask ----------

def ask_tab() -> None:
    docs = indexed_documents()
    if docs.empty:
        st.warning("No indexed documents. Index one first, e.g. `python -m scripts.try_rag ../file/s3-userguide.pdf --pages 26-125 --document-id 100 --index-only`")
        return

    left, right = st.columns([1, 3])
    with left:
        options = docs["document_id"].tolist()
        default = options.index(100) if 100 in options else 0
        document_id = st.selectbox(
            "Document",
            options,
            index=default,
            format_func=lambda d: (lambda r: f"{d} - {r.file_name} p.{r.first_page}-{r.last_page}")(
                docs[docs["document_id"] == d].iloc[0]
            ),
        )
        st.dataframe(docs, hide_index=True, width="stretch")
        st.caption("Each question uses the Gemini Flash quota (free tier: 20/day; follow-ups cost 2).")
        if st.button("Clear chat"):
            st.session_state.chats.pop(document_id, None)
            st.rerun()

    chats = st.session_state.setdefault("chats", {})
    history = chats.setdefault(document_id, [])  # [{role, content, search_query?, sources?}]

    with right:
        for turn in history:
            with st.chat_message(turn["role"]):
                st.markdown(turn["content"])
                if turn["role"] == "assistant" and turn.get("sources") is not None:
                    pages = ", ".join(f"p.{s['page']}" for s in turn["sources"])
                    st.caption(f"Search query: {turn['search_query']}  |  Sources: {pages}")

        question = st.chat_input("Ask in English, e.g. How do I delete a bucket?")
        if not question:
            return
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"), st.spinner("Retrieving and asking Gemini..."):
            try:
                result = answer_question(
                    document_id, question, [{"role": t["role"], "content": t["content"]} for t in history]
                )
            except DocumentNotIndexedError:
                st.error(f"Document {document_id} has no indexed chunks.")
                return
            except ModelUnavailableError as exc:
                st.warning(
                    "Gemini is unavailable or the quota is used up (free tier: 20 requests/day). "
                    f"Try again later.\n\n`{str(exc)[:200]}`"
                )
                return
        history.append({"role": "user", "content": question})
        history.append({"role": "assistant", "content": result["answer"],
                        "search_query": result["search_query"], "sources": result["sources"]})
        st.rerun()


# ---------- tab 2: evaluation ----------

def retrieval_section() -> None:
    runs = retrieval_runs()
    if not runs:
        st.info("No retrieval results yet. Run `python -m eval.run_retrieval`.")
        return

    # Default to the latest run for the current chunk size (chunk_<size>/), else the newest run.
    current = [p for p in runs if p.parent.name == f"chunk_{rag_settings.chunk_size}"]
    default_run = (current or runs)[-1]
    labels = [run_label(p) for p in runs]
    chosen = st.selectbox("Run", labels, index=labels.index(run_label(default_run)))
    df = load_run(str(RESULTS_DIR / chosen))
    scored = df[df["error"] == ""]

    st.caption(
        f"Current setting: chunk {rag_settings.chunk_size}/{rag_settings.chunk_overlap}, k={rag_settings.retriever_k}, "
        f"{rag_settings.embedding_model}. Questions scored: {len(scored)} / {len(df)}"
        + (f" ({len(df) - len(scored)} skipped because of API errors)" if len(scored) < len(df) else "")
    )
    cols = st.columns(4)
    for col, (name, key) in zip(cols, [("Hit@1", "hit@1"), ("Hit@5", "hit@5"), ("Recall@5", "recall@5"), ("MRR@5", "rr@5")]):
        col.metric(name, f"{scored[key].mean():.3f}")

    left, right = st.columns(2)
    with left:
        st.markdown("**By k**")
        avg = averages(df)
        chart = (
            alt.Chart(avg)
            .mark_line(point=True)
            .encode(x=alt.X("k:O"), y=alt.Y("value:Q", scale=alt.Scale(domain=[0, 1])), color="metric:N",
                    tooltip=["metric", "k", alt.Tooltip("value:Q", format=".3f")])
        )
        st.altair_chart(chart, width="stretch")
    with right:
        st.markdown("**By question type (k=5 and Hit@1)**")
        by_type = scored.groupby("type")[["hit@1", "recall@5", "rr@5"]].mean().reset_index()
        long = by_type.melt(id_vars="type", var_name="metric", value_name="value")
        chart = (
            alt.Chart(long)
            .mark_bar()
            .encode(x=alt.X("type:N", title=None), xOffset="metric:N",
                    y=alt.Y("value:Q", scale=alt.Scale(domain=[0, 1])), color="metric:N",
                    tooltip=["type", "metric", alt.Tooltip("value:Q", format=".3f")])
        )
        st.altair_chart(chart, width="stretch")

    st.markdown("**Per question** (rows where the first chunk is not a gold page are marked)")
    table = df[["id", "type", "question", "gold_pages", "gold_match", "retrieved_pages", "hit@1", "recall@5", "rr@5", "error"]].copy()
    table["miss@1"] = (table["hit@1"] == 0) & (table["error"] == "")
    st.dataframe(
        table.style.apply(lambda r: ["background-color: rgba(255, 99, 71, 0.15)" if r["miss@1"] else ""] * len(r), axis=1),
        hide_index=True, width="stretch",
    )


def chunk_size_section() -> None:
    runs = {p.parent.name.removeprefix("chunk_"): p for p in retrieval_runs() if p.parent.name.startswith("chunk_")}
    if len(runs) < 2:
        st.info("Chunk size runs go in eval/results/chunk_<size>/.")
        return
    frames = {size: load_run(str(path)) for size, path in runs.items()}
    # Compare on the questions every run scored without an API error (same as Phase 6).
    common = set.intersection(*(set(df.loc[df["error"] == "", "id"]) for df in frames.values()))
    rows = []
    for size, df in frames.items():
        sub = df[df["id"].isin(common)]
        for name, key in [("Hit@1", "hit@1"), ("Hit@3", "hit@3"), ("Recall@5", "recall@5"), ("MRR@5", "rr@5")]:
            rows.append({"chunk_size": int(size), "metric": name, "value": sub[key].mean()})
    data = pd.DataFrame(rows)
    st.caption(f"Compared on the {len(common)} questions every run scored. "
               f"Current setting: {rag_settings.chunk_size} (chosen in Phase 6).")
    chart = (
        alt.Chart(data)
        .mark_bar()
        .encode(x=alt.X("metric:N", title=None), xOffset="chunk_size:N",
                y=alt.Y("value:Q", scale=alt.Scale(domain=[0, 1])), color="chunk_size:N",
                tooltip=["chunk_size", "metric", alt.Tooltip("value:Q", format=".3f")])
    )
    st.altair_chart(chart, width="stretch")
    st.dataframe(data.pivot(index="chunk_size", columns="metric", values="value").round(3), width="stretch")


def answer_eval_section() -> None:
    path = RESULTS_DIR / "judgments.jsonl"
    if not path.exists():
        st.info("Not graded yet. LLM-as-judge results (faithfulness, answer correctness, "
                "context precision / relevance) will show here once `eval/results/judgments.jsonl` exists.")
        return
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def evaluation_tab() -> None:
    st.subheader("Retrieval")
    retrieval_section()
    st.subheader("Chunk size experiment")
    chunk_size_section()
    st.subheader("Answers (LLM-as-judge)")
    answer_eval_section()


st.title("RAG Document QA - dev tool")
ask, evaluation = st.tabs(["Ask", "Evaluation"])
with ask:
    ask_tab()
with evaluation:
    evaluation_tab()
