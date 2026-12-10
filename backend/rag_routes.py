"""
rag_routes.py — SkillBridge v1 API: RAG, analysis and catalogue endpoints
=========================================================================
Mounted under /v1 by backend/main.py. Everything is stateless (no login needed),
so the public demo works out of the box. Endpoints that call the LLM are
protected by a per-client rate limit plus a global daily cap, because a public
link otherwise lets anyone spend your OpenRouter credits.

Env knobs: RAG_LLM_PER_MINUTE (default 5), RAG_LLM_PER_DAY (300),
           RAG_SEARCH_PER_MINUTE (60), ADMIN_TOKEN (enables POST /v1/index/rebuild).
"""

import os
import threading
import time
from collections import defaultdict, deque
from typing import List, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from rag.service import get_service
from roles_data import BRANCHES, ROLE_REQUIREMENTS, ROLE_SALARY_IN

router = APIRouter(prefix="/v1")

Mode = Literal["hybrid", "bm25", "dense"]
Kind = Literal["role", "skill", "branch"]


# =============================================================== rate limiting
class RateLimiter:
    """Sliding 60-second window per client + a global per-day cap."""

    def __init__(self, name: str, per_minute: int, per_day: int):
        self.name, self.per_minute, self.per_day = name, per_minute, per_day
        self._hits = defaultdict(deque)
        self._day, self._count = time.strftime("%Y-%m-%d"), 0
        self._lock = threading.Lock()

    def check(self, client: str):
        now, today = time.time(), time.strftime("%Y-%m-%d")
        with self._lock:
            if today != self._day:
                self._day, self._count = today, 0
            if self.per_day and self._count >= self.per_day:
                raise HTTPException(429, f"Daily {self.name} limit reached for this demo server — "
                                         "please try again tomorrow.",
                                    headers={"Retry-After": "3600"})
            q = self._hits[client]
            while q and now - q[0] > 60:
                q.popleft()
            if self.per_minute and len(q) >= self.per_minute:
                wait = int(60 - (now - q[0])) + 1
                raise HTTPException(429, f"Too many {self.name} requests — wait {wait}s.",
                                    headers={"Retry-After": str(wait)})
            q.append(now)
            self._count += 1
            if len(self._hits) > 5000:                       # forget idle clients
                for key in [k for k, v in self._hits.items() if not v or now - v[-1] > 60]:
                    del self._hits[key]

    def reset(self):
        with self._lock:
            self._hits.clear()
            self._count = 0


llm_limiter = RateLimiter("AI", int(os.getenv("RAG_LLM_PER_MINUTE", "5")),
                          int(os.getenv("RAG_LLM_PER_DAY", "300")))
search_limiter = RateLimiter("search", int(os.getenv("RAG_SEARCH_PER_MINUTE", "60")),
                             int(os.getenv("RAG_SEARCH_PER_DAY", "20000")))


def client_id(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _raise_for(out: dict) -> dict:
    """Map service-level errors to HTTP errors."""
    err = out.get("error") if isinstance(out, dict) else None
    if not err:
        return out
    if err == "no_key":
        raise HTTPException(503, "AI generation is not configured on this server "
                                 "(OPENROUTER_API_KEY is missing).")
    if err == "unknown_role":
        raise HTTPException(404, "Unknown role — see GET /v1/roles for valid names.")
    if err == "empty_input":
        raise HTTPException(422, "Send résumé text and/or a list of skills.")
    if "402" in err:
        raise HTTPException(503, "The AI provider is out of credits.")
    if "429" in err:
        raise HTTPException(503, "The AI provider is rate-limiting — retry in a few seconds.")
    raise HTTPException(502, f"Upstream AI error: {err[:200]}")


# =============================================================== schemas
class SearchIn(BaseModel):
    query: str = Field(..., min_length=2, max_length=500,
                       examples=["how do I learn to package apps in containers"])
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Field("dense", description="dense (default; best on the eval), hybrid (RRF) or bm25")
    kinds: Optional[List[Kind]] = Field(None, description="restrict to role / skill / branch docs")


class AskIn(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000,
                          examples=["Which skills should I learn first to become a data engineer?"])
    role: Optional[str] = Field(None, max_length=80, examples=["Data Engineer"])
    skills: List[str] = Field(default_factory=list, max_length=100, examples=[["Python", "SQL"]])
    k: int = Field(6, ge=1, le=12)
    mode: Mode = Field("dense", description="dense (default; best on the eval), hybrid (RRF) or bm25")


class RoadmapIn(BaseModel):
    role: str = Field(..., max_length=80, examples=["AI Engineer"])
    skills: List[str] = Field(default_factory=list, max_length=200, examples=[["Python", "Git"]])
    hours_per_week: int = Field(10, ge=1, le=60)
    language: Literal["English", "Hindi", "Marathi"] = "English"
    generate: bool = Field(True, description="false = deterministic plan only (no LLM call)")


class ExtractIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=30000,
                      examples=["Built CNNs that classify images; deployed apps in containers. Python, SQL."])
    semantic: bool = Field(True, description="also infer implied skills with embeddings")


