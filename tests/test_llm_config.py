"""llm.py config parsing tolerates common dashboard copy-paste mistakes."""
import pytest

import llm


@pytest.mark.parametrize("raw", [
    "sk-or-v1-abc123def456",
    '"sk-or-v1-abc123def456"',
    "'sk-or-v1-abc123def456'",
    '  "sk-or-v1-abc123def456"  ',
    'OPENROUTER_API_KEY = "sk-or-v1-abc123def456"',
    "OPENROUTER_API_KEY=sk-or-v1-abc123def456",
    "Bearer sk-or-v1-abc123def456",
    'OPENROUTER_API_KEY = "sk-or-v1-abc123def456"\nOPENROUTER_MODEL = "google/gemini-2.0-flash-001"',
    "my key is sk-or-v1-abc123def456 thanks",
])
def test_key_is_cleaned(monkeypatch, raw):
    monkeypatch.setenv("OPENROUTER_API_KEY", raw)
    assert llm.get_key() == "sk-or-v1-abc123def456"


def test_non_openrouter_key_is_left_alone(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "AQ.some-other-provider-key")
    assert llm.get_key() == "AQ.some-other-provider-key"


def test_status_reports_key_format_without_leaking_it(monkeypatch, tmp_path):
    from rag.service import RAGService
    monkeypatch.setenv("OPENROUTER_API_KEY", '"sk-or-v1-secret"')
    svc = RAGService(index_path=str(tmp_path / "none.json"), autobuild=False)
    status = svc.status()
    assert status["llm"]["configured"] and status["llm"]["key_looks_valid"]
    assert "secret" not in str(status)
    monkeypatch.setenv("OPENROUTER_API_KEY", "AQ.not-an-openrouter-key")
    assert svc.status()["llm"]["key_looks_valid"] is False
