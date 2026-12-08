"""
kb.py — the SkillBridge knowledge base
======================================
Turns the curated career data (roles_data.py + courses_data.py) into retrievable
documents. Nothing is hand-copied: the KB is rebuilt from the source data, so
adding a role or skill automatically updates retrieval.

Document = {"id", "kind", "title", "text", "meta"}
    kind "role"   -> one per role   (121)  core/bonus skills, branches, salary
    kind "skill"  -> one per skill  (455)  category, hours, demand, roles, courses
    kind "branch" -> one per branch (9)    the career paths for that stream
"""

import hashlib
from collections import defaultdict
from functools import lru_cache

from roles_data import (
    ROLE_REQUIREMENTS, BRANCHES, ROLE_SALARY_IN, SKILL_ALIASES, MASTER_SKILLS,
    SKILL_HOURS, DEFAULT_SKILL_HOURS, SKILL_DEMAND, DEFAULT_SKILL_DEMAND,
    SKILL_CATEGORY, DEFAULT_CATEGORY,
)
from courses_data import COURSES, get_courses


def _role_branches():
    out = defaultdict(list)
    for branch, roles in BRANCHES.items():
        for r in roles:
            if branch not in out[r]:
                out[r].append(branch)
    return out


def _aliases():
    out = defaultdict(list)
    for alias, canonical in SKILL_ALIASES.items():
        if alias.lower() != canonical.lower() and alias not in out[canonical]:
            out[canonical].append(alias)
    return out


def _salary_text(sal):
    if not sal:
        return ""
    med = f", median ₹{sal['median']} LPA" if sal.get("median") is not None else ""
    return f" Typical fresher salary in India: ₹{sal['low']}–{sal['high']} LPA{med}."


def build_documents():
    """Build every KB document from the live career data."""
    docs = []
    branches_of = _role_branches()
    aliases_of = _aliases()

    skill_roles = defaultdict(lambda: {"core": [], "bonus": []})
    for role, req in ROLE_REQUIREMENTS.items():
        for s in req.get("core", []):
            skill_roles[s]["core"].append(role)
        for s in req.get("bonus", []):
            skill_roles[s]["bonus"].append(role)

    # ---- roles
    for role, req in ROLE_REQUIREMENTS.items():
        core, bonus = list(req.get("core", [])), list(req.get("bonus", []))
        branches = branches_of.get(role) or ["General"]
        sal = ROLE_SALARY_IN.get(role)
        text = (f"{role} is a career role for {', '.join(branches)} students. "
                f"Core skills required: {', '.join(core)}. "
                f"Good-to-have (bonus) skills: {', '.join(bonus) or 'none listed'}."
                f"{_salary_text(sal)}")
        docs.append({"id": f"role:{role}", "kind": "role", "title": role, "text": text,
                     "meta": {"branches": branches, "core": core, "bonus": bonus,
                              "salary": sal}})

    # ---- skills
    for skill in sorted(set(MASTER_SKILLS)):
        cat = SKILL_CATEGORY.get(skill, DEFAULT_CATEGORY)
        hours = SKILL_HOURS.get(skill, DEFAULT_SKILL_HOURS)
        demand = SKILL_DEMAND.get(skill, DEFAULT_SKILL_DEMAND)
        core_roles, bonus_roles = skill_roles[skill]["core"], skill_roles[skill]["bonus"]
        curated = COURSES.get(skill, [])
        aliases = aliases_of.get(skill, [])
        parts = [f"{skill} is a {cat} skill."]
        if aliases:
            parts.append(f"Also known as: {', '.join(aliases[:8])}.")
        if core_roles:
            parts.append(f"Core skill for: {', '.join(core_roles[:15])}.")
        if bonus_roles:
            parts.append(f"Also useful for: {', '.join(bonus_roles[:10])}.")
        parts.append(f"Takes about {hours} hours to learn; employer demand score {demand}/100.")
        if curated:
            parts.append("Free learning resources: " + "; ".join(c["title"] for c in curated) + ".")
        docs.append({"id": f"skill:{skill}", "kind": "skill", "title": skill,
                     "text": " ".join(parts),
                     "meta": {"category": cat, "hours": hours, "demand": demand,
                              "aliases": aliases, "core_roles": core_roles,
                              "bonus_roles": bonus_roles, "courses": get_courses(skill),
                              "curated_courses": bool(curated)}})

    # ---- branches
    for branch, roles in BRANCHES.items():
        docs.append({"id": f"branch:{branch}", "kind": "branch", "title": branch,
                     "text": (f"Career paths for {branch} students and graduates: "
                              f"{', '.join(roles)}."),
                     "meta": {"roles": list(roles)}})
    return docs


@lru_cache(maxsize=1)
def get_documents():
    return tuple(build_documents())


@lru_cache(maxsize=1)
def doc_index():
    return {d["id"]: d for d in get_documents()}


def kb_version(docs=None) -> str:
    """Content hash of the KB — a dense index built from an older KB is detected as stale."""
    h = hashlib.sha256()
    for d in (docs or get_documents()):
        h.update(d["id"].encode("utf-8"))
        h.update(d["text"].encode("utf-8"))
    return h.hexdigest()[:16]


def embed_text_of(doc) -> str:
    """The exact text a document is embedded with (title + body)."""
    return f"{doc['title']}. {doc['text']}"
