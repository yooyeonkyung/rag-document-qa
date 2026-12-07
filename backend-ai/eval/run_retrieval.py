"""
Retrieval evaluation: for each question in eval_set.jsonl, retrieve the top-k
chunks, take their pages, and score them with Hit@k / Recall@k / RR at k=1,3,5.

Run from backend-ai/ (the document must already be indexed, e.g. document 100):

    python -m eval.run_retrieval
    python -m eval.run_retrieval --eval-set eval/eval_set.jsonl

Prints the averages and writes per-question results to eval/results/retrieval_<timestamp>.csv.
Uses one embedding call per question (no LLM calls).
"""
import argparse
import csv
import json
import logging
from datetime import datetime
from pathlib import Path

from app.rag.errors import is_temporary_model_error
from app.rag.vector_store import search
from eval.metrics import hit_at_k, recall_at_k, reciprocal_rank

KS = [1, 3, 5]
METRICS = {"hit": hit_at_k, "recall": recall_at_k, "rr": reciprocal_rank}
EVAL_DIR = Path(__file__).resolve().parent
REQUIRED_FIELDS = ("question", "document_id", "gold_pages")

logger = logging.getLogger(__name__)


def load_eval_set(path: Path) -> list[dict]:
    """Read the JSONL file, skipping (and reporting) broken lines and unanswerable questions."""
    items = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            logger.warning("Line %d: invalid JSON, skipped (%s)", line_no, exc)
            continue
        missing = [f for f in REQUIRED_FIELDS if f not in item]
        if missing:
            logger.warning("Line %d: missing %s, skipped", line_no, missing)
            continue
        if not item["gold_pages"]:
            logger.warning("Line %d: no gold_pages (unanswerable), skipped for retrieval metrics", line_no)
            continue
        items.append(item)
    return items


def evaluate(item: dict) -> dict:
    """Retrieve once with the largest k, then score every k on prefixes of the same result."""
    row = {
        "id": item.get("id", ""),
        "type": item.get("type", ""),
        "question": item["question"],
        "document_id": item["document_id"],
        "gold_pages": item["gold_pages"],
        "gold_match": item.get("gold_match", "all"),
        "retrieved_pages": [],
        "error": "",
    }
    try:
        chunks = search(item["document_id"], item["question"], k=max(KS))
    except Exception as exc:
        if not is_temporary_model_error(exc):
            raise
        row["error"] = f"Gemini unavailable/rate-limited: {exc}"[:300]
        return row

    if not chunks:
        row["error"] = f"No chunks found - is document {item['document_id']} indexed?"
        return row

    retrieved_pages = [chunk.metadata["page"] for chunk in chunks]
    # gold_match "all" (default): every gold page should be retrieved.
    # gold_match "any": each gold page alone fully answers (same content on two pages),
    # so score each page separately and keep the best score.
    if item.get("gold_match") == "any":
        gold_sets = [{page} for page in item["gold_pages"]]
    else:
        gold_sets = [set(item["gold_pages"])]
    row["retrieved_pages"] = retrieved_pages
    for k in KS:
        for name, metric in METRICS.items():
            row[f"{name}@{k}"] = max(metric(retrieved_pages, gold, k) for gold in gold_sets)
    return row


def averages(rows: list[dict]) -> dict[str, float]:
    scored = [r for r in rows if not r["error"]]
    if not scored:
        return {}
    return {col: sum(r[col] for r in scored) / len(scored) for k in KS for col in (f"hit@{k}", f"recall@{k}", f"rr@{k}")}


def print_table(title: str, avg: dict[str, float], n: int) -> None:
    print(f"\n{title} (n={n})")
    print("  k   Hit@k   Recall@k   MRR@k")
    for k in KS:
        print(f"  {k}   {avg[f'hit@{k}']:.3f}   {avg[f'recall@{k}']:.3f}      {avg[f'rr@{k}']:.3f}")


def save_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ["id", "type", "question", "document_id", "gold_pages", "gold_match", "retrieved_pages"]
    columns += [f"{name}@{k}" for k in KS for name in METRICS] + ["error"]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in columns})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--eval-set", type=Path, default=EVAL_DIR / "eval_set.jsonl")
    parser.add_argument("--out-dir", type=Path, default=EVAL_DIR / "results")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    items = load_eval_set(args.eval_set)
    if not items:
        raise SystemExit(f"No usable questions in {args.eval_set}")

    rows = [evaluate(item) for item in items]
    failed = [r for r in rows if r["error"]]
    for r in failed:
        print(f"[skipped in averages] {r['id'] or r['question'][:40]}: {r['error']}")

    overall = averages(rows)
    if overall:
        print_table("Overall", overall, len(rows) - len(failed))
        for qtype in sorted({r["type"] for r in rows if r["type"]}):
            group = [r for r in rows if r["type"] == qtype]
            avg = averages(group)
            if avg:
                print_table(f"type={qtype}", avg, len([r for r in group if not r["error"]]))

    out_path = args.out_dir / f"retrieval_{datetime.now():%Y%m%d_%H%M%S}.csv"
    save_csv(rows, out_path)
    print(f"\nPer-question results: {out_path}")


if __name__ == "__main__":
    main()
