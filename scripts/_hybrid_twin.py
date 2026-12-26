#!/usr/bin/env python3
"""
Python twins of the hybrid-retrieval machinery (U5 lane d), used by scripts/e2e_hybrid_retrieval.py:
  * PolicyRetrieval.terms / stem / unicodeTerms (Latin text) and BM25 with the coverage gate;
  * helix-concept-hash/1 (docs/HYBRID-RETRIEVAL.md §2), reading the committed lexicon;
  * reciprocal-rank fusion with the tie-breaks of HybridRetrieval.

Importing this module starts nothing and needs no stack.
"""
import json
import math
import os
import re
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEXICON = os.path.join(ROOT, "decision-service", "src", "main", "resources", "retrieval", "concept-lexicon-v1.json")

K1, B, MIN_COVERAGE = 1.2, 0.75, 0.5
STOP = set("""a an and are as at be been being by can could do does for from had has have how i if in into is it its may
me might must my no not of on or our shall should so such than that the their them then there these they this those to
under upon us was we were what when where which while who whom why will with would you your any all each per also about
tell please according say says said policy's bank's""".split())


# ---------------------------------------------------------------- tokens

def stem(t):
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("sses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss") and not t.endswith("us") and not t.endswith("is"):
        return t[:-1]
    return t


def terms(text):
    out = []
    if text is None:
        return out
    for raw in re.split(r"[^a-z0-9%]+", text.lower()):
        t = raw.replace("%", "")
        if not t or t in STOP:
            continue
        if len(t) < 2 and not t[0].isdigit():
            continue
        out.append(stem(t))
    return out


def unicode_terms(text):
    """Latin-script text only (the suite's fixtures): every word goes through `terms`, as in the Java."""
    out = []
    if text is None:
        return out
    for raw in re.split(r"[^\w%]+|_", text.lower()):
        if not raw:
            continue
        if all(ord(ch) < 0x0250 for ch in raw):
            out.extend(terms(raw))
        elif len(raw) >= 2:
            out.append(raw)
    return out


def query_terms(q, tok=terms):
    seen, out = set(), []
    for t in tok(q):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def rnd(v):
    """Java's Math.round(v * 10000.0) / 10000.0 (half up)."""
    return math.floor(v * 10000.0 + 0.5) / 10000.0


def _raw(question, docs, tok=terms):
    """[(id, score, coverage, matched)] for every doc, in input order: ungated, unsorted and UNROUNDED."""
    q = query_terms(question, tok)
    if not q or not docs:
        return []
    n = len(docs)
    tf, ln, df, total = {}, {}, {}, 0
    for i, text in docs:
        ts = tok(text)
        f = {}
        for t in ts:
            f[t] = f.get(t, 0) + 1
        tf[i], ln[i] = f, len(ts)
        total += len(ts)
        for t in f:
            df[t] = df.get(t, 0) + 1
    avg = max(1.0, total / n)
    out = []
    for i, _ in docs:
        f, score, matched = tf[i], 0.0, []
        for t in q:
            c = f.get(t)
            if c is None:
                continue
            matched.append(t)
            dft = df.get(t, 0)
            idf = math.log(1 + (n - dft + 0.5) / (dft + 0.5))
            score += idf * (c * (K1 + 1)) / (c + K1 * (1 - B + B * ln[i] / avg))
        cov = len(matched) / len(q)
        out.append((i, score, cov, matched))
    return out


def scored(question, docs, tok=terms):
    """Every doc's BM25 hit (score and coverage rounded to 4 dp, as the service shows them), ungated, in input order."""
    return [(i, rnd(s), rnd(c), m) for i, s, c, m in _raw(question, docs, tok)]


def rank(question, docs, k, tok=terms):
    """The gated ranking. The gate is decided on the UNROUNDED score and coverage (PolicyRetrieval.bm25), the hits
    carry the rounded values and are sorted on them."""
    hits = [(i, rnd(s), rnd(c), m) for i, s, c, m in _raw(question, docs, tok) if s > 0 and c >= MIN_COVERAGE]
    hits.sort(key=lambda h: (-h[1], h[0]))
    return hits[:k]


# ---------------------------------------------------------------- helix-concept-hash/1

def load_lexicon(path=LEXICON):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    by_token = {}
    for c in doc["concepts"]:
        for term in c["terms"]:
            toks = terms(term)
            assert len(toks) == 1, term
            by_token.setdefault(toks[0], set()).add(c["id"])
    return doc, {t: sorted(v) for t, v in by_token.items()}


FNV_OFFSET, FNV_PRIME, MASK = 0xcbf29ce484222325, 0x100000001b3, (1 << 64) - 1


def fnv1a(s):
    h = FNV_OFFSET
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * FNV_PRIME) & MASK
    return h


def f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


def embed(text, lexicon, dims, concept_weight, tok=terms):
    counts, base = {}, {}
    for t in tok(text):
        for feat, w in [("t:" + t, 1.0)] + [("c:" + c, concept_weight) for c in lexicon.get(t, [])]:
            counts[feat] = counts.get(feat, 0) + 1
            base[feat] = w
    vec = [0.0] * dims
    for feat in sorted(counts, key=lambda s: s.encode("utf-16-be")):
        w = base[feat] * (1.0 + math.log(counts[feat]))
        h = fnv1a(feat)
        idx = h % dims
        vec[idx] += -w if (h >> 63) & 1 else w
    norm2 = 0.0
    for v in vec:
        norm2 += v * v
    if norm2 == 0.0:
        return [0.0] * dims
    norm = math.sqrt(norm2)
    return [f32(v / norm) for v in vec]


def similarity(a, b):
    s = 0.0
    for i in range(len(a)):
        s += a[i] * b[i]
    return s


# ---------------------------------------------------------------- reciprocal-rank fusion

def fuse(bm25, dense, k, w_bm25, w_dense, scored_by_id, top_k):
    """bm25: [id] in BM25 order; dense: [id] in dense order. Returns [(id, fused, bm25Rank, denseRank)]."""
    rb = {d: i + 1 for i, d in enumerate(bm25)}
    rd = {d: i + 1 for i, d in enumerate(dense)}
    out = []
    for d in list(dict.fromkeys(list(bm25) + list(dense))):
        f = 0.0
        if d in rb:
            f += w_bm25 / (k + rb[d])
        if d in rd:
            f += w_dense / (k + rd[d])
        if f == 0.0:
            continue
        out.append((d, f, rb.get(d), rd.get(d)))
    out.sort(key=lambda x: (-x[1], -scored_by_id.get(x[0], 0.0), x[0]))
    return out[:top_k]
