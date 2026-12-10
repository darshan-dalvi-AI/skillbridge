"""
generate.py — grounded generation with citations and a link guard
==================================================================
The LLM only sees numbered context sources retrieved from the knowledge base and
must cite them like [2]. Two guardrails run on every answer:

  * link guard   — any URL in the answer that is NOT in the retrieved sources is
                   removed (stops the classic "hallucinated course link").
  * citation check — [n] markers are validated against the sources actually given;
                   an answer with no valid citation is flagged grounded=False.
"""

import re

import llm

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
CITE_RE = re.compile(r"\[(\d{1,2})\]")
REMOVED = "[link removed — not in the SkillBridge knowledge base]"

ANSWER_SYSTEM = (
    "You are SkillBridge's AI career mentor for engineering and commerce students in India. "
    "Answer ONLY from the numbered context sources. Cite every factual claim with its source "
    "number in square brackets, e.g. [2]. If the sources don't contain the answer, say that the "
    "SkillBridge knowledge base doesn't cover it. Never invent URLs — only use links that appear "
    "in the sources. Be concise: short paragraphs or bullet points."
)

# Softer variant for the in-app chat mentor: facts about roles / skills / hours /
# links must come from the sources (cited), but general career advice (interviews,
# motivation, study habits) may come from general knowledge. The link guard still
# strips any URL that isn't in the sources.
MENTOR_SYSTEM = (
    "You are SkillBridge's friendly AI career mentor for engineering and commerce students in "
    "India. Numbered context sources from the SkillBridge knowledge base are provided. For "
    "anything about roles, required skills, salaries, study hours or learning resources, use the "
    "sources and put the source number in square brackets right after each such fact, e.g. "
    "'SQL takes about 40 hours [3]'. For general career advice the sources don't cover "
    "(interview tips, motivation, study habits) you may answer from general knowledge without a "
    "citation. Only use links that appear in the sources — never invent URLs. Be concise and "
    "encouraging: short paragraphs or bullet points."
)

ROADMAP_SYSTEM = (
    "You are SkillBridge's learning-path planner. Build the roadmap ONLY from the numbered skill "
    "sources: use their hour estimates and ONLY the links listed in them. Cite sources like [3]. "
    "Never invent courses, resources or URLs."
)


def source_links(doc):
    return list(doc.get("meta", {}).get("courses") or [])


def format_context(hits):
    """Render hits as numbered sources. Returns (context_text, sources)."""
    blocks, sources = [], []
    for n, h in enumerate(hits, start=1):
        doc = h["doc"]
        links = source_links(doc)
        block = f"[{n}] {doc['title']} ({doc['kind']})\n{doc['text']}"
        if links:
            block += "\nLinks: " + "; ".join(f"{c['title']} <{c['url']}>" for c in links)
        blocks.append(block)
        sources.append({"n": n, "id": doc["id"], "title": doc["title"], "kind": doc["kind"],
                        "links": links, "score": h.get("score")})
    return "\n\n".join(blocks), sources


def guard_links(text: str, allowed_urls):
    """Remove URLs that are not among the retrieved sources. Returns (text, removed)."""
    allowed = {u.rstrip("/.,;:") for u in allowed_urls}
    removed = []

    def _swap(m):
        url = m.group(0).rstrip(".,;:")
        if url.rstrip("/") in allowed or url in allowed:
            return m.group(0)
        removed.append(url)
        return REMOVED

    return URL_RE.sub(_swap, text or ""), removed


def check_citations(text: str, n_sources: int):
    nums = {int(x) for x in CITE_RE.findall(text or "")}
    valid = sorted(n for n in nums if 1 <= n <= n_sources)
    invalid = sorted(n for n in nums if not 1 <= n <= n_sources)
    return valid, invalid


def referenced_sources(text, sources, cited_ns=()):
    """Sources the answer actually used: cited by [n], or whose link URL / title appears in
    the text. Models sometimes drop the [n] markers but still quote a source's real link
    or name it — this keeps those answers' provenance visible to the user."""
    low = (text or "").lower()
    out = []
    for s in sources:
        hit = s["n"] in cited_ns or any(c["url"].rstrip("/").lower() in low for c in s["links"])
        title = (s.get("title") or "").lower()
        if not hit and len(title) >= 3:
            hit = re.search(r"(?<![a-z0-9])" + re.escape(title) + r"(?![a-z0-9])", low) is not None
        if hit:
            out.append(s)
    return out


def _finish(text, sources):
    allowed = [c["url"] for s in sources for c in s["links"]]
    text, removed = guard_links(text, allowed)
    valid, invalid = check_citations(text, len(sources))
    return {
        "answer": text,
        "citations": [s for s in sources if s["n"] in valid],
        "referenced": referenced_sources(text, sources, set(valid)),
        "sources": sources,
        "grounded": bool(valid),
        "invalid_citations": invalid,
        "removed_links": removed,
    }


def format_history(history, max_turns=6, max_chars=400):
    """Recent chat turns as plain text, so follow-up questions keep their context."""
    lines = []
    for m in list(history or [])[-max_turns:]:
        content = " ".join(str(m.get("content") or "").split())
        if content:
            lines.append(f"{m.get('role', 'user')}: {content[:max_chars]}")
    return "\n".join(lines)


def grounded_answer(question, hits, profile_note="", chat_fn=None, temperature=0.3,
                    history=None, system=None):
    """Answer a question from retrieved hits. Returns a dict, or {'error': ...}.

    `system` defaults to the strict ANSWER_SYSTEM (API); the app passes MENTOR_SYSTEM.
    `history` is the recent conversation ([{role, content}, ...]) for follow-ups."""
    if not hits:
        return {"answer": "I couldn't find anything relevant in the SkillBridge knowledge base "
                          "for that question.", "citations": [], "sources": [],
                "grounded": False, "invalid_citations": [], "removed_links": []}
    context, sources = format_context(hits)
    system = system or ANSWER_SYSTEM
    convo = format_history(history)
    tail = ("Answer using only the sources, with [n] citations." if system == ANSWER_SYSTEM
            else "Answer the question, citing the sources you use like [n].")
    prompt = (f"{profile_note}\n\nContext sources:\n{context}\n\n"
              + (f"Earlier conversation:\n{convo}\n\n" if convo else "")
              + f"Question: {question}\n\n{tail}")
    text, err = (chat_fn or llm.chat)(prompt, system=system, temperature=temperature)
    if err:
        return {"error": err}
    return _finish(text, sources)


def grounded_roadmap(role, hits, weekly_plan_md, hours_per_week=10, language="English",
                     chat_fn=None, temperature=0.4):
    """Phase-by-phase roadmap built only from the missing-skill sources (real links only)."""
    context, sources = format_context(hits)
    prompt = (
        f"Target role: {role}. The student studies about {hours_per_week} hours per week.\n"
        f"Skills still to learn are the sources below.\n\nSources:\n{context}\n\n"
        f"A deterministic week-by-week schedule has already been computed — keep your phases "
        f"consistent with it:\n{weekly_plan_md}\n\n"
        "Write a motivating, step-by-step learning roadmap:\n"
        "- group the skills into 3–4 phases in a sensible learning order (foundations first)\n"
        "- for each skill: what to focus on, the hour estimate, and ONE link taken from its source\n"
        "- finish with 2 portfolio project ideas that combine several of these skills\n"
        "Use headings and short bullets, cite sources like [n], and never invent links.\n"
        f"Write the entire response in {language}."
    )
    text, err = (chat_fn or llm.chat)(prompt, system=ROADMAP_SYSTEM, temperature=temperature)
    if err:
        return {"error": err}
    return _finish(text, sources)
