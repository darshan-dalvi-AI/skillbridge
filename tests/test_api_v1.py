"""FastAPI /v1 endpoints (TestClient, LLM stubbed)."""
import llm
import pytest
from fastapi.testclient import TestClient

import roles_data as R
from backend import rag_routes
from backend.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_limits():
    rag_routes.llm_limiter.reset()
    rag_routes.search_limiter.reset()
    rag_routes._eval_cache.clear()
    yield


def _chat_ok(prompt, system=None, model=None, temperature=0.7, timeout=60):
    return "Focus on SQL and Python first [1].", None


def test_root_and_status():
    assert client.get("/").json()["version"] == "2.0"
    s = client.get("/v1/status").json()
    assert s["kb"]["by_kind"]["role"] == len(R.ROLE_REQUIREMENTS)
    assert "bm25" in s["modes_available"]


def test_search_and_validation():
    r = client.post("/v1/search", json={"query": "free resources to learn SQL", "mode": "bm25", "k": 3})
    assert r.status_code == 200 and r.json()["results"][0]["id"] == "skill:SQL"
    assert client.post("/v1/search", json={"query": "x"}).status_code == 422
    assert client.post("/v1/search", json={"query": "sql", "k": 99}).status_code == 422


def test_ask_is_grounded(monkeypatch):
    monkeypatch.setattr(llm, "chat", _chat_ok)
    r = client.post("/v1/ask", json={"question": "What should a data engineer learn?",
                                     "role": "Data Engineer", "skills": ["Python"]})
    j = r.json()
    assert r.status_code == 200 and j["grounded"] is True
    assert "role:Data Engineer" in [s["id"] for s in j["sources"]]
    assert j["retrieval"]["mode_used"] == "bm25"


def test_ask_without_key_is_503(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (None, "no_key"))
    assert client.post("/v1/ask", json={"question": "What is Docker?"}).status_code == 503


def test_roadmap_has_plan_and_real_links(monkeypatch):
    monkeypatch.setattr(llm, "chat", _chat_ok)
    j = client.post("/v1/roadmap", json={"role": "Data Analyst", "skills": ["Excel"],
                                         "hours_per_week": 8}).json()
    assert j["weekly_plan"] and j["timeline"]["hours_per_week"] == 8
    assert all(c["url"].startswith("https://") for links in j["resources"].values() for c in links)
    assert j["grounded"] is True


def test_roadmap_schedules_core_skills_before_bonus():
    j = client.post("/v1/roadmap", json={"role": "Data Analyst", "skills": ["Excel", "Python"],
                                         "generate": False}).json()
    scheduled = [it["skill"] for w in j["weekly_plan"] for it in w["items"]]
    core, bonus = j["gap"]["missing_core"], j["gap"]["missing_bonus"]
    assert scheduled[0] == core[0]
    last_core = max(scheduled.index(s) for s in core)
    assert all(scheduled.index(b) > last_core for b in bonus)


def test_roadmap_degrades_when_llm_is_down():
    r = client.post("/v1/roadmap", json={"role": "Data Analyst"})
    j = r.json()
    assert r.status_code == 200 and j["roadmap_error"] and j["weekly_plan"] and j["message"]


def test_roadmap_unknown_role():
    assert client.post("/v1/roadmap", json={"role": "Astronaut", "generate": False}).status_code == 404


def test_recommend_roles():
    j = client.post("/v1/roles/recommend", json={
        "text": "I build dashboards in Power BI and Excel, write SQL and know statistics"}).json()
    assert j["recommendations"][0]["role"] in {"Data Analyst", "Business Analyst"}
    assert client.post("/v1/roles/recommend", json={}).status_code == 422


def test_extract_analyze_and_catalogue():
    assert {"Python", "JavaScript"} <= set(client.post(
        "/v1/skills/extract", json={"text": "Python and js", "semantic": False}).json()["skills"])
    a = client.post("/v1/analyze", json={"role": "Data Analyst", "skills": ["Python"]}).json()
    assert 0 <= a["match_percent"] <= 100 and a["timeline"]["total_hours"] > 0
    assert len(client.get("/v1/roles", params={"branch": "Civil"}).json()) == len(R.BRANCHES["Civil"])
    assert client.get("/v1/roles/detail", params={"name": "UI/UX Designer"}).status_code == 200
    assert client.get("/v1/roles", params={"branch": "Astrology"}).status_code == 404


def test_llm_rate_limit(monkeypatch):
    monkeypatch.setattr(llm, "chat", _chat_ok)
    codes = [client.post("/v1/ask", json={"question": "What is Docker?"}).status_code
             for _ in range(rag_routes.llm_limiter.per_minute + 1)]
    assert codes[0] == 200 and codes[-1] == 429


def test_eval_endpoint_and_admin_guard():
    j = client.get("/v1/eval", params={"modes": "bm25"}).json()
    assert j["modes"]["bm25"]["summary"]["recall@5"] > 0.45
    assert "per_query" not in j["modes"]["bm25"]
    assert client.post("/v1/index/rebuild").status_code == 403


def test_ask_pins_role_and_missing_core_skills(monkeypatch):
    """The role's still-missing core skills are always in context, so their real course
    links (e.g. SQL's) are available even when the question didn't retrieve them."""
    from rag.service import get_service
    monkeypatch.setattr(llm, "chat", _chat_ok)
    expected = get_service().pinned_ids("Data Engineer", ["Python"])
    assert expected[0] == "role:Data Engineer" and len(expected) >= 3
    assert "skill:Python" not in expected                       # already known -> not pinned
    j = client.post("/v1/ask", json={"question": "What should a data engineer learn?",
                                     "role": "Data Engineer", "skills": ["Python"]}).json()
    ids = [s["id"] for s in j["sources"]]
    assert all(i in ids for i in expected)
    assert any(l["url"].startswith("https://") for s in j["sources"] for l in s["links"])


def test_mentor_style_and_history_reach_the_llm():
    from rag.generate import ANSWER_SYSTEM, MENTOR_SYSTEM
    from rag.service import get_service
    seen = {}

    def fake(prompt, system=None, temperature=0.3, **k):
        seen.update(prompt=prompt, system=system)
        return "Start with SQL [1].", None

    history = [{"role": "user", "content": "What should I learn first?"},
               {"role": "assistant", "content": "SQL first."}]
    out = get_service().ask("and after that?", role="Data Analyst", skills=["Excel"],
                            history=history, style="mentor", chat_fn=fake)
    assert seen["system"] == MENTOR_SYSTEM
    assert "Earlier conversation" in seen["prompt"] and "What should I learn first?" in seen["prompt"]
    assert out["grounded"] and out["retrieval"]["pinned"]
    get_service().ask("What is SQL?", chat_fn=fake)                 # API default stays strict
    assert seen["system"] == ANSWER_SYSTEM and "Earlier conversation" not in seen["prompt"]
