"""Grounded generation guardrails + the evaluation harness."""
from rag import kb
from rag.eval.metrics import hit_at_k, mrr, ndcg_at_k, precision_at_k, recall_at_k
from rag.eval.run_eval import evaluate, load_queries, to_markdown
from rag.generate import check_citations, format_context, grounded_answer, guard_links
from rag.service import RAGService


def _hits(*ids):
    return [{"id": i, "score": 1.0, "doc": kb.doc_index()[i]} for i in ids]


# ------------------------------------------------------------------ guardrails
def test_link_guard_keeps_kb_links_and_strips_invented_ones():
    text = "Use https://docs.docker.com/get-started/ not https://evil.example.com/x."
    out, removed = guard_links(text, ["https://docs.docker.com/get-started/"])
    assert "https://docs.docker.com/get-started/" in out
    assert removed == ["https://evil.example.com/x"]


def test_citation_check():
    assert check_citations("a [1] b [3] c [9]", 3) == ([1, 3], [9])


def test_grounded_answer_cites_and_guards():
    hits = _hits("skill:Docker", "role:Data Engineer")

    def chat(prompt, system=None, temperature=0.3):
        assert "[1] Docker (skill)" in prompt and "Never invent URLs" in system
        return ("Learn Docker [1] via https://docs.docker.com/get-started/ and "
                "https://fake.example.com [2].", None)

    out = grounded_answer("how do I learn docker", hits, chat_fn=chat)
    assert out["grounded"] is True
    assert [c["id"] for c in out["citations"]] == ["skill:Docker", "role:Data Engineer"]
    assert "https://docs.docker.com/get-started/" in out["answer"]
    assert out["removed_links"] == ["https://fake.example.com"]


def test_no_hits_and_errors():
    assert grounded_answer("x", [], chat_fn=lambda *a, **k: ("x", None))["grounded"] is False
    assert grounded_answer("q", _hits("skill:SQL"),
                           chat_fn=lambda *a, **k: (None, "no_key")) == {"error": "no_key"}


def test_context_numbers_sources_with_links():
    ctx, sources = format_context(_hits("skill:SQL"))
    assert ctx.startswith("[1] SQL (skill)") and sources[0]["links"]


# ------------------------------------------------------------------ evaluation
def test_metrics():
    ranked, rel = ["a", "b", "c", "d"], {"b", "d", "z"}
    assert recall_at_k(ranked, rel, 2) == 1 / 3
    assert precision_at_k(ranked, rel, 2) == 0.5
    assert hit_at_k(ranked, rel, 1) == 0.0 and hit_at_k(ranked, rel, 2) == 1.0
    assert mrr(ranked, rel) == 0.5
    assert 0 < ndcg_at_k(ranked, rel, 4) < 1
    assert ndcg_at_k(["b", "d", "z"], rel, 3) == 1.0


def test_eval_set_is_valid():
    ids, qs = set(kb.doc_index()), load_queries()
    assert len(qs) >= 50 and len({q["id"] for q in qs}) == len(qs)
    assert all(r in ids for q in qs for r in q["relevant"])
    assert {q["category"] for q in qs} == {"keyword", "paraphrase", "branch"}


def test_bm25_baseline_and_dense_skip(tmp_path):
    svc = RAGService(index_path=str(tmp_path / "none.json"), autobuild=False)
    rep = evaluate(svc, load_queries(), modes=("bm25", "hybrid"))
    bm25 = rep["modes"]["bm25"]
    assert bm25["summary"]["recall@5"] > 0.45
    assert bm25["by_category"]["keyword"]["hit@5"] >= 0.9
    assert rep["modes"]["hybrid"]["skipped"] is True
    md = to_markdown(rep)
    assert "| bm25 |" in md and "skipped" in md


def test_referenced_sources_without_citation_markers():
    """An answer that drops [n] but quotes a source's real link or names it still
    surfaces those sources (the app shows them under the answer)."""
    from rag.generate import referenced_sources
    sources = [
        {"n": 1, "title": "SQL", "links": [{"title": "SQLBolt", "url": "https://sqlbolt.com/"}]},
        {"n": 2, "title": "Data Analyst", "links": []},
        {"n": 3, "title": "Tableau", "links": [{"title": "T", "url": "https://tableau.example/x"}]},
        {"n": 4, "title": "Go", "links": []},
    ]
    text = "Learn it at [SQLBolt](https://sqlbolt.com/) — key for any data analyst. Going forward..."
    got = [s["n"] for s in referenced_sources(text, sources)]
    assert got == [1, 2]                          # link match + title match; 'Go' too short
    assert [s["n"] for s in referenced_sources("x [3]", sources, {3})] == [3]
