"""Loads knowledge base documents (.md, .txt, .docx, .xlsx, .csv, .pdf) into plain text."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

import docx
from openpyxl import load_workbook

SUPPORTED = {".md", ".txt", ".docx", ".xlsx", ".csv", ".pdf"}


@dataclass
class Document:
    name: str
    text: str


def _docx_text(data) -> str:
    d = docx.Document(data)
    lines = []
    for p in d.paragraphs:
        if not p.text.strip():
            continue
        style = (p.style.name or "").lower()
        prefix = "## " if style.startswith("heading") or style == "title" else ""
        lines.append(prefix + p.text.strip())
    return "\n".join(lines)


def _xlsx_text(data) -> str:
    wb = load_workbook(data, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [r for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
        if not rows:
            continue
        header = [str(c) if c is not None else f"Column {i + 1}" for i, c in enumerate(rows[0])]
        out.append(f"Sheet: {ws.title}")
        for n, row in enumerate(rows[1:], start=2):
            cells = [f"{h}: {v}" for h, v in zip(header, row) if v is not None]
            out.append(f"Row {n} | " + " | ".join(cells))
    return "\n".join(out)


def _csv_text(raw: str) -> str:
    rows = list(csv.reader(io.StringIO(raw)))
    if not rows:
        return ""
    header = rows[0]
    return "\n".join(
        f"Row {n} | " + " | ".join(f"{h}: {v}" for h, v in zip(header, r) if v)
        for n, r in enumerate(rows[1:], start=2)
    )


def _pdf_text(data) -> str:
    from pypdf import PdfReader
    reader = PdfReader(data)
    return "\n\n".join(f"[Page {i}]\n{(page.extract_text() or '').strip()}" for i, page in enumerate(reader.pages, start=1))


def load_document(name: str, data: bytes) -> Document:
    """Parse one file's bytes. Works for paths on disk and for Streamlit uploads."""
    suffix = Path(name).suffix.lower()
    if suffix in (".md", ".txt"):
        text = data.decode("utf-8", errors="replace")
    elif suffix == ".docx":
        text = _docx_text(io.BytesIO(data))
    elif suffix == ".xlsx":
        text = _xlsx_text(io.BytesIO(data))
    elif suffix == ".csv":
        text = _csv_text(data.decode("utf-8", errors="replace"))
    elif suffix == ".pdf":
        text = _pdf_text(io.BytesIO(data))
    else:
        raise ValueError(f"Unsupported file type: {name}")
    return Document(name=Path(name).name, text=text.strip())


def load_folder(folder: Path) -> list[Document]:
    return [
        load_document(p.name, p.read_bytes())
        for p in sorted(Path(folder).iterdir())
        if p.suffix.lower() in SUPPORTED and not p.name.startswith(("~$", "."))
    ]
