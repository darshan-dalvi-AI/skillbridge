"""
run_eval.py — compare BM25 vs dense vs hybrid retrieval
=======================================================
    python -m rag.eval.run_eval                       # all modes, writes rag/eval/report.md
    python -m rag.eval.run_eval --modes bm25          # sparse only (no API key needed)

Dense/hybrid need the dense index (rag/index/kb_embeddings.json) and an
OpenRouter key to embed the queries; if either is missing those modes are
reported as skipped instead of silently re-scoring BM25.
"""

import argparse
import json
import os
import sys
import time
from collections import defaultdict

from .metrics import hit_at_k, mrr, ndcg_at_k, precision_at_k, recall_at_k

_HERE = os.path.dirname(os.path.abspath(__file__))
QUERIES_PATH = os.path.join(_HERE, "queries.json")
REPORT_PATH = os.path.join(_HERE, "report.md")


def load_queries(path: str = QUERIES_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["queries"]


def _mean(rows, key):
    vals = [r[key] for r in rows]
    return round(sum(vals) / len(vals), 4) if vals else 0.0


def evaluate(service, queries, modes=("bm25", "dense", "hybrid"), ks=(1, 3, 5, 10), depth=10):
    ks = tuple(sorted(set(ks)))
    keys = ([f"recall@{k}" for k in ks] + [f"hit@{k}" for k in ks]
            + [f"precision@{k}" for k in ks] + ["mrr@10", "ndcg@10"])
    report = {"n_queries": len(queries), "ks": list(ks), "kb_version": service.kb_version,
              "dense": service.dense.info(), "generated_at": time.strftime("%Y-%m-%d %H:%M"),
              "modes": {}}
    for mode in modes:
        rows, used_counts, t0 = [], defaultdict(int), time.time()
        for q in queries:
            hits, used, _ = service.retriever.search(q["query"], max(max(ks), depth), mode)
            used_counts[used] += 1
            ranked, rel = [h["id"] for h in hits], set(q["relevant"])
            row = {"id": q["id"], "category": q["category"], "query": q["query"],
                   "mrr@10": mrr(ranked, rel, 10), "ndcg@10": ndcg_at_k(ranked, rel, 10),
                   "top3": ranked[:3]}
            for k in ks:
                row[f"recall@{k}"] = recall_at_k(ranked, rel, k)
                row[f"hit@{k}"] = hit_at_k(ranked, rel, k)
                row[f"precision@{k}"] = precision_at_k(ranked, rel, k)
            rows.append(row)
        if mode != "bm25" and used_counts.get(mode, 0) == 0:
            report["modes"][mode] = {"skipped": True,
                                     "reason": "dense index or OpenRouter key unavailable"}
            continue
        by_cat = defaultdict(list)
        for r in rows:
            by_cat[r["category"]].append(r)
        report["modes"][mode] = {
            "summary": {k: _mean(rows, k) for k in keys},
            "by_category": {c: {"n": len(rs), **{k: _mean(rs, k) for k in
                                                  ("recall@5", "hit@5", "mrr@10", "ndcg@10")}}
                            for c, rs in sorted(by_cat.items())},
            "mode_used_counts": dict(used_counts),
            "seconds": round(time.time() - t0, 2),
            "per_query": rows,
        }
    return report


def to_markdown(report) -> str:
    ran = {m: v for m, v in report["modes"].items() if not v.get("skipped")}
    lines = ["# SkillBridge retrieval evaluation", "",
             f"- Queries: **{report['n_queries']}** (hand-labelled, binary relevance)",
             f"- KB version: `{report['kb_version']}` · generated {report['generated_at']}",
             f"- Dense index: {report['dense'].get('model') or 'not built'} "
             f"(dim {report['dense'].get('dim')}, {report['dense'].get('count')} docs)", ""]
    for m, v in report["modes"].items():
        if v.get("skipped"):
            lines.append(f"> `{m}` skipped — {v['reason']}.")
    if ran:
        cols = ["recall@1", "recall@5", "recall@10", "hit@5", "mrr@10", "ndcg@10"]
        lines += ["", "## Overall", "", "| mode | " + " | ".join(cols) + " |",
                  "|---|" + "---|" * len(cols)]
        for m, v in ran.items():
            lines.append(f"| {m} | " + " | ".join(f"{v['summary'][c]:.3f}" for c in cols) + " |")
        cats = sorted({c for v in ran.values() for c in v["by_category"]})
        lines += ["", "## By query type (Recall@5 / MRR@10)", "",
                  "| mode | " + " | ".join(f"{c} (n={next(iter(ran.values()))['by_category'][c]['n']})"
                                           for c in cats) + " |",
                  "|---|" + "---|" * len(cats)]
        for m, v in ran.items():
            lines.append(f"| {m} | " + " | ".join(
                f"{v['by_category'][c]['recall@5']:.2f} / {v['by_category'][c]['mrr@10']:.2f}"
                for c in cats) + " |")
        worst_mode = list(ran)[-1]
        misses = [r for r in ran[worst_mode]["per_query"] if r["hit@5"] == 0]
        if misses:
            lines += ["", f"## Misses for `{worst_mode}` (no relevant doc in top 5)", ""]
            lines += [f"- `{r['id']}` *{r['query']}* → got {', '.join(r['top3'])}" for r in misses]
    lines += ["", "Metrics: Recall@k = share of relevant docs in the top k; Hit@k = at least one "
              "relevant in top k; MRR = 1/rank of the first relevant doc; nDCG@10 = rank-discounted "
              "gain normalised by the ideal ranking.", ""]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evaluate SkillBridge retrieval")
    ap.add_argument("--modes", default="bm25,dense,hybrid")
    ap.add_argument("--out", default=REPORT_PATH)
    ap.add_argument("--json", default=None, help="optional path for the raw JSON report")
    args = ap.parse_args(argv)
    from rag.service import RAGService
    service = RAGService(autobuild=False)
    report = evaluate(service, load_queries(), modes=tuple(args.modes.split(",")))
    md = to_markdown(report)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
