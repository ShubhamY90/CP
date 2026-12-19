"""Turn the knowledge documents into citable chunks.

Each chunk keeps where it came from (document, page, paragraph number) so every answer can cite
the exact passage. PDFs are read with pypdf; Markdown files are split on headings. The result is
written to `knowledge/index.json` by `scripts/build_index.py` and loaded at runtime.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
from typing import Any, Iterable

KNOWLEDGE_DIR = pathlib.Path(__file__).resolve().parents[3] / "knowledge"
INDEX_PATH = KNOWLEDGE_DIR / "index.json"

# Human titles for the source files (anything else gets its file name as title).
DOCS: dict[str, dict[str, str]] = {
    "RWBCIS_Revised_Guidelines.pdf": {
        "doc_id": "rwbcis", "title": "RWBCIS Revised Operational Guidelines",
        "source": "https://pmfby.gov.in/pdf/RWBCIS_Revised_Guidelines_1.pdf"},
    "PMFBY_Revamped_Operational_Guidelines_2020.pdf": {
        "doc_id": "pmfby2020", "title": "PMFBY Revamped Operational Guidelines (Aug 2020)",
        "source": "https://pmfby.gov.in/pdf/Revamped%20Operational%20Guidelines_17th%20August%202020.pdf"},
    "PMFBY_WINDS_Manual_2023.pdf": {
        "doc_id": "winds2023", "title": "PMFBY WINDS Manual 2023 (hyperlocal weather data)",
        "source": "https://pmfby.gov.in/pdf/PMFBY_WINDS_Manual_2023_for_Hyperlocal_Weather_Data_Procurement_120923.pdf"},
    "claimpilot_rules.md": {
        "doc_id": "claimpilot", "title": "ClaimPilot claim rules", "source": "backend/knowledge/claimpilot_rules.md"},
}

TARGET_WORDS = 220          # ~300 tokens per chunk
MAX_WORDS = 360
_PARA = re.compile(r"^\s*(\d{1,2}\.(?:\d{1,2}\.?){0,4})\s+(?=[A-Za-z(\u201c\"])")   # "21. ", "21.4 ", "7.1.10 " then a word
_HEADER_NOISE = re.compile(r"(www\.pmfby\.gov\.in|Revised Operational Guidelines of PMFBY|^\s*\d{1,3}\s*$)", re.I)


def _clean(text: str) -> str:
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl").replace("\u00a0", " ")
    lines = [ln.rstrip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln.strip() and not _HEADER_NOISE.search(ln.strip()))


def _chunk_id(doc_id: str, page: Any, n: int, text: str) -> str:
    return f"{doc_id}-p{page}-{n}-" + hashlib.sha1(text.encode()).hexdigest()[:6]


def _split_paragraphs(text: str) -> Iterable[tuple[str | None, str]]:
    """Yield (paragraph number or None, paragraph text) from one page of guideline text."""
    section, buf = None, []
    for ln in text.splitlines():
        m = _PARA.match(ln)
        if m and buf:
            yield section, "\n".join(buf)
            buf = []
        if m:
            section = m.group(1).rstrip(".")
        buf.append(ln.strip())
    if buf:
        yield section, "\n".join(buf)


def _pack(doc: dict[str, str], page: Any, paras: Iterable[tuple[str | None, str]], start_section: str | None):
    """Merge short paragraphs into chunks of about TARGET_WORDS, never across a page.

    `section` is the first paragraph number in the chunk; `sections` lists every number it holds,
    so a question about "para 21.5" finds the chunk even when 21.4-21.6 share it.
    """
    chunks: list[tuple[list[str], str]] = []
    cur: list[str] = []
    secs: list[str] = []
    words = 0
    last = start_section
    for sec, para in paras:
        own = sec
        sec = sec or last
        last = sec
        n = len(para.split())
        if cur and (words + n > MAX_WORDS or (words >= TARGET_WORDS and own is not None)):
            chunks.append((secs, "\n".join(cur)))
            cur, secs, words = [], [], 0
        if sec and sec not in secs:
            secs.append(sec)
        cur.append(para)
        words += n
    if cur:
        chunks.append((secs, "\n".join(cur)))
    out = []
    for i, (secs_, text) in enumerate(chunks):
        out.append({"chunk_id": _chunk_id(doc["doc_id"], page, i, text), "doc_id": doc["doc_id"],
                    "title": doc["title"], "source": doc["source"], "page": page,
                    "section": secs_[0] if secs_ else None, "sections": secs_, "text": text})
    return out, last


def ingest_pdf(path: pathlib.Path) -> list[dict[str, Any]]:
    from pypdf import PdfReader      # imported lazily: only the index build needs it

    doc = DOCS.get(path.name) or {"doc_id": path.stem.lower(), "title": path.stem, "source": str(path.name)}
    reader = PdfReader(str(path))
    chunks, section = [], None
    for pno, page in enumerate(reader.pages, start=1):
        text = _clean(page.extract_text() or "")
        if len(text) < 40:
            continue
        got, section = _pack(doc, pno, _split_paragraphs(text), section)
        # cover pages and tables of contents carry no rules, only words that match every query
        got = [c for c in got if len(c["text"].split()) >= 40 or c["sections"]]
        if pno <= 3:
            got = [c for c in got if not re.search(r"\.{5,}|contents", c["text"], re.I) and len(c["text"].split()) >= 40]
        chunks.extend(got)
    return chunks


def ingest_markdown(path: pathlib.Path) -> list[dict[str, Any]]:
    doc = DOCS.get(path.name) or {"doc_id": path.stem.lower(), "title": path.stem, "source": str(path.name)}
    chunks, heading, buf = [], None, []

    def flush():
        if buf and "".join(buf).strip():
            text = "\n".join(buf).strip()
            chunks.append({"chunk_id": _chunk_id(doc["doc_id"], "md", len(chunks), text), "doc_id": doc["doc_id"],
                           "title": doc["title"], "source": doc["source"], "page": None,
                           "section": heading, "sections": [heading] if heading else [], "text": text})

    for ln in path.read_text().splitlines():
        if ln.startswith("#"):
            flush()
            buf = []
            heading = ln.lstrip("#").strip()
            continue
        buf.append(ln)
    flush()
    return chunks


def policy_term_sheet(policy: dict[str, Any]) -> dict[str, Any]:
    """One citable chunk per insurance policy, rendered from its stored record."""
    pid = str(policy.get("id", ""))
    full = policy.get("rainfall_max_payout_mm")
    text = (f"Policy {policy.get('policy_number') or pid} for farm {policy.get('farm_id')}: status {policy.get('status')}, "
            f"coverage {str(policy.get('coverage_start'))[:10]} to {str(policy.get('coverage_end'))[:10]}, "
            f"sum insured Rs {policy.get('sum_insured')}, rainfall trigger {policy.get('rainfall_trigger_mm')} mm/hr, "
            f"full payout at {full if full is not None else 'default 1.5x trigger'} mm/hr, "
            f"payout limit {policy.get('payout_limit') or 'sum insured'}, crop {policy.get('crop_type') or policy.get('crop') or 'not stated'}.")
    return {"chunk_id": f"policy-{pid}", "doc_id": "policies", "title": f"Policy term sheet {policy.get('policy_number') or pid}",
            "source": f"firestore:policies/{pid}", "page": None, "section": None, "sections": [], "text": text, "policy_id": pid}


def build_index(directory: pathlib.Path = KNOWLEDGE_DIR) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for path in sorted(directory.iterdir()):
        if path.suffix.lower() == ".pdf":
            chunks.extend(ingest_pdf(path))
        elif path.suffix.lower() == ".md" and path.name != "README.md":
            chunks.extend(ingest_markdown(path))
    return chunks


def save_index(chunks: list[dict[str, Any]], path: pathlib.Path = INDEX_PATH) -> None:
    path.write_text(json.dumps({"version": 1, "chunks": chunks}, ensure_ascii=False))
