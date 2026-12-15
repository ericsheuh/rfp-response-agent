"""Where each answer came from: document, section (or sheet and row, or page) and the quoted text.

Claude cites a document and quotes the passage it used; answerer.py checks the quote is really in that
document. This module finds where in the document the quote sits, so reviewers can jump straight to it:

    01_Company_Overview.md > Key facts: "Series C of $48M closed in May 2023, led by Halden Ventures."
"""
from __future__ import annotations

import re

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_ROW = re.compile(r"^Row (\d+) \|")
_PAGE = re.compile(r"^\[Page (\d+)\]$")


def _n(s: str) -> str:
    """Same normalization the citation check uses, without trimming the ends."""
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-").replace("**", "").replace("|", " ")
    return re.sub(r"\s+", " ", s)


def locate(text: str, quote: str) -> str:
    """Section, sheet and row, or page where the quote starts in a document's text; "" if not found."""
    target = _n(quote).strip(" .")
    if not target:
        return ""
    lines = text.splitlines()
    joined, starts = "", []
    for line in lines:
        starts.append(len(joined))
        joined += _n(line) + " "
    pos = joined.find(target)
    if pos < 0:
        return ""
    hit = max(i for i, s in enumerate(starts) if s <= pos)

    headings: list[tuple[int, str]] = []
    sheet = page = row = ""
    for line in lines[:hit + 1]:
        line = line.strip()
        m = _HEADING.match(line)
        if m:
            level = len(m.group(1))
            headings = [h for h in headings if h[0] < level] + [(level, m.group(2).strip())]
        elif line.startswith("Sheet: "):
            sheet, row = line[len("Sheet: "):], ""
        elif _PAGE.match(line):
            page = _PAGE.match(line).group(1)
    m = _ROW.match(lines[hit].strip())
    if m:
        row = m.group(1)

    if sheet or row:
        return ", ".join(p for p in (f"sheet {sheet}" if sheet else "", f"row {row}" if row else "") if p)
    if page:
        return f"page {page}"
    # The document title (a lone top-level heading) adds nothing next to the file name
    parts = [h for lvl, h in headings if not (lvl == 1 and len(headings) > 1)]
    return " > ".join(parts)


def add_locations(answers, docs) -> None:
    """Fills in each citation's "location" from the knowledge base documents."""
    by_name = {d.name: d.text for d in docs}
    for a in answers:
        for c in a.citations:
            if "location" not in c and c.get("source") in by_name:
                c["location"] = locate(by_name[c["source"]], c.get("quote", ""))


def source_documents(a) -> str:
    """The "Source" column: each document the answer drew on, one per line."""
    return "\n".join(dict.fromkeys(c["source"] for c in a.citations if c.get("source")))


def source_sections(a) -> str:
    """The "Source section" column: the section, sheet and row, or page within each document, one per line.
    Prefixed with the document name when an answer draws on more than one document."""
    docs = dict.fromkeys(c["source"] for c in a.citations if c.get("source"))
    lines = []
    for c in a.citations:
        where = c.get("location") or "location not found"
        line = f"{c['source']}: {where}" if len(docs) > 1 else where
        if line not in lines:
            lines.append(line)
    return "\n".join(lines)


def format_sources(a) -> str:
    """One line per citation: document > section: "quote". Shown in the Sources column and cell notes."""
    lines = []
    for c in a.citations:
        where = c["source"] + (f" > {c['location']}" if c.get("location") else "")
        quote = (c.get("quote") or "").strip()
        line = f'{where}: "{quote}"' if quote else where
        if c.get("verified") is False:
            line += " (quote not found in the document)"
        lines.append(line)
    return "\n".join(lines) or "None"
