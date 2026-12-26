# SkillBridge API v2 — FastAPI + Hybrid RAG

A production-style Retrieval-Augmented Generation service for career guidance:
hybrid search over a curated career knowledge base, grounded answers with
citations, learning roadmaps that only use verified links, a retrieval
evaluation harness, Docker packaging and a public deployment.

- **Live API docs:** `https://p01--skillbridge-api--bysjfqj4xb8r.code.run/docs`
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
| POST | `/v1/ask` | Grounded career Q&A with `[n]` citations (+ optional role/skills context — the role and its still-missing core skills are always pinned into the sources, so their real course links are available) |
| POST | `/v1/roadmap` | Gap analysis + week-by-week plan + LLM roadmap using **only verified course links** |
| POST | `/v1/roles/recommend` | Best-fit roles from résumé text/skills (coverage × semantic rank) |
| POST | `/v1/skills/extract` | Keyword + embedding-inferred skills from text |
| POST | `/v1/analyze` | Match %, readiness, timeline, missing skills by demand, category coverage |
| GET | `/v1/roles`, `/v1/roles/detail?name=`, `/v1/branches` | Catalogue |
| GET | `/v1/eval` | Runs the retrieval evaluation on the server (cached 1 h) |
| POST | `/v1/index/rebuild` | Admin-only (`X-Admin-Token`) dense-index rebuild |

The account/persistence endpoints (`/register`, `/login`, `/profile/{id}`, …) are unchanged, plus
`PUT /users/{id}/password` and `DELETE /users/{id}` (delete the account and all its data; bearer
token required). `/login` and `/register` are rate-limited per username (`LOGIN_PER_MINUTE`, default 10).

The Streamlit app uses this same engine in-process: the **AI Mentor** (`style="mentor"`, with chat
history) and the **AI roadmap** show the knowledge-base sources they cite, with real course links.

```bash
curl -X POST https://p01--skillbridge-api--bysjfqj4xb8r.code.run/v1/search \
  -H "content-type: application/json" \
  -d '{"query": "how do I learn to package apps in containers", "k": 3}'

curl -X POST https://p01--skillbridge-api--bysjfqj4xb8r.code.run/v1/ask \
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

| mode | Recall@5 | Hit@5 | MRR@10 | nDCG@10 | keyword R@5 | paraphrase R@5 | branch R@5 |
|---|---|---|---|---|---|---|---|
| bm25 | 0.539 | 0.641 | 0.560 | 0.536 | 1.00 | 0.22 | 0.80 |
| **dense** (default) | **0.909** | **0.981** | **0.876** | **0.871** | 1.00 | **0.84** | 1.00 |
| hybrid (RRF) | 0.767 | 0.868 | 0.756 | 0.744 | 1.00 | 0.59 | 1.00 |

**Findings**

- BM25 is near-perfect when the query names the skill (R@5 1.00) but fails on
  paraphrases — "package apps in containers" never reaches Docker (R@5 0.22).
- Dense embeddings close that gap: paraphrase recall **0.22 → 0.84** (≈4×), with no
  loss on keyword queries.
- Equal-weight Reciprocal Rank Fusion was **worse than dense alone**: BM25 returns
  confident lexical false positives on paraphrases ("package apps" → Java, Flutter)
  that outvote the correct semantic hits. So **dense is the default**; hybrid and BM25
  stay selectable per request (`"mode"`), and hybrid still has the best MRR on
  keyword and branch queries.
- Next experiment: weighted / confidence-gated fusion, tuned on a held-out split so
  the 53-query set isn't over-fitted.

Reproduce: `build_rag_index.bat` (or `python -m rag.eval.run_eval`), or call
`GET /v1/eval` on the live server.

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

- **Live service** (`skillbridge-api` on Northflank): builds the `Dockerfile` and
  auto-deploys on every push to `main`. Set `OPENROUTER_API_KEY` and `DATABASE_URL`
  under *Environment*; port `8000`, readiness check on `/`.
- **Alternative (Render, Docker):** Render → *New + → Blueprint* → this repo → paste
  `OPENROUTER_API_KEY` → Apply. `render.yaml` defines only `skillbridge-rag-api`.
- CI (`.github/workflows/ci.yml`) runs the test suite **and** builds + smoke-tests
  the Docker image on every push.
