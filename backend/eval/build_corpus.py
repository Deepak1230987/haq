"""Turn real government PDFs into clauses with the backend's own extraction and segmentation.

    uv run python -m eval.build_corpus <pdf-dir> eval/corpus/clauses.jsonl

Only pages with a usable text layer are kept: OCR needs an LLM, and this corpus must be built the
same way every time. The PDFs themselves are not committed; sources.json says where each came from.
"""

import hashlib
import json
import sys
from pathlib import Path

import pymupdf

from app.documents.extract import extract_pages
from app.documents.normalize import detect_language, normalize
from app.documents.segment import find_furniture, segment_page


def build(pdf: Path) -> tuple[list[dict], dict]:
    content = pdf.read_bytes()
    with pymupdf.open(stream=content, filetype="pdf") as document:
        page_count = document.page_count
    pages = extract_pages(content, list(range(1, page_count + 1)))
    native = [page for page in pages if page.data is not None]
    furniture = find_furniture([page.data for page in native])
    clauses = []
    for page in native:
        for draft in segment_page(page.page, page.data, furniture, "native"):
            clauses.append(
                {
                    "doc": pdf.stem,
                    "page": draft.page,
                    "kind": draft.kind,
                    "lang": detect_language(draft.text),
                    "text": draft.text,
                    "norm_text": normalize(draft.text),
                }
            )
    stats = {
        "doc": pdf.stem,
        "sha256": hashlib.sha256(content).hexdigest(),
        "pages": page_count,
        "native_pages": len(native),
        "clauses": len(clauses),
    }
    return clauses, stats


def main() -> None:
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as file:
        for pdf in sorted(source.glob("*.pdf")):
            clauses, stats = build(pdf)
            print(json.dumps(stats))
            for clause in clauses:
                file.write(json.dumps(clause, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
