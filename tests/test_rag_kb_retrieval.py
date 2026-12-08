"""Knowledge base + retrieval (BM25, dense index, hybrid RRF, fallbacks)."""
import zlib
from collections import Counter

import llm
import roles_data as R
from rag import kb
from rag.retrieval import BM25, DenseIndex, Retriever, _pack, _unpack, rrf
from rag.text import tokenize

DOCS = list(kb.get_documents())


# ------------------------------------------------------------------ knowledge base
def test_kb_counts_and_unique_ids():
    kinds = Counter(d["kind"] for d in DOCS)
    assert kinds["role"] == len(R.ROLE_REQUIREMENTS)
    assert kinds["skill"] == len(set(R.MASTER_SKILLS))
    assert kinds["branch"] == len(R.BRANCHES)
    assert len({d["id"] for d in DOCS}) == len(DOCS)


def test_role_doc_lists_core_skills_and_salary():
    d = kb.doc_index()["role:AI Engineer"]
    for s in R.ROLE_REQUIREMENTS["AI Engineer"]["core"]:
        assert s in d["text"]
    assert "LPA" in d["text"]


def test_skill_doc_has_verified_links_and_roles():
    d = kb.doc_index()["skill:Docker"]
    assert d["meta"]["courses"][0]["url"].startswith("https://")
    assert "Cloud / DevOps Engineer" in d["meta"]["core_roles"]


def test_kb_version_is_deterministic():
    assert kb.kb_version() == kb.kb_version(kb.build_documents())


# ------------------------------------------------------------------ sparse
def test_tokenizer_keeps_technical_terms():
    toks = set(tokenize("C++, C#, Node.js and CI/CD pipelines"))
    assert {"c++", "c#", "node.js", "node", "ci/cd", "pipeline"} <= toks


def test_bm25_keyword_queries_and_title_boost():
    b = BM25(DOCS)
    assert b.search("what skills does a data engineer need", 1)[0][0] == "role:Data Engineer"
    assert b.search("free resources to learn SQL", 1)[0][0] == "skill:SQL"


def test_bm25_kind_filter():
    assert all(i.startswith("role:") for i, _ in BM25(DOCS).search("python data", 10, {"role"}))


def test_rrf_rewards_agreement():
    fused = dict(rrf([("a", 9), ("b", 8), ("c", 7)], [("b", 9), ("a", 8), ("d", 7)]))
    assert fused["a"] == fused["b"] > fused["c"]


# ------------------------------------------------------------------ dense
def test_float16_roundtrip():
    v = [0.123456, -0.5, 0.0, 0.999]
    assert all(abs(a - b) < 1e-3 for a, b in zip(v, _unpack(_pack(v), 4)))


def _fake_embed(texts, model=None, timeout=60):
    """Deterministic stand-in for OpenRouter: hashed bag-of-tokens, 64 dims."""
    out = []
    for t in ([texts] if isinstance(texts, str) else texts):
        v = [0.0] * 64
        for tok in tokenize(t):
            v[zlib.crc32(tok.encode()) % 64] += 1.0
        out.append(v)
    return out, model or "fake-embed", None


def test_dense_build_persist_and_hybrid(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "embed", _fake_embed)
    small = DOCS[:40] + [kb.doc_index()["skill:Docker"], kb.doc_index()["role:Data Engineer"]]
    path = str(tmp_path / "idx.json")
    info = DenseIndex(path).build(small, "v1", batch=16)
    assert info["available"] and info["count"] == len(small) and info["dim"] == 64

    loaded = DenseIndex(path, expected_kb_version="v1")
    assert loaded.available and not loaded.stale
    assert DenseIndex(path, expected_kb_version="newer").stale

    r = Retriever(small, BM25(small), loaded)
    hits, used, note = r.search("Docker containers", 3, "hybrid")
    # the toy embedder isn't semantic, so check fusion mechanics, not exact ranking
    assert used == "hybrid" and note is None and "skill:Docker" in [h["id"] for h in hits]
    assert r.search("Docker containers", 3, "dense")[1] == "dense"


def test_no_index_falls_back_to_bm25(tmp_path):
    r = Retriever(DOCS, BM25(DOCS), DenseIndex(str(tmp_path / "missing.json")))
    hits, used, note = r.search("learn SQL", 3, "hybrid")
    assert used == "bm25" and "fell back" in note and hits


def test_provider_error_falls_back_to_bm25(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "embed", _fake_embed)
    small = DOCS[:20]
    path = str(tmp_path / "idx.json")
    DenseIndex(path).build(small, "v")
    monkeypatch.setattr(llm, "embed", lambda *a, **k: (None, None, "429 rate limited"))
    hits, used, note = Retriever(small, BM25(small), DenseIndex(path)).search("python", 3, "hybrid")
    assert used == "bm25" and "429" in note
