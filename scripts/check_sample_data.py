"""Sanity checks on the sample data: every key fact in the answer key exists in its
cited source, and the 'none' topics really are absent from the knowledge base."""
from pathlib import Path

import docx
from openpyxl import load_workbook

from rfp_questions import TABS

KB = Path(__file__).resolve().parent.parent / "data" / "kb"


def text_of(path):
    if path.suffix == ".md":
        return path.read_text()
    if path.suffix == ".docx":
        return "\n".join(p.text for p in docx.Document(path).paragraphs)
    if path.suffix == ".xlsx":
        wb = load_workbook(path)
        return "\n".join(str(c) for ws in wb for row in ws.iter_rows(values_only=True) for c in row if c)
    raise ValueError(path)


docs = {p.name: text_of(p).lower() for p in KB.iterdir()}
everything = "\n".join(docs.values())
problems = []

for tab, items in TABS.items():
    for q in items:
        if "qid" not in q:
            continue
        for src in q["sources"]:
            if src not in docs:
                problems.append(f"{q['qid']}: missing source {src}")
        for fact in q["key_facts"]:
            if not any(fact.lower() in docs[s] for s in q["sources"] if s in docs):
                problems.append(f"{q['qid']}: fact '{fact}' not found in {q['sources']}")

absent_terms = ["carbon", "sustainab", "diversity", "minority-owned", "women-owned", "insurance",
                "duns", "tax id", "spanish", "monthly avail", "available impressions"]
for term in absent_terms:
    if term in everything:
        problems.append(f"gap term '{term}' unexpectedly present in KB")

print("\n".join(problems) if problems else "All checks passed.")
