"""
retrieval.py — sparse, dense and hybrid retrieval over the knowledge base
=========================================================================
BM25          pure-Python Okapi BM25 with an inverted index (no dependencies).
DenseIndex    OpenRouter embeddings (llm.embed), unit-normalised, cosine search.
              Stored compactly as base64 float16 (~2.4 MB for 585 x 1536).
              Uses numpy when available, pure Python otherwise.
rrf()         Reciprocal Rank Fusion of several rankings (hybrid search).
Retriever     one facade: search(query, k, mode in {bm25, dense, hybrid}, kinds)
              Dense/hybrid degrade to BM25 automatically if no index / no key.
"""

import base64
import json
import math
import os
import struct
import threading
from collections import Counter, OrderedDict, defaultdict

import llm
from .kb import embed_text_of
from .text import tokenize

try:                                   # optional acceleration
    import numpy as _np
except Exception:                      # pragma: no cover - numpy is optional
    _np = None


def _kind(doc_id: str) -> str:
    return doc_id.split(":", 1)[0]


# ============================================================== BM25
def _phrase(text: str) -> str:
    """Normalise for exact-phrase matching: lower-case, non-alphanumerics -> single spaces."""
    return " ".join("".join(ch if ch.isalnum() or ch in "+#" else " " for ch in text.lower()).split())


class BM25:
    """Okapi BM25 + an exact-title boost (field boosting): if a document's full title
    appears as a phrase in the query ("data engineer"), that document gets a bonus."""

    def __init__(self, docs, k1: float = 1.2, b: float = 0.75, title_weight: int = 2,
                 title_bonus: float = 4.0):
        self.k1, self.b, self.title_bonus = k1, b, title_bonus
        self.titles = [_phrase(d["title"]) for d in docs]
        self.ids, self.lens = [], []
        self.postings = defaultdict(list)
        df = Counter()
        for i, d in enumerate(docs):
            toks = tokenize(d["title"]) * title_weight + tokenize(d["text"])
            tf = Counter(toks)
            self.ids.append(d["id"])
            self.lens.append(len(toks))
            df.update(tf.keys())
            for t, c in tf.items():
                self.postings[t].append((i, c))
        self.n = len(self.ids)
        self.avgdl = (sum(self.lens) / self.n) if self.n else 1.0
        self.idf = {t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, query: str, k: int = 10, kinds=None):
        scores = defaultdict(float)
        for t in set(tokenize(query)):
            idf = self.idf.get(t)
            if not idf:
                continue
            for i, c in self.postings[t]:
                norm = c + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avgdl)
                scores[i] += idf * c * (self.k1 + 1) / norm
        if self.title_bonus:
            q = f" {_phrase(query)} "
            for i, t in enumerate(self.titles):
                if len(t) >= 3 and f" {t} " in q:
                    scores[i] += self.title_bonus
        ranked = [(self.ids[i], s) for i, s in scores.items()
                  if not kinds or _kind(self.ids[i]) in kinds]
        ranked.sort(key=lambda x: -x[1])
        return ranked[:k]


# ============================================================== dense
class DenseUnavailable(RuntimeError):
    """Raised when dense search can't run (no index, no key, or provider error)."""


def _normalize(vec):
    n = math.sqrt(sum(x * x for x in vec))
    return [x / n for x in vec] if n else list(vec)


def _pack(vec) -> str:
    return base64.b64encode(struct.pack(f"<{len(vec)}e", *vec)).decode("ascii")


def _unpack(blob: str, dim: int):
    return list(struct.unpack(f"<{dim}e", base64.b64decode(blob)))


