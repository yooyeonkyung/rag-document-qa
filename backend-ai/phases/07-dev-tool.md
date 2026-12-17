# Phase 7 — Internal dev tool (Streamlit)

## Why

Until React and the Spring integration exist there was nothing to look at:
everything ran in the terminal. The project owner wanted to try questions
and see the evaluation scores visually first, and leave Spring for last
(2026-12-15).

## Decisions (chosen by the project owner from presented options)

| Item | Choice | Alternatives considered | Why |
|---|---|---|---|
| Tool | Streamlit, `ui/streamlit_app.py` | React now (`frontend/`) | One Python file, two tabs in a few hours. Common for internal eval/monitoring dashboards; the monitoring tab can go here later. React stays the user-facing app. |
| How the Ask tab calls RAG | `answer_question()` directly | FastAPI over HTTP | No server or JWT needed. The HTTP API is exercised separately (Swagger `/docs`). |

## What it shows

- **Ask**: pick an indexed document (list read from Chroma metadata, no
  embedding call), chat with it. Shows the answer, the rewritten search
  query and source pages; history is kept per document so follow-ups work.
  Each question uses the Flash quota (20/day free; a follow-up costs 2).
  Quota/overload errors show a warning instead of crashing.
- **Evaluation** (reads `eval/results/` only, no API calls):
  - Retrieval: choose a run (defaults to the latest run for the current
    chunk size), Hit@1/Hit@5/Recall@5/MRR@5 cards, metrics by k, by
    question type, per-question table with rank-1 misses highlighted.
  - Chunk size experiment: `chunk_*/` runs compared on the questions every
    run scored (same rule as Phase 6).
  - Answers (LLM-as-judge): placeholder until `eval/results/judgments.jsonl`
    exists; charts get added once the judge output format is fixed.

## Run

```bash
cd backend-ai
streamlit run ui/streamlit_app.py   # http://localhost:8501
```
