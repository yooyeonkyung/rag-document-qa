"""
Retrieval metrics (written by the project owner in eval.ipynb, copied unchanged).
"""


def hit_at_k(retrieved_pages: list[int], gold_pages: set[int], k: int) -> float:
    retrieved_pages = retrieved_pages[:k]
    for g_page in gold_pages:
        if g_page in retrieved_pages:
            return 1.0
    return 0.0


def recall_at_k(retrieved_pages: list[int], gold_pages: set[int], k: int) -> float:
    if not gold_pages:
        raise ValueError("gold_pages is empty - exclude unanswerable questions from retrieval metrics")
    top_k = set(retrieved_pages[:k])
    cnt = 0
    for r_page in top_k:
        if r_page in gold_pages:
            cnt += 1
    return cnt / len(gold_pages)


def reciprocal_rank(retrieved_pages: list[int], gold_pages: set[int], k: int) -> float:
    retrieved_pages = retrieved_pages[:k]
    for idx, r_page in enumerate(retrieved_pages, start=1):
        if r_page in gold_pages:
            return 1 / idx
    return 0.0
