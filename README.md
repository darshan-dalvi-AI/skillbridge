# 🎯 SkillBridge — AI Career Guidance & Skill-Gap Analyzer

> Upload your resume or pick your skills, choose a target role, and get an
> instant skill-gap report **plus an AI-generated personalized learning roadmap.**

![Python](https://img.shields.io/badge/Python-3.10+-00f5ff?style=flat-square&logo=python&logoColor=white&labelColor=04060d)
![Streamlit](https://img.shields.io/badge/Streamlit-1.35+-7b2ff7?style=flat-square&logo=streamlit&logoColor=white&labelColor=04060d)
![FastAPI](https://img.shields.io/badge/FastAPI-RAG_API-00f5ff?style=flat-square&logo=fastapi&logoColor=white&labelColor=04060d)
![OpenRouter](https://img.shields.io/badge/OpenRouter-LLM_%2B_embeddings-7b2ff7?style=flat-square&labelColor=04060d)
![NLP](https://img.shields.io/badge/NLP-Skill_Extraction-00f5a0?style=flat-square&labelColor=04060d)
![CI](https://github.com/darshan-dalvi-AI/skillbridge/actions/workflows/ci.yml/badge.svg)

**🔗 Live demo:** **https://skillbridge-darshan.streamlit.app**

**📡 Live API docs:** **https://p01--skillbridge-api--bysjfqj4xb8r.code.run/docs**

> A project by **Darshan Dalvi** · Computer Engineering

**© 2026 Darshan Dalvi — All rights reserved.** The code is public for viewing & evaluation only; please do not copy or reuse it without permission (see [LICENSE](LICENSE)).

---

## 🧩 The problem

Students don't know **how far** they are from their dream job or **what to
learn next**. SkillBridge measures the gap between a student's current
skills and a target role, then generates a concrete roadmap to close it.

## ✨ Features

- 📄 **Resume upload** — extracts skills automatically from a PDF
- ✅ **Manual skill select** — alternative to uploading
- 🎯 **121 target roles** — AI/ML Engineer, Data Analyst, Frontend, Backend, and more
- 📊 **Visual gap report** — match score, skills you have ✓, skills missing ✗
- 🤖 **AI roadmap** — an LLM (via OpenRouter) generates an ordered learning plan with free resources
- 🔎 **RAG search API** — FastAPI service that answers career questions with cited sources
- 💼 **Live job data** — ranks the skills real job ads in India ask for (Adzuna API), with a curated fallback
- 📥 **PDF report and course links** — download your results and open courses for missing skills
- 🎨 **Futuristic glassmorphism UI** — animated, modern, mobile-friendly

## 🏗️ Architecture

```
        ┌──────────────────────────────┐
        │   Resume PDF  OR  Skill pick  │
        └──────────────┬───────────────┘
                       ▼
        ┌──────────────────────────────┐
        │  analyzer.extract_skills()    │  ← NLP: keyword + alias matching
        └──────────────┬───────────────┘
                       ▼
        ┌──────────────────────────────┐
        │  analyzer.analyze_gap()       │  ← compare vs roles_data.py
        │  → match %, matched, missing  │
        └──────────────┬───────────────┘
                       ▼
        ┌──────────────────────────────┐
        │  Visual gap report (Streamlit)│
        └──────────────┬───────────────┘
                       ▼
        ┌──────────────────────────────┐
        │  LLM → personalized roadmap   │  ← AI generation
        └──────────────────────────────┘
```

## 📂 Project structure

| File | Role |
|---|---|
| `app.py` | Streamlit UI + AI roadmap generation |
| `analyzer.py` | PDF parsing, skill extraction (NLP), gap logic |
| `roles_data.py` | Role→skills database + skill aliases |
| `llm.py` | All AI calls through OpenRouter, with fallback models |
| `jobs_api.py` | Live job-ad skills from the Adzuna API |
| `rag/` | Knowledge base, search, answer generation, retrieval evaluation |
| `backend/` | FastAPI REST API |
| `tests/` | 113 automated tests (pytest) |
| `requirements.txt` | Dependencies |

## 🔎 RAG search API and results

A FastAPI service searches 585 knowledge-base documents (121 roles, 455 skills) and
answers with citations. Any link that is not in the sources is removed.

Search quality on 53 hand-labelled queries:

| Search mode | Recall@5 | MRR@10 |
|---|---|---|
| Keyword (BM25) baseline | 0.54 | 0.56 |
| **Embeddings (default)** | **0.91** | **0.88** |
| Hybrid (BM25 + embeddings) | 0.77 | 0.76 |

The biggest gain is on questions that describe a skill without naming it.
Endpoints, guardrails and the full evaluation are in [RAG_API.md](RAG_API.md).

## ✅ Tests and deployment

- 113 automated tests run on every push with GitHub Actions
- CI also builds the Docker image and smoke-tests the running API
- App is hosted on Streamlit Cloud, API on Northflank (Docker, auto-deployed from `main`)

```bash
pip install -r requirements.txt -r requirements-api.txt pytest httpx
pytest -q
```

## 🛠️ Tech stack

Python · Streamlit · FastAPI · OpenRouter (LLM + embeddings) · pdfplumber ·
custom NLP (keyword + alias matching) · BM25 · pytest · Docker · GitHub Actions ·
glassmorphism CSS.

## 🚀 Run locally

```bash
git clone https://github.com/darshan-dalvi-AI/skillbridge.git
cd skillbridge
pip install -r requirements.txt
mkdir -p .streamlit
echo 'OPENROUTER_API_KEY = "your-key"' > .streamlit/secrets.toml
streamlit run app.py
```

## ☁️ Deploy free (Streamlit Cloud)

1. Push to a **public GitHub repo**
2. **share.streamlit.io** → New app → select repo
3. Advanced → Secrets → `OPENROUTER_API_KEY = "your-key"`
4. Deploy → public `*.streamlit.app` link 🎉

## 🔮 Future scope

- More roles + sub-specializations

## 📌 What I learned

- NLP skill extraction with keyword + alias matching and word-boundary regex
- Weighted scoring logic (core vs bonus skills)
- PDF text extraction with pdfplumber
- Prompt engineering for structured roadmap generation
- Modular code design (UI / logic / data kept separate)

---

*Built by **Darshan Dalvi** · [LinkedIn](https://www.linkedin.com/in/darshan-dalvi-844a31289) · [GitHub](https://github.com/darshan-dalvi-AI)*
