"""Write a cited answer from retrieved chunks, and check it before anyone sees it.

The model only sees the retrieved passages, labelled C1..Cn. It must cite a label after each
sentence. The answer is rejected (and replaced by quoted extracts) when it cites a label that was
not retrieved, or when a sentence holds a number that is not in the passages it cites.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from app.services.agents import llm as llm_mod

SYSTEM = (
    "You answer questions for crop-insurance staff using ONLY the numbered passages provided. "
    "Every sentence must end with the label(s) of the passage(s) that support it, like [C2] or [C1][C3]. "
    "Copy numbers exactly as written in the passages; never compute or invent a number. "
    "If the passages do not answer the question, set unanswerable to true and say so in one sentence. "
    'Reply with JSON {"answer": "<=120 words", "citations": ["C1", ...], "unanswerable": false}.'
)
_LABEL = re.compile(r"\[C(\d+)\]")
_SEGMENT = re.compile(r"(.*?)((?:\s*\[C\d+\])+)", re.S)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'₹0-9])")
MIN_SCORE = 4.0        # below this BM25 score the passage is treated as not relevant
MIN_COVERAGE = 0.4     # the best passage must hold this share of the question's information, or we abstain
SECOND_CITE = 0.9      # quote a second passage only when it scores this close to the first


def _labelled(chunks: list[dict[str, Any]]) -> str:
    parts = []
    for i, c in enumerate(chunks, start=1):
        where = f"{c['title']}" + (f", page {c['page']}" if c.get("page") else "") + (
            f", para {c['section']}" if c.get("section") else "")
        parts.append(f"[C{i}] ({where})\n{c['text'][:1800]}")
    return "\n\n".join(parts)


def check(text: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grounding checks for an answer that cites C-labels. Returns a list of {name, passed, detail}."""
    checks = []
    labels = [int(x) for x in _LABEL.findall(text)]
    bad = [n for n in labels if n < 1 or n > len(chunks)]
    checks.append({"name": "citations_were_retrieved", "passed": not bad,
                   "detail": "every cited passage was retrieved" if not bad else f"cites unknown passage(s) {bad}"})
    # A citation covers the text since the previous citation (so a quoted passage of several sentences
    # followed by one label counts as cited). Trailing text with no label is uncited.
    segments = [(m.group(1), _LABEL.findall(m.group(2))) for m in _SEGMENT.finditer(text)]
    tail = _SEGMENT.sub("", text).strip()
    uncited = 1 if tail and len(tail) > 3 else 0
    checks.append({"name": "every_sentence_cited", "passed": not uncited and bool(segments),
                   "detail": "all statements carry a citation" if not uncited and segments else "text without a citation"})
    unsupported: list[float] = []
    for body, labels_ in segments:
        cited = [chunks[int(n) - 1]["text"] for n in labels_ if 1 <= int(n) <= len(chunks)]
        unsupported += llm_mod.unsupported_numbers(body, " ".join(cited))
    checks.append({"name": "numbers_match_sources", "passed": not unsupported,
                   "detail": "every number appears in the passage it cites" if not unsupported
                   else f"numbers not in the cited passages: {unsupported[:5]}"})
    return checks


def _extractive(question: str, chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic answer: the most relevant sentences, quoted, each with its citation."""
    out, cites = [], []
    top = chunks[0].get("score") or 0.0
    picked = [c for i, c in enumerate(chunks[:2]) if i == 0 or (c.get("score") or 0.0) >= SECOND_CITE * top]
    for i, c in enumerate(picked, start=1):
        sents = [s.strip().replace("\n", " ") for s in _SENT.split(c["text"]) if len(s.strip()) > 30]
        if not sents:
            continue
        out.append(" ".join(sents[:2])[:500] + f" [C{i}]")
        cites.append(c["chunk_id"])
    text = " ".join(out)
    return {"text": text, "citations": cites, "unanswerable": not cites, "source": "extract"}


def compose(question: str, chunks: list[dict[str, Any]], *,
            chat: Optional[Callable[[str, str], Optional[dict]]] = None, abstain: bool = False) -> dict[str, Any]:
    """Return {text, citations: [chunk_id], unanswerable, source, checks}.

    abstain=True (free questions) also refuses when no passage covers enough of the question's key terms,
    so a question about something the documents never mention gets "not covered" instead of an off-topic quote."""
    relevant = [c for c in chunks if c.get("score", MIN_SCORE) >= MIN_SCORE]
    if relevant and abstain:
        from app.services.knowledge import retriever
        if max(retriever.coverage(question, c) for c in relevant[:3]) < MIN_COVERAGE:
            relevant = []
    if not relevant:
        return {"text": "The indexed documents do not cover this question.", "citations": [],
                "unanswerable": True, "source": "none", "checks": [], "passages": []}
    chat = chat or llm_mod.chat_json
    out = chat(SYSTEM, f"Question: {question}\n\nPassages:\n{_labelled(relevant)}")
    if isinstance(out, dict) and isinstance(out.get("answer"), str):
        text = out["answer"].strip()
        if out.get("unanswerable") is True:
            return {"text": text or "The documents do not answer this.", "citations": [], "unanswerable": True,
                    "source": "llm", "checks": [], "passages": relevant}
        checks = check(text, relevant)
        if all(c["passed"] for c in checks):
            ids = sorted({int(n) for n in _LABEL.findall(text)})
            return {"text": text, "citations": [relevant[n - 1]["chunk_id"] for n in ids], "unanswerable": False,
                    "source": "llm", "checks": checks, "passages": relevant}
        rejected = checks
    else:
        rejected = None
    res = _extractive(question, relevant)
    res["checks"] = check(res["text"], relevant)
    if rejected:
        res["rejected_llm_checks"] = rejected
    res["passages"] = relevant
    return res


def render(answer: dict[str, Any]) -> dict[str, Any]:
    """Public form: C-labels replaced by numbered markers matching the citations list order."""
    passages = answer.get("passages") or []
    order = {cid: i + 1 for i, cid in enumerate(answer.get("citations") or [])}

    def sub(m: re.Match) -> str:
        n = int(m.group(1))
        if 1 <= n <= len(passages):
            k = order.get(passages[n - 1]["chunk_id"])
            return f"[{k}]" if k else ""
        return ""
    return {"text": _LABEL.sub(sub, answer.get("text", "")), "citations": answer.get("citations") or [],
            "unanswerable": bool(answer.get("unanswerable")), "source": answer.get("source"),
            "checks": answer.get("checks") or []}
