"""
build_index.py — build the dense KB index offline
=================================================
    python -m rag.build_index            # reads OPENROUTER_API_KEY from env / secrets.toml

Writes rag/index/kb_embeddings.json (float16, ~2.4 MB). Commit it so the deployed
API starts with hybrid search instantly instead of building at boot.
"""

import sys

import llm
from rag.service import RAGService


def main():
    if not llm.get_key():
        print("ERROR: no OpenRouter key. Set OPENROUTER_API_KEY (env or .streamlit/secrets.toml).")
        return 1
    svc = RAGService(autobuild=False)
    if svc.dense.available and not svc.dense.stale:
        print(f"Index is already current ({svc.dense.info()['count']} docs). Rebuilding anyway.")
    print(f"Embedding {len(svc.docs)} knowledge-base documents via OpenRouter...")
    info = svc.dense.build(svc.docs, svc.kb_version, log=lambda m: print("  " + m))
    print(f"DONE: {info['count']} docs, model {info['model']}, dim {info['dim']} -> {svc.dense.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
