"""Test setup: make the skillgap modules importable and keep every test hermetic."""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Never build or load a real dense index from the test suite.
os.environ.setdefault("RAG_AUTOBUILD", "0")
os.environ.setdefault("RAG_INDEX_PATH",
                      os.path.join(tempfile.gettempdir(), "skillbridge-tests-no-index.json"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Block real OpenRouter calls — a test that needs the LLM stubs it explicitly."""
    import llm
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (None, "network disabled in tests"))
    monkeypatch.setattr(llm, "embed", lambda *a, **k: (None, None, "network disabled in tests"))