class DenseIndex:
    def __init__(self, path: str, expected_kb_version: str = None):
        self.path = path
        self.expected_kb_version = expected_kb_version
        self.ids, self.model, self.dim, self.kb_version = [], None, 0, None
        self._vecs, self._mat = [], None
        self._lock = threading.Lock()
        self._qcache = OrderedDict()
        self.load()

    # ---- state
    @property
    def available(self) -> bool:
        return bool(self.ids)

    @property
    def stale(self) -> bool:
        return bool(self.available and self.expected_kb_version
                    and self.kb_version != self.expected_kb_version)

    def info(self) -> dict:
        return {"available": self.available, "model": self.model, "dim": self.dim,
                "count": len(self.ids), "kb_version": self.kb_version, "stale": self.stale}

    # ---- persistence
    def load(self) -> bool:
        if not os.path.exists(self.path):
            return False
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            dim = int(data["dim"])
            vecs = [_unpack(b, dim) for b in data["vectors"]]
            self._set(data["ids"], vecs, data.get("model"), dim, data.get("kb_version"))
            return True
        except Exception:
            return False

    def _set(self, ids, vecs, model, dim, kb_version):
        mat = None
        if _np is not None and vecs:
            mat = _np.asarray(vecs, dtype=_np.float32)
        with self._lock:
            self.ids, self._vecs, self._mat = list(ids), vecs, mat
            self.model, self.dim, self.kb_version = model, dim, kb_version
            self._qcache.clear()

    def save(self):
        payload = {"model": self.model, "dim": self.dim, "kb_version": self.kb_version,
                   "encoding": "f16-b64", "count": len(self.ids), "ids": self.ids,
                   "vectors": [_pack(v) for v in self._vecs]}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, self.path)

    def build(self, docs, kb_version: str, batch: int = 96, model: str = None, log=None):
        """Embed every document via OpenRouter, then swap the new index in atomically."""
        ids, vecs, used = [], [], model
        for i in range(0, len(docs), batch):
            chunk = docs[i:i + batch]
            raw, used, err = llm.embed([embed_text_of(d) for d in chunk], model=used)
            if not raw or len(raw) != len(chunk):
                raise DenseUnavailable(f"embedding failed at doc {i}: {err}")
            ids += [d["id"] for d in chunk]
            vecs += [_normalize(v) for v in raw]
            if log:
                log(f"embedded {len(ids)}/{len(docs)}")
        self._set(ids, vecs, used, len(vecs[0]), kb_version)
        self.save()
        return self.info()

    # ---- search
    def embed_query(self, text: str):
        key = text.strip().lower()
        if key in self._qcache:
            self._qcache.move_to_end(key)
            return self._qcache[key]
        raw, _, err = llm.embed([text], model=self.model)
        if not raw:
            raise DenseUnavailable(f"query embedding failed: {err}")
        vec = _normalize(raw[0])
        if len(vec) != self.dim:
            raise DenseUnavailable("query/index dimension mismatch — rebuild the index")
        self._qcache[key] = vec
        if len(self._qcache) > 512:
            self._qcache.popitem(last=False)
        return vec

    def search(self, query: str, k: int = 10, kinds=None):
        if not self.available:
            raise DenseUnavailable("no dense index loaded")
        q = self.embed_query(query)
        with self._lock:
            ids, vecs, mat = self.ids, self._vecs, self._mat
        if mat is not None:
            sims = (mat @ _np.asarray(q, dtype=_np.float32)).tolist()
        else:
            sims = [sum(a * b for a, b in zip(q, v)) for v in vecs]
        ranked = [(ids[i], float(s)) for i, s in enumerate(sims)
                  if not kinds or _kind(ids[i]) in kinds]
        ranked.sort(key=lambda x: -x[1])
        return ranked[:k]


# ============================================================== fusion
def rrf(*rankings, k: int = 60):
    """Reciprocal Rank Fusion: score(d) = sum over rankings of 1 / (k + rank)."""
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, (doc_id, _) in enumerate(ranking, start=1):
            scores[doc_id] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: -x[1])


# ============================================================== facade
# Default = dense. On the 53-query eval it beat equal-weight RRF fusion on every
# aggregate metric (Recall@5 0.909 vs 0.767): BM25's confident lexical false
# positives outvoted correct semantic hits on paraphrased queries (0.84 -> 0.59).
# Hybrid and BM25 remain selectable per request.
MODES = ("dense", "hybrid", "bm25")
DEFAULT_MODE = "dense"


class Retriever:
    def __init__(self, docs, bm25: BM25, dense: DenseIndex):
        self.by_id = {d["id"]: d for d in docs}
        self.bm25, self.dense = bm25, dense

    def search(self, query: str, k: int = 5, mode: str = DEFAULT_MODE, kinds=None, depth: int = 50):
        """Return (hits, mode_used, note). hit = {"id", "score", "doc"}."""
        kinds = set(kinds) if kinds else None
        note = None
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == "bm25":
            ranked, used = self.bm25.search(query, k, kinds), "bm25"
        else:
            dense_ranked = None
            if self.dense.available:
                try:
                    dense_ranked = self.dense.search(query, max(k, depth), kinds)
                except DenseUnavailable as e:
                    note = f"dense unavailable ({e}); fell back to bm25"
            else:
                note = "no dense index yet; fell back to bm25"
            if dense_ranked is None:
                ranked, used = self.bm25.search(query, k, kinds), "bm25"
            elif mode == "dense":
                ranked, used = dense_ranked[:k], "dense"
            else:
                ranked = rrf(self.bm25.search(query, depth, kinds), dense_ranked)[:k]
                used = "hybrid"
        hits = [{"id": i, "score": round(s, 6), "doc": self.by_id[i]}
                for i, s in ranked if i in self.by_id]
        return hits, used, note
