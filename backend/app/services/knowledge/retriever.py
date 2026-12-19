"""BM25 search over the knowledge chunks (scheme guidelines, ClaimPilot rules, policy term sheets).

BM25 suits this corpus: guideline text is full of exact terms ("Strike 1", "Notional", "RUA",
"term sheet") that keyword scoring matches reliably. The index loads once from knowledge/index.json.
"""
from __future__ import annotations

import json
import math
import re
import threading
from collections import Counter
from typing import Any, Optional

from app.services.knowledge.ingest import INDEX_PATH

_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)*")
_STOP = set("""a an and are as at be by for from has have in is it its of on or that the this to was were will with
which who what when where how why does do can shall should may any all not no under happens happen must many much
would could if there their them our we us me my you your get got""".split())
# A few domain synonyms so plain-English questions reach guideline wording.
_SYNONYMS = {
    "rain": ["rainfall"], "rainfall": ["rain"], "payout": ["claim", "payment"], "claim": ["claims", "payout"],
    "claims": ["claim"], "excess": ["excess"], "threshold": ["strike", "trigger"], "trigger": ["strike", "threshold"],
    "strike": ["trigger"], "farmer": ["farmers", "cultivators"], "farmers": ["farmer"], "deadline": ["timelines", "days"],
    "weather": ["weather"], "station": ["awsx", "aws", "stations"], "rwbcis": ["restructured", "weather", "based"],
    "pmfby": ["pradhan", "mantri", "fasal", "bima"], "premium": ["premium"], "sum": ["sum"], "insured": ["insured"],
    "pay": ["payable"], "pays": ["payable"], "fails": ["fault", "malfunctioning"], "fail": ["fault", "malfunctioning"],
    "down": ["fault", "malfunctioning"], "backup": ["back-up", "back"], "localised": ["localized"], "localized": ["localised"],
}


def _stem(t: str) -> str:
    """Plural folding only ("oilseeds" -> "oilseed", "claims" -> "claim"); enough for guideline wording."""
    if len(t) > 4 and not t[0].isdigit():
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith("s") and not t.endswith("ss"):
            return t[:-1]
    return t


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = docs
        self.len = [len(d) for d in docs]
        self.avg = (sum(self.len) / len(docs)) if docs else 0.0
        self.tf = [Counter(d) for d in docs]
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            norm = self.k1 * (1 - self.b + self.b * self.len[i] / (self.avg or 1))
            for t in query:
                f = tf.get(t)
                if f:
                    s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (f + norm)
            out.append(s)
        return out


PROXIMITY = 0.6
RERANK = 20
_SENTENCE = re.compile(r"(?<=[.;:])\s+|\n\s*(?=\d{1,2}\.\d)")


class Index:
    def __init__(self, chunks: list[dict[str, Any]]):
        self.chunks = chunks
        self.by_id = {c["chunk_id"]: c for c in chunks}
        self.bm25 = BM25([tokenize(f"{c.get('title','')} {c.get('section') or ''} {c['text']}") for c in chunks])

    def search(self, query: str, k: int = 6, doc_ids: Optional[set[str]] = None, min_score: float = 1.0) -> list[dict[str, Any]]:
        q = tokenize(query)
        expanded = list(q)
        for t in q:
            expanded.extend(_stem(x) for x in _SYNONYMS.get(t, []))
        # paragraph numbers in the query ("para 21.5") boost that section directly
        paras = set(re.findall(r"\b\d{1,2}\.\d{1,2}(?:\.\d{1,2})*\b", query))
        scores = self.bm25.scores(expanded)
        ranked = []
        for i, s in enumerate(scores):
            c = self.chunks[i]
            if doc_ids and c["doc_id"] not in doc_ids:
                continue
            if paras and paras & set(c.get("sections") or [c.get("section")]):
                s += 8.0
            if s >= min_score:
                ranked.append((s, i))
        ranked.sort(key=lambda x: -x[0])
        # Re-rank the head by the best single sentence: query terms that occur together in one sentence
        # beat the same terms scattered across a table or a page.
        qset = set(q)
        head = [(s + PROXIMITY * self._best_sentence(i, qset), i) for s, i in ranked[:RERANK]]
        ranked = sorted(head, key=lambda x: -x[0]) + ranked[RERANK:]
        return [{**self.chunks[i], "score": round(s, 3)} for s, i in ranked[:k]]

    def _best_sentence(self, i: int, qset: set[str]) -> float:
        best = 0.0
        for sent in _SENTENCE.split(self.chunks[i]["text"]):
            terms = qset & set(tokenize(sent))
            if len(sent) > 400:          # a run-on table cell list is not a sentence
                continue
            best = max(best, sum(self.bm25.idf.get(t, 0.0) for t in terms))
        return best


def coverage(query: str, chunk: dict[str, Any]) -> float:
    """Share of the query's information (IDF-weighted terms) that the chunk contains. A term the corpus never
    uses counts at full weight, so a question about something the documents don't mention scores low."""
    idx = load()
    idf = idx.bm25.idf
    top = max(idf.values()) if idf else 1.0
    terms = set(tokenize(query))
    if not terms:
        return 0.0
    have = set(tokenize(f"{chunk.get('title', '')} {chunk.get('text', '')}"))
    w = {t: idf.get(t, top) for t in terms}
    hit = sum(v for t, v in w.items() if t in have or any(_stem(x) in have for x in _SYNONYMS.get(t, [])))
    return round(hit / sum(w.values()), 3)


_lock = threading.Lock()
_index: Optional[Index] = None
_extra: list[dict[str, Any]] = []        # policy term sheets added at runtime


def load(force: bool = False) -> Index:
    global _index
    with _lock:
        if _index is None or force:
            chunks: list[dict[str, Any]] = []
            if INDEX_PATH.exists():
                chunks = json.loads(INDEX_PATH.read_text()).get("chunks", [])
            _index = Index(chunks + list(_extra))
        return _index


def add_policies(policies: list[dict[str, Any]]) -> int:
    """Index (or re-index) policy term sheets so answers can cite a farmer's own policy."""
    from app.services.knowledge.ingest import policy_term_sheet
    global _extra
    sheets = {s["chunk_id"]: s for s in (_extra + [policy_term_sheet(p) for p in policies if p.get("id")])}
    _extra = list(sheets.values())
    load(force=True)
    return len(policies)


def search(query: str, k: int = 6, doc_ids: Optional[set[str]] = None) -> list[dict[str, Any]]:
    return load().search(query, k=k, doc_ids=doc_ids)


def get(chunk_id: str) -> Optional[dict[str, Any]]:
    return load().by_id.get(chunk_id)


def stats() -> dict[str, Any]:
    idx = load()
    docs = Counter(c["doc_id"] for c in idx.chunks)
    return {"chunks": len(idx.chunks), "documents": dict(docs), "loaded": bool(idx.chunks)}
