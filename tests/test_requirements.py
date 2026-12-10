"""Deployment guards for requirements.txt (Streamlit Cloud installs exactly this file)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _packages():
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
        lines = [l.split("#")[0].strip() for l in f]
    return {re.split(r"[<>=\[ ]", l)[0].lower() for l in lines if l}


def test_google_sign_in_dependencies_present():
    # st.login() uses Authlib's Starlette client, which imports httpx. Missing httpx made
    # /auth/login return 500 ("No module named 'httpx'") on the live app (Dec 2026).
    pk = _packages()
    assert "authlib" in pk and "httpx" in pk


def test_core_runtime_dependencies_present():
    assert {"streamlit", "requests", "plotly", "fpdf2", "pdfplumber"} <= _packages()
