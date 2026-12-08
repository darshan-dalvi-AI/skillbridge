"""
text.py — tokenisation for the sparse (BM25) retriever
======================================================
Domain-aware: keeps technical tokens intact ("c++", "c#", "node.js", "ci/cd",
"p&id") while also emitting their parts, drops common English stop-words and
applies a tiny, predictable stemmer (plural 's', 'ies', 'ing').
"""

import re

_TOKEN = re.compile(r"[a-z0-9]+(?:[.&/+#][a-z0-9+#]*)*")
_SPLIT = re.compile(r"[.&/]")
_KEEP_SHORT = {"c", "r"}          # real skill names that are a single letter

STOPWORDS = frozenset("""
a an and are as at be been being but by can could do does doing for from had has
have how i if in into is it its me my of on or our should so than that the their
them then there these they this to too us was we were what when where which who
why will with would you your about after also any each get got just like more most
much need needs needed want wants some such very via want become becoming
""".split())


def _stem(tok: str) -> str:
    if len(tok) <= 4 or not tok.isalpha():
        return tok
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-3] + "y"
    if tok.endswith("ing") and len(tok) > 6:
        return tok[:-3]
    if tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def tokenize(text: str):
    """Lower-case, split into technical-aware tokens, drop stop-words, stem."""
    out = []
    for raw in _TOKEN.findall((text or "").lower()):
        tok = raw.rstrip(".&/")
        if not tok:
            continue
        parts = [tok]
        if _SPLIT.search(tok):                    # also index the pieces of node.js / ci/cd
            parts += [p for p in _SPLIT.split(tok) if p]
        for p in parts:
            if p in STOPWORDS:
                continue
            if len(p) < 2 and p not in _KEEP_SHORT:
                continue
            out.append(_stem(p))
    return out
