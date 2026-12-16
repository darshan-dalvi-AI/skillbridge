"""AI-credit health check + semantic-inference noise guards."""
import json
import os

import pytest
from fastapi.testclient import TestClient

import llm
import semantic
from backend import rag_routes
from backend.main import app

_REAL_CHAT = llm.chat        # conftest stubs llm.chat per test; these tests need the real one


# ------------------------------------------------------------------ /v1/health/ai
class _Resp:
    def __init__(self, code, data=None):
        self.status_code, self._data = code, data

    def json(self):
        return {"data": self._data}


def _fake_get(key_code=200, key_data=None, credits=None):
    def get(url, headers=None, timeout=None):
        if url.endswith("/key"):
            return _Resp(key_code, key_data or {})
        if url.endswith("/credits"):
            return _Resp(200 if credits else 404, credits)
        raise AssertionError(url)
    return get


@pytest.mark.parametrize("key_code,key_data,credits,expected", [
    (200, {"limit_remaining": None}, {"total_credits": 10, "total_usage": 2}, "ok"),
    (200, {"limit_remaining": None}, {"total_credits": 5, "total_usage": 4.8}, "low_credits"),
    (200, {"limit_remaining": 0.1}, None, "low_credits"),
    (401, None, None, "invalid_key"),
    (500, None, None, "unknown"),
    (200, {}, None, "ok"),                     # balance unknown but key works
])
def test_credit_status(monkeypatch, key_code, key_data, credits, expected):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    monkeypatch.setattr(llm.requests, "get", _fake_get(key_code, key_data, credits))
    monkeypatch.setattr(llm, "FREE_CHAT_MODELS", [])           # paid-only setup
    out = llm.credit_status()
    assert out["status"] == expected
    assert set(out) <= {"status", "check"}                     # never amounts