class AnalyzeIn(BaseModel):
    role: str = Field(..., max_length=80, examples=["Data Analyst"])
    skills: List[str] = Field(default_factory=list, max_length=200, examples=[["Python", "Excel"]])
    hours_per_week: int = Field(10, ge=1, le=60)


class RecommendIn(BaseModel):
    text: str = Field("", max_length=30000, description="résumé text (optional)")
    skills: List[str] = Field(default_factory=list, max_length=200, examples=[["Python", "SQL", "Excel"]])
    k: int = Field(5, ge=1, le=20)
    branch: Optional[str] = Field(None, examples=["Computer / IT"])
    mode: Mode = Field("dense", description="dense (default; best on the eval), hybrid (RRF) or bm25")


# =============================================================== meta
@router.get("/status", tags=["meta"], summary="Knowledge base, index and model status")
def status():
    return get_service().status()


_ai_health = {"t": 0.0, "out": None, "lock": threading.Lock()}
AI_HEALTH_TTL = 600          # seconds; a 5-minute uptime monitor hits OpenRouter ~6x/hour


@router.api_route("/health/ai", methods=["GET", "HEAD"], tags=["meta"],
                  summary="Can the AI features run? 200 ok / 503 no key, bad key or low credits")
def ai_health(response: Response):
    """For an uptime monitor: returns 503 when the OpenRouter key is missing or rejected,
    or the balance is below AI_CREDIT_ALERT_USD — so the owner gets an e-mail before users
    see "AI temporarily unavailable". Never returns the key or any amounts."""
    import llm
    with _ai_health["lock"]:
        if _ai_health["out"] is None or time.time() - _ai_health["t"] > AI_HEALTH_TTL:
            _ai_health.update(t=time.time(), out=llm.credit_status())
        out = dict(_ai_health["out"])
    if out["status"] in ("no_key", "invalid_key", "low_credits"):
        response.status_code = 503
    # "check" says WHICH limit is low (key_limit / account_balance) — never the amounts
    return {"ai": out["status"], **({"check": out["check"]} if out.get("check") else {})}


_eval_cache = {}


@router.get("/eval", tags=["meta"], summary="Run the retrieval evaluation on this server")
def run_eval(request: Request, modes: str = Query("bm25,dense,hybrid"),
             verbose: bool = Query(False, description="include per-query rows")):
    svc = get_service()
    wanted = tuple(m for m in modes.split(",") if m in ("bm25", "dense", "hybrid")) or ("bm25",)
    key = (svc.kb_version, svc.dense.info()["count"], svc.dense.model, wanted)
    cached = _eval_cache.get(key)
    if not cached or time.time() - cached[0] > 3600:
        if any(m != "bm25" for m in wanted):
            llm_limiter.check(client_id(request))     # dense modes embed ~50 queries
        _eval_cache[key] = (time.time(), svc.evaluate(modes=wanted))
    report = _eval_cache[key][1]
    if verbose:
        return report
    slim = {k: v for k, v in report.items() if k != "modes"}
    slim["modes"] = {m: {k: v for k, v in r.items() if k != "per_query"}
                     for m, r in report["modes"].items()}
    return slim


