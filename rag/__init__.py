"""
rag — SkillBridge Retrieval-Augmented Generation engine
=======================================================
Knowledge base (kb.py)  ->  retrieval (retrieval.py: BM25 + dense + hybrid RRF)
                        ->  grounded generation (generate.py: cited, link-guarded)
                        ->  service layer (service.py) used by the FastAPI routes.

Evaluation harness lives in rag/eval (Recall@k, MRR, nDCG for bm25/dense/hybrid).
"""

__version__ = "2.0.0"
