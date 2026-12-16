"""
service.py — the RAG service the FastAPI routes call
====================================================
One process-wide RAGService holds the knowledge base, the BM25 index and the dense
index. If no dense index is on disk (or it was built from an older KB) and an
OpenRouter key is configured, it is built in a background thread at startup, so
the API serves BM25 immediately and upgrades itself to hybrid search a few
seconds later. Set RAG_AUTOBUILD=0 to disable that.
"""

import os
import threading
import time
from collections import Counter

import analyzer
import llm
import planner
from roles_data import BRANCHES, ROLE_REQUIREMENTS, ROLE_SALARY_IN

from . import kb
from .generate import MENTOR_SYSTEM, grounded_answer, grounded_roadmap
from .retrieval import BM25, DEFAULT_MODE, DenseIndex, Retriever

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INDEX_PATH = os.path.join(_HERE, "index", "kb_embeddings.json")


def _autobuild_default() -> bool:
    return os.environ.get("RAG_AUTOBUILD", "1").lower() not in ("0", "false", "no")


def _hit_out(hit):
    d = hit["doc"]
    return {"id": d["id"], "kind": d["kind"], "title": d["title"], "score": hit["score"],
            "text": d["text"], "meta": d["meta"]}


class RAGService:
    def __init__(self, index_path: str = None, autobuild: bool = None):
        self.docs = list(kb.get_documents())
        self.by_id = {d["id"]: d for d in self.docs}
        self.kb_version = kb.kb_version(self.docs)
        self.bm25 = BM25(self.docs)
        self.dense = DenseIndex(index_path or os.environ.get("RAG_INDEX_PATH") or DEFAULT_INDEX_PATH,
                                expected_kb_version=self.kb_version)
        self.retriever = Retriever(self.docs, self.bm25, self.dense)
        self.build_state = {"status": "idle", "detail": None, "started": None, "finished": None}
        self._build_lock = threading.Lock()
        if _autobuild_default() if autobuild is None else autobuild:
            if (not self.dense.available or self.dense.stale) and llm.get_key():
                self.start_build()

    # ------------------------------------------------------------ index build
    def start_build(self) -> bool:
        """Embed the KB in a background thread. Returns False if a build is running."""
        if not self._build_lock.acquire(blocking=False):
            return False

        def _run():
            self.build_state.update(status="building", detail="starting",
                                    started=time.time(), finished=None)
            try:
                info = self.dense.build(self.docs, self.kb_version,
                                        log=lambda m: self.build_state.update(detail=m))
                self.build_state.update(status="ready",
                                        detail=f"{info['count']} docs, dim {info['dim']}")
            except Exception as e:                       # keep serving BM25 regardless
                self.build_state.update(status="failed", detail=str(e)[:300])
            finally:
                self.build_state["finished"] = time.time()
                self._build_lock.release()

        threading.Thread(target=_run, name="rag-index-build", daemon=True).start()
        return True

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        dense = self.dense.info()
        return {
            "kb": {"documents": len(self.docs),
                   "by_kind": dict(Counter(d["kind"] for d in self.docs)),
                   "kb_version": self.kb_version},
            "sparse": {"engine": "bm25", "ready": True, "vocabulary": len(self.bm25.idf)},
            "dense": dense,
            "index_build": dict(self.build_state),
            "llm": {"configured": bool(llm.get_key()),
                    # format check only — the key itself is never returned
                    "key_looks_valid": llm.get_key().startswith("sk-or-"),
                    "chat_models": llm.chat_models(),          # tried in this order
                    "chat_model": llm.chat_models()[0],
                    "embed_model": llm._cfg("OPENROUTER_EMBED_MODEL") or llm.EMBED_MODELS[0]},
            "modes_available": ["bm25"] + (["dense", "hybrid"] if dense["available"] else []),
        }

    # ------------------------------------------------------------ retrieval
    def search(self, query: str, k: int = 5, mode: str = DEFAULT_MODE, kinds=None) -> dict:
        hits, used, note = self.retriever.search(query, k, mode, kinds)
        return {"query": query, "mode_requested": mode, "mode_used": used, "note": note,
                "results": [_hit_out(h) for h in hits]}

    # ------------------------------------------------------------ grounded Q&A
    PIN_CORE = 4    # how many of the role's still-missing core skills are always in context

    def pinned_ids(self, role: str = None, skills=None) -> list:
        """Docs always given to the LLM for a student's target role: the role itself plus
        the first few core skills they still miss (role order). Retrieval alone can miss
        them — e.g. "what should a data engineer learn?" retrieved Big Data but not SQL, so
        the answer had no SQL course links. Pinning guarantees real links for the gaps."""
        if not role or role not in ROLE_REQUIREMENTS:
            return []
        have = set(skills or [])
        missing_core = [s for s in ROLE_REQUIREMENTS[role]["core"] if s not in have]
        ids = [f"role:{role}"] + [f"skill:{s}" for s in missing_core[:self.PIN_CORE]]
        return [i for i in ids if i in self.by_id]

    def ask(self, question: str, role: str = None, skills=None, k: int = 6,
            mode: str = DEFAULT_MODE, chat_fn=None, history=None,
            style: str = "strict") -> dict:
        """Grounded answer. style="strict" (API default) answers only from the sources;
        style="mentor" (the app's chat) may add general career advice, uncited.
        `history` = recent chat turns [{role, content}] so follow-ups keep context."""
        query = question
        prev = [m.get("content", "") for m in (history or []) if m.get("role") == "user"]
        if prev and len(question.split()) < 6:          # short follow-up: "and after that?"
            query = f"{question} {prev[-1][:200]}"
        if role:
            query = f"{query} {role}"
        hits, used, note = self.retriever.search(query, k, mode)
        seen = {h["id"] for h in hits}
        pins = [{"id": i, "score": None, "doc": self.by_id[i]}
                for i in self.pinned_ids(role, skills) if i not in seen]
        hits = ([p for p in pins if p["id"].startswith("role:")] + hits
                + [p for p in pins if not p["id"].startswith("role:")])
        bits = []
        if role:
            bits.append(f"Target role: {role}.")
        if skills:
            bits.append(f"Skills the student already has: {', '.join(list(skills)[:40])}.")
        profile = ("Student profile — " + " ".join(bits)) if bits else ""
        out = grounded_answer(question, hits, profile, chat_fn=chat_fn, history=history,
                              system=MENTOR_SYSTEM if style == "mentor" else None)
        if "error" in out:
            return out
        out["retrieval"] = {"mode_used": used, "note": note,
                            "pinned": [p["id"] for p in pins],
                            "hits": [{"id": h["id"], "title": h["doc"]["title"],
                                      "score": h["score"]} for h in hits]}
        return out

    # ------------------------------------------------------------ roadmap
    def roadmap(self, role: str, skills=None, hours_per_week: int = 10,
                language: str = "English", chat_fn=None, generate: bool = True) -> dict:
        if role not in ROLE_REQUIREMENTS:
            return {"error": "unknown_role"}
        gap = analyzer.analyze_gap(list(skills or []), role)
        missing = gap["all_missing"]
        tl = analyzer.estimate_timeline(missing, hours_per_week)
        # learn in priority order — core skills first (role order), then bonus — not
        # biggest-first (estimate_timeline sorts by hours, which put bonus ML before SQL)
        hours = dict(tl["per_skill"])
        ordered = [(s, hours[s]) for s in missing if s in hours]
        weeks = planner.build_weekly_plan(ordered, hours_per_week=hours_per_week)
        result = {
            "role": role,
            "gap": {k: gap[k] for k in ("match_percent", "readiness", "matched_core",
                                        "matched_bonus", "missing_core", "missing_bonus")},
            "timeline": {"total_hours": tl["total_hours"], "hours_per_week": hours_per_week,
                         "weeks": len(weeks), "months": tl["months"]},
            "weekly_plan": [{"week": w["week"], "start": w["start"].isoformat(),
                             "end": w["end"].isoformat(), "hours": w["hours"],
                             "items": [{"skill": s, "hours": h} for s, h in w["items"]]}
                            for w in weeks],
            "resources": {s: self.by_id[f"skill:{s}"]["meta"]["courses"]
                          for s in missing if f"skill:{s}" in self.by_id},
        }
        if not missing:
            result["roadmap"] = ("You already cover every skill for this role — focus on "
                                 "portfolio projects and start applying.")
            return result
        if not generate:
            return result
        hits = [{"id": f"skill:{s}", "score": None, "doc": self.by_id[f"skill:{s}"]}
                for s in missing if f"skill:{s}" in self.by_id]
        gen = grounded_roadmap(role, hits, planner.plan_to_markdown(weeks), hours_per_week,
                               language, chat_fn=chat_fn)
        if "error" in gen:                   # the deterministic plan is still useful
            result["roadmap_error"] = gen["error"]
            return result
        result.update(roadmap=gen["answer"], citations=gen["citations"],
                      referenced=gen["referenced"],
                      grounded=gen["grounded"], removed_links=gen["removed_links"])
        return result

    # ------------------------------------------------------------ role recommendation
    def recommend_roles(self, text: str = "", skills=None, k: int = 5,
                        mode: str = DEFAULT_MODE, branch: str = None) -> dict:
        have = set(skills or []) | set(analyzer.extract_skills(text or ""))
        if not have and not (text or "").strip():
            return {"error": "empty_input"}
        query = (text or "").strip()[:4000] or ", ".join(sorted(have))
        hits, used, note = self.retriever.search(query, 40, mode, kinds={"role"})
        sem_rank = {h["id"][len("role:"):]: i for i, h in enumerate(hits)}
        candidates = [r for r in ROLE_REQUIREMENTS if not branch or r in BRANCHES.get(branch, [])]
        rows = []
        for role in candidates:
            g = analyzer.analyze_gap(sorted(have), role)
            r = sem_rank.get(role)
            semantic = 1.0 / (1 + r) if r is not None else 0.0
            fit = 0.75 * g["match_percent"] / 100 + 0.25 * semantic
            rows.append({"role": role, "fit_score": round(fit * 100, 1),
                         "match_percent": g["match_percent"], "readiness": g["readiness"],
                         "matched": g["matched_core"] + g["matched_bonus"],
                         "top_missing": g["all_missing"][:6],
                         "branches": self.by_id[f"role:{role}"]["meta"]["branches"],
                         "salary": ROLE_SALARY_IN.get(role),
                         "semantic_rank": (r + 1) if r is not None else None})
        rows.sort(key=lambda x: (-x["fit_score"], -x["match_percent"]))
        return {"skills_detected": sorted(have), "mode_used": used, "note": note,
                "recommendations": rows[:k]}

    # ------------------------------------------------------------ skills + analysis
    def extract_skills(self, text: str, semantic: bool = True) -> dict:
        kw = analyzer.extract_skills(text)
        out = {"keyword": kw, "semantic": [], "semantic_status": "disabled"}
        if semantic:
            try:
                import semantic as sem
                added, meta = sem.infer_skills(text, kw)
                out.update(semantic=added, semantic_status=meta.get("source"),
                           semantic_error=meta.get("error"),
                           semantic_scores=meta.get("scores") or {},
                           semantic_strong=[s for s in added if (meta.get("scores") or {})
                                            .get(s, 0) >= sem.STRONG_THRESHOLD])
            except Exception as e:
                out.update(semantic_status="error", semantic_error=str(e)[:200])
        # only high-confidence inferences join "skills"; the rest stay in "semantic" as
        # suggestions (embedding scores alone are not a reliable yes/no — see semantic.py)
        out["skills"] = sorted(set(kw) | set(out.get("semantic_strong") or []))
        return out

    def analyze(self, skills, role: str, hours_per_week: int = 10) -> dict:
        if role not in ROLE_REQUIREMENTS:
            return {"error": "unknown_role"}
        skills = list(skills or [])
        gap = analyzer.analyze_gap(skills, role)
        tl = analyzer.estimate_timeline(gap["all_missing"], hours_per_week)
        return {
            "role": role, **gap,
            "timeline": {"total_hours": tl["total_hours"], "hours_per_week": hours_per_week,
                         "weeks": tl["weeks"], "months": tl["months"]},
            "missing_by_demand": [{"skill": s, "demand": d, "high_demand": hot}
                                  for s, d, hot in analyzer.rank_in_demand(gap["all_missing"])],
            "categories": [{"category": c, "have_percent": p, "total": t}
                           for c, p, t in analyzer.skill_categories(role, skills)],
            "salary": ROLE_SALARY_IN.get(role),
        }

    # ------------------------------------------------------------ evaluation
    def evaluate(self, modes=("bm25", "dense", "hybrid"), ks=(1, 3, 5, 10)) -> dict:
        from .eval.run_eval import evaluate, load_queries
        return evaluate(self, load_queries(), modes=modes, ks=ks)


_service = None
_service_lock = threading.Lock()


def get_service() -> RAGService:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = RAGService()
    return _service


def reset_service():
    """For tests: drop the singleton so the next get_service() rebuilds it."""
    global _service
    _service = None
