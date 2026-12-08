# SkillBridge API v2 — FastAPI + Hybrid RAG

A production-style Retrieval-Augmented Generation service for career guidance:
hybrid search over a curated career knowledge base, grounded answers with
citations, learning roadmaps that only use verified links, a retrieval
evaluation harness, Docker packaging and a public deployment.

- **Live API docs:** `https://skillbridge-api-2vks.onrender.com/docs`
- **Status:** `GET /v1/status` · **Eval:** `GET /v1/eval`

## Architecture

```
            roles_data.py + courses_data.py   (121 roles · 455 skills · 9 branches)
                              │  rag/kb.py — rebuilt from source, versioned by content hash
                              ▼
                  585 knowledge-base documents
             ┌────────────────┴─────────────────┐
             ▼                                  ▼
   BM25 (rag/retrieval.py)          Dense index — OpenRouter embeddings
   pure Python, inverted index,     text-embedding-3-small, unit-normalised,
   exact-title field boost          float16/base64 on disk, numpy cosine
             └──────── Reciprocal Rank Fusion ──┘   (falls back to BM25 if dense is down)
                              ▼
                 top-k sources  ──►  rag/generate.py
                                     • numbered context, "cite like [n]"
                                     • link guard: strips any URL not in the sources
                                     • citation check → grounded true/false
                              ▼
                 FastAPI /v1 (backend/rag_routes.py)
                 CORS · per-IP + daily rate limits on LLM routes · Pydantic validation
```

## Endpoints

| Method | Path | What it does |
|---|---|---|
| GET | `/v1/status` | KB size, index state (dense model/dim/stale), available modes |
| POST | `/v1/search` | Retrieve docs — `mode`: `hybrid` · `bm25` · `dense`; filter by `kinds` |
| POST | `/v1/ask` | Grounded career Q&A with `[n]` citations (+ optional role/skills context) |
| POST | `/v1/roadmap` | Gap analysis + week-by-week plan + LLM roadmap using **only verified course links** |
| POST | `/v1/roles/recommend` | Best-fit roles from résumé text/skills (coverage × semantic rank) |
| POST | `/v1/skills/extract` | Keyword + embedding-inferred skills from text |
| POST | `/v1/analyze` | Match %, readiness, timeline, missing skills by demand, category coverage |
| GET | `/v1/roles`, `/v1/roles/detail?name=`, `/v1/branches` | Catalogue |
| GET | `/v1/eval` | Runs the retrieval evaluation on the server (cached 1 h) |
| POST | `/v1/index/rebuild` | Admin-only (`X-Admin-Token`) dense-index rebuild |

The original account/persistence endpoints (`/register`, `/login`, `/profile/{id}`, …) are unchanged.

```bash
curl -X POST https://skillbridge-api-2vks.onrender.com/v1/search \
  -H "content-type: application/json" \
  -d '{"query": "how do I learn to package apps in containers", "k": 3}'

curl -X POST https://skillbridge-api-2vks.onrender.com/v1/ask \
  -H "content-type: application/json" \
  -d '{"question": "What should I learn first?", "role": "Data Engineer", "skills": ["Python"]}'
```

## Guardrails

- **Grounding:** the model only sees retrieved sources and must cite them; uncited answers are flagged `grounded: false`.
- **Link guard:** any URL not present in the retrieved sources is replaced — no hallucinated course links.
- **Cost protection:** LLM routes are limited per visitor (`RAG_LLM_PER_MINUTE`, default 5) and globally per day (`RAG_LLM_PER_DAY`, default 300).
- **Graceful degradation:** no key / provider error → BM25 search still works, roadmaps still return the deterministic plan and resources.
- **Secrets:** read from env / `.streamlit/secrets.toml`; `.dockerignore` keeps them out of images.

## Retrieval evaluation

53 hand-labelled queries in three groups — **keyword** (names the role/skill),
**paraphrase** (describes it without naming it) and **branch**. Metrics: Recall@k,
Hit@k, MRR@10, nDCG@10. Full report: [`rag/eval/report.md`](rag/eval/report.md).

BM25 baseline (no API key needed):

| mode | Recall@5 | MRR@10 | keyword R@5 | paraphrase R@5 |
|---|---|---|---|---|
| bm25 | 0.539 | 0.560 | 1.00 | 0.22 |

BM25 is near-perfect when the query names the skill but fails on paraphrases
("package apps in containers" never reaches Docker) — the gap dense and hybrid
retrieval are meant to close. Run `build_rag_index.bat` to embed the KB and
regenerate the report with dense and hybrid numbers.

## Run it

```bash
# local (Windows): double-click run_api.bat  → http://127.0.0.1:8000/docs
uvicorn backend.main:app --port 8000

# Docker
docker compose up --build            # reads OPENROUTER_API_KEY from .env

# tests
pip install -r requirements-dev.txt && pytest -q
```

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — | Required for `/ask`, `/roadmap` and dense/hybrid search |
| `OPENROUTER_MODEL` | `google/gemini-2.0-flash-001` | Chat model |
| `OPENROUTER_EMBED_MODEL` | `openai/text-embedding-3-small` | Embedding model |
| `DATABASE_URL` | SQLite | Postgres for accounts (Neon) |
| `RAG_AUTOBUILD` | `1` | Build the dense index at boot if missing/stale |
| `RAG_LLM_PER_MINUTE` / `RAG_LLM_PER_DAY` | `5` / `300` | Rate limits |
| `CORS_ORIGINS` | `*` | Allowed browser origins |
| `ADMIN_TOKEN` | — | Enables `POST /v1/index/rebuild` |

## Deploy

- **Existing service** (`skillbridge-api`, native Python on Render) auto-deploys v2 on
  every push — add `OPENROUTER_API_KEY` under *Environment*.
- **Docker service:** Render → *New + → Blueprint* → this repo → paste
  `OPENROUTER_API_KEY` → Apply. `render.yaml` defines only `skillbridge-rag-api`.
- CI (`.github/workflows/ci.yml`) runs the test suite **and** builds + smoke-tests
  the Docker image on every push.
