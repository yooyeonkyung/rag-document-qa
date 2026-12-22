# Phase 6 — Evaluation

## Decisions (project owner, 2026-11-23)

- **Golden set:** Claude drafts ~25 English questions with answer pages
  (incl. unanswerable ones); the project owner reviews and edits them.
  Chosen over LLM-generated synthetic questions: no LLM quota needed, and
  "human-reviewed golden set" is more trustworthy.
- **Metrics are implemented by the project owner first**, to understand
  them: Recall@k, Hit@k, MRR, answer correctness, faithfulness (grounded in
  retrieved chunks / hallucination), context relevance, and "not in the
  document" handling for unanswerable questions. RAGAS comes afterwards
  for practical tool experience.
- Use the results to compare settings and pick the embedding model (Gemini
  vs local models such as BGE-M3), chunk size and k.

## Golden set (draft, pending review)

`eval/golden_set.jsonl` + `eval/README.md`.
- Source: pages 26-125 of `file/s3-userguide.pdf` (pypdf 1-based numbering;
  page 26 = printed page 1 "What is Amazon S3?"). Index exactly this range
  before evaluating:
  `python -m scripts.try_rag ../file/s3-userguide.pdf --pages 26-125 --document-id 100 --index-only`
- 25 questions: 9 factual, 7 procedural, 4 multi_page, 5 unanswerable.
- Each answerable question has `answer_pages`, a `reference_answer` and a
  verbatim `evidence` quote (checked by script to appear on the page).
- Unanswerable questions were checked by searching the range for their key
  terms (recorded in `notes`).
- Some answers appear in full on two pages (q08, q17). They are marked
  `"gold_match": "any"` (decided 2026-12-04): each gold page is scored on
  its own and the best score is kept, so finding either page gives
  Recall 1.0. Without the mark (`"all"`, default) every gold page counts.
- Topics where the PDF contradicts itself (number of partitions, Storage
  Lens metric count) were avoided.

## Retrieval evaluation (#28)

Files (run from `backend-ai/`: `python -m eval.run_retrieval`):
- `eval/eval_set.jsonl` - the 20 answerable golden questions as
  `{id, type, question, document_id: 100, gold_pages, gold_match?}`.
  Unanswerable questions are excluded (no gold pages to retrieve).
- `eval/metrics.py` - `hit_at_k`, `recall_at_k`, `reciprocal_rank`, written
  by the project owner in `eval.ipynb` and copied unchanged.
- `eval/run_retrieval.py` - per question: `search(document_id, question,
  k=5)` once, take each chunk's `metadata["page"]`, score k=1,3,5 on
  prefixes of the same list. Prints overall and per-type averages, writes
  per-question rows to `eval/results/retrieval_<timestamp>.csv` (committed as
  the experiment record: the baseline run at the top level, the chunk size
  runs in `chunk_500/`, `chunk_1000/`, `chunk_1500/`). Error handling: broken JSON / missing fields are skipped with the
  line number, Gemini 429/5xx is recorded in an `error` column and excluded
  from averages, 0 chunks warns that the document isn't indexed.

Notes for reading the numbers:
- k counts **chunks**, not distinct pages: top-5 chunks can cover fewer
  than 5 pages.
- Recall@1 is at most 1/len(gold_pages) for multi-page questions.

### Baseline (gemini-embedding-001, chunk 1000/150), 20 questions

| k | Hit@k | Recall@k | MRR@k |
|---|---|---|---|
| 1 | 0.750 | 0.567 | 0.750 |
| 3 | 1.000 | 0.883 | 0.867 |
| 5 | 1.000 | 0.925 | 0.867 |

Procedural questions are the weakest at k=1 (Hit@1 0.571): the top chunk
is often the neighbouring page (intro vs steps). With k=3+ every question
has at least one gold page -> **k = 5 kept** (project owner, 2026-12-04).

### Chunk size experiment (2026-12-07)

Each size indexed into its own Chroma collection (`CHUNK_SIZE`,
`CHUNK_OVERLAP`, `CHROMA_COLLECTION` env vars; no code change):
`chunks_500`, `documents` (1000), `chunks_1500`. Compared on the 17
questions evaluated in all three runs (q06, q10, q25 hit the free-tier
embedding quota in the 1500 run and were dropped from all three):

| Size / overlap | Chunks | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR@5 |
|---|---|---|---|---|---|---|
| 500 / 100 | 521 | 0.824 | 1.000 | 1.000 | 0.941 | 0.902 |
| **1000 / 150** | 257 | 0.765 | 1.000 | 1.000 | 0.941 | 0.873 |
| 1500 / 200 | 189 | 0.824 | 0.882 | 1.000 | 0.971 | 0.879 |

Differences are about one question (1/17 ≈ 0.06), i.e. within noise for
a set this small. **Decision: keep 1000/150** (project owner, 2026-12-07):
same retrieval quality as 500 at half the embedding cost (matters for the
free tier and 3,000+ page documents), and ~5,000 characters of context for
k=5. Revisit if LLM-as-judge shows answers missing procedure steps.

Issues found while running it:
- A `Server disconnected without sending a response` error during
  embedding is not classified as temporary, so it isn't retried and the
  1500 indexing stopped halfway (90/189 chunks) on the first try; a rerun
  worked. Fixed 2026-12-10/22: any error whose message contains
  `"Server disconnected"` is temporary in `errors.py` (chat calls raise the
  raw httpx error, embeddings wrap it - found when `run_answers.py` crashed on
  one), so indexing waits 60s and retries like a 429 and chat returns 503
  (checked with a fake store: fails once -> retried -> succeeds; a 400
  error is still not retried).
- Running the evaluation right after a large indexing run hits the
  per-minute embedding limit; wait a minute between them.

## Cost notes (Gemini free tier)

- Retrieval metrics (Recall/Hit/MRR) need only embeddings (one per
  question) - cheap, can run often.
- Answer metrics need the chat model, and LLM-as-judge needs extra calls per
  question; with 20 Flash requests/day this means a few questions per day
  on the free tier - a reason to revisit the paid tier at that point.

## Next

1. Project owner reviews the golden set.
2. ~~Retrieval metrics + chunk size experiment~~ - done (#28).
3. Answer metrics with LLM-as-judge (answer correctness, faithfulness,
   context relevance, "not in the document" handling).
4. Embedding model comparison (later), then RAGAS.
