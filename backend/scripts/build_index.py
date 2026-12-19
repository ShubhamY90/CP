"""Build knowledge/index.json from the PDFs and Markdown files in backend/knowledge.

    cd backend && python -m scripts.build_index
"""
from app.services.knowledge.ingest import build_index, save_index, INDEX_PATH

if __name__ == "__main__":
    chunks = build_index()
    save_index(chunks)
    by_doc: dict[str, int] = {}
    for c in chunks:
        by_doc[c["doc_id"]] = by_doc.get(c["doc_id"], 0) + 1
    print(f"Wrote {len(chunks)} chunks to {INDEX_PATH}: {by_doc}")
