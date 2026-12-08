"""
metrics.py — standard IR metrics with binary relevance
======================================================
ranked   : list of doc ids, best first
relevant : set of doc ids judged relevant for the query
"""

import math


def recall_at_k(ranked, relevant, k):
    return len(set(ranked[:k]) & relevant) / len(relevant) if relevant else 0.0


def precision_at_k(ranked, relevant, k):
    return len(set(ranked[:k]) & relevant) / k if k else 0.0


def hit_at_k(ranked, relevant, k):
    return 1.0 if set(ranked[:k]) & relevant else 0.0


def mrr(ranked, relevant, k=10):
    for i, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked, relevant, k=10):
    dcg = sum(1.0 / math.log2(i + 1) for i, d in enumerate(ranked[:k], start=1) if d in relevant)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0