@router.post("/index/rebuild", tags=["meta"], summary="(admin) rebuild the dense index")
def rebuild_index(x_admin_token: Optional[str] = Header(None)):
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected or x_admin_token != expected:
        raise HTTPException(403, "Admin token required.")
    started = get_service().start_build()
    return {"started": started, "state": get_service().build_state}


# =============================================================== catalogue
@router.get("/branches", tags=["catalogue"], summary="All branches/streams and their roles")
def list_branches():
    return [{"branch": b, "roles": list(rs)} for b, rs in BRANCHES.items()]


@router.get("/roles", tags=["catalogue"], summary="Roles with core/bonus skills and salary")
def list_roles(branch: Optional[str] = Query(None, examples=["Civil"])):
    if branch and branch not in BRANCHES:
        raise HTTPException(404, f"Unknown branch. Valid: {', '.join(BRANCHES)}")
    names = BRANCHES[branch] if branch else list(ROLE_REQUIREMENTS)
    return [{"role": r, "core": ROLE_REQUIREMENTS[r]["core"],
             "bonus": ROLE_REQUIREMENTS[r]["bonus"], "salary": ROLE_SALARY_IN.get(r)}
            for r in names]


@router.get("/roles/detail", tags=["catalogue"], summary="One role (use ?name=, names can contain '/')")
def role_detail(name: str = Query(..., examples=["Cloud / DevOps Engineer"])):
    doc = get_service().by_id.get(f"role:{name}")
    if not doc:
        raise HTTPException(404, "Unknown role — see GET /v1/roles.")
    return {"role": name, "text": doc["text"], **doc["meta"]}


# =============================================================== analysis
@router.post("/skills/extract", tags=["analysis"], summary="Keyword + semantic skill extraction")
def extract_skills(body: ExtractIn, request: Request):
    search_limiter.check(client_id(request))
    return get_service().extract_skills(body.text, body.semantic)


@router.post("/analyze", tags=["analysis"], summary="Skill-gap analysis for a target role")
def analyze(body: AnalyzeIn):
    return _raise_for(get_service().analyze(body.skills, body.role, body.hours_per_week))


# =============================================================== RAG
@router.post("/search", tags=["rag"], summary="Retrieve knowledge-base documents (hybrid/bm25/dense)")
def search(body: SearchIn, request: Request):
    search_limiter.check(client_id(request))
    return get_service().search(body.query, body.k, body.mode, body.kinds)


@router.post("/ask", tags=["rag"], summary="Grounded career Q&A with citations")
def ask(body: AskIn, request: Request):
    llm_limiter.check(client_id(request))
    return _raise_for(get_service().ask(body.question, body.role, body.skills, body.k, body.mode))


@router.post("/roadmap", tags=["rag"], summary="Grounded learning roadmap with real course links")
def roadmap(body: RoadmapIn, request: Request):
    if body.generate:
        llm_limiter.check(client_id(request))
    out = get_service().roadmap(body.role, body.skills, body.hours_per_week, body.language,
                                generate=body.generate)
    if out.get("error") == "unknown_role":
        _raise_for(out)
    if out.get("roadmap_error"):
        out["message"] = ("AI roadmap unavailable right now; the deterministic weekly plan and "
                          "verified resources are still included.")
    return out


@router.post("/roles/recommend", tags=["rag"], summary="Best-fit roles from a résumé or skill list")
def recommend_roles(body: RecommendIn, request: Request):
    search_limiter.check(client_id(request))
    if body.branch and body.branch not in BRANCHES:
        raise HTTPException(404, f"Unknown branch. Valid: {', '.join(BRANCHES)}")
    return _raise_for(get_service().recommend_roles(body.text, body.skills, body.k,
                                                    body.mode, body.branch))