def test_low_credit_with_free_models_is_not_down(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    monkeypatch.setattr(llm.requests, "get", _fake_get(
        200, {"limit_remaining": None}, {"total_credits": 5, "total_usage": 5}))
    assert llm.credit_status()["status"] == "free_models"


# ------------------------------------------------------------------ free-first chat chain
class _Post:
    def __init__(self, code, text="", content=None):
        self.status_code, self.text, self._content = code, text, content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _fake_post(script):
    """script: {model: (code, text, content)}; records the order models were tried."""
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        m = json["model"]
        calls.append(m)
        code, text, content = script.get(m, (500, "boom", None))
        return _Post(code, text, content)
    return post, calls


def test_chat_tries_free_models_first(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    post, calls = _fake_post({llm.FREE_CHAT_MODELS[0]: (200, "", "free answer")})
    monkeypatch.setattr(llm.requests, "post", post)
    assert _REAL_CHAT("hi") == ("free answer", None)
    assert calls == [llm.FREE_CHAT_MODELS[0]]


def test_free_daily_cap_skips_other_free_models_then_uses_paid(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    cap = (429, "Rate limit exceeded: free-models-per-day. Add 10 credits", None)
    script = {m: cap for m in llm.FREE_CHAT_MODELS}
    script[llm.PAID_CHAT_MODELS[0]] = (200, "", "paid answer")
    post, calls = _fake_post(script)
    monkeypatch.setattr(llm.requests, "post", post)
    assert _REAL_CHAT("hi") == ("paid answer", None)
    assert calls == [llm.FREE_CHAT_MODELS[0], llm.PAID_CHAT_MODELS[0]]   # no wasted calls


def test_no_credit_402_skips_remaining_paid_models(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    cap = (429, "free-models-per-day", None)
    script = {m: cap for m in llm.FREE_CHAT_MODELS}
    script.update({m: (402, "Insufficient credits", None) for m in llm.PAID_CHAT_MODELS})
    post, calls = _fake_post(script)
    monkeypatch.setattr(llm.requests, "post", post)
    text, err = _REAL_CHAT("hi")
    assert text is None and err.startswith("402")
    assert calls == [llm.FREE_CHAT_MODELS[0], llm.PAID_CHAT_MODELS[0]]


def test_preferred_paid_model_does_not_jump_ahead_of_free(monkeypatch):
    monkeypatch.setattr(llm, "_cfg", lambda name, default="": (
        "google/gemini-2.0-flash-001" if name == "OPENROUTER_MODEL" else default))
    chain = llm.chat_models()
    assert llm.is_free_model(chain[0])
    assert chain.index("google/gemini-2.0-flash-001") == len(llm.FREE_CHAT_MODELS)


def test_credit_status_ignores_malformed_balance(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "sk-or-v1-test1234567890")
    monkeypatch.setattr(llm.requests, "get",
                        _fake_get(200, {"limit_remaining": None}, {"unexpected": 1}))
    assert llm.credit_status() == {"status": "ok"}


def test_credit_status_no_key(monkeypatch):
    monkeypatch.setattr(llm, "get_key", lambda: "")
    assert llm.credit_status() == {"status": "no_key"}


@pytest.mark.parametrize("status,code", [("ok", 200), ("unknown", 200), ("free_models", 200),
                                         ("low_credits", 503), ("invalid_key", 503),
                                         ("no_key", 503)])
def test_ai_health_endpoint(monkeypatch, status, code):
    rag_routes._ai_health.update(t=0.0, out=None)
    monkeypatch.setattr(llm, "credit_status", lambda: {"status": status})
    c = TestClient(app)
    r = c.get("/v1/health/ai")
    assert r.status_code == code and r.json() == {"ai": status}
    assert c.head("/v1/health/ai").status_code == code         # UptimeRobot uses HEAD
    rag_routes._ai_health.update(t=0.0, out=None)


# ------------------------------------------------------------------ semantic noise
def test_noise_lines_are_not_embedded():
    text = ("Test Student - Resume\n"
            "Email: test.student@example.com | github.com/teststudent\n"
            "EDUCATION: B.E. Computer Engineering, 2026\n"
            "Phone +91 98765 43210 and Pune\n"
            "Trained CNNs that classify images of plant leaves\n"
            "Built SQL queries to find top customers")
    chunks = semantic._split_sentences(text)
    assert chunks == ["Trained CNNs that classify images of plant leaves",
                      "Built SQL queries to find top customers"]


def test_project_lines_mentioning_be_or_college_words_survive():
    # "be" as a verb, and long project sentences, are not education noise
    s = semantic._split_sentences("Designed a REST API that will be deployed on AWS Lambda. "
                                  "Built a college event app in Flutter with Firebase auth, "
                                  "push notifications, offline sync and an admin dashboard")
    assert len(s) == 2


def test_all_noise_text_returns_nothing():
    assert semantic._split_sentences("john@doe.com | +91 98765 43210") == []


def test_pdf_style_single_line_keeps_project_content():
    # the in-browser PDF reader used to join a whole page into ONE line, so the e-mail
    # and the project text shared a chunk — the project text must survive
    text = ("Test Student Resume Email: test.student@example.com github.com/teststudent "
            "PROJECTS: Sales dashboard in Power BI analysing 50k rows")
    chunks = semantic._split_sentences(text)
    assert len(chunks) == 1
    assert "Sales dashboard in Power BI" in chunks[0]
    assert "@" not in chunks[0] and "github" not in chunks[0].lower()


def test_one_sentence_contributes_at_most_per_chunk_max(tmp_path, monkeypatch):
    names = [f"Skill{i}" for i in range(8)]
    vecs = {n: semantic._normalize([1.0, 0.05 * i]) for i, n in enumerate(names)}
    p = os.path.join(str(tmp_path), "idx.json")
    with open(p, "w") as f:
        json.dump({"model": "m", "dim": 2, "vectors": vecs}, f)
    monkeypatch.setattr(semantic, "INDEX_PATH", p)
    semantic._load_index.cache_clear()
    monkeypatch.setattr(semantic, "embed_texts",
                        lambda texts, api_key=None, model=None, output_dim=None,
                        task_type="RETRIEVAL_QUERY":
                        ([semantic._normalize([1.0, 0.0]) for _ in texts], model, None))
    added, meta = semantic.infer_skills("one vague line about many things", [], threshold=0.3)
    assert len(added) == semantic.PER_CHUNK_MAX
    assert set(meta["scores"]) == set(added)
    semantic._load_index.cache_clear()
