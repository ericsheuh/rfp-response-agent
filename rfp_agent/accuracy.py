"""Quick accuracy check against the sample RFP's answer key, for the app.

No AI involved, so it's instant and free. Key facts are checked by plain text
matching, which is stricter than the AI-graded check in scripts/evaluate.py
(it can miss a fact written in different words).
"""
from __future__ import annotations

import csv
import re
from pathlib import Path


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("–", "-").replace("—", "-")).strip()


def check(answers, key_path: Path) -> dict:
    key = {r["qid"]: r for r in csv.DictReader(open(key_path))}
    by_qid = {a.qid: a for a in answers}
    risky = [q for q, k in key.items() if k["expected_confidence"] in ("review", "none")]
    flagged = [q for q in risky if q in by_qid and by_qid[q].confidence != "high"]
    false_conf = [q for q in risky if q in by_qid and by_qid[q].confidence == "high"]
    over = [q for q, k in key.items() if k["expected_confidence"] == "high" and q in by_qid
            and by_qid[q].confidence != "high"]

    facts_ok = facts_total = cite_ok = cite_total = 0
    misses = []
    for q, k in key.items():
        a = by_qid.get(q)
        if not a:
            continue
        facts = [f for f in k["key_facts"].split(" | ") if f]
        if facts and k["expected_confidence"] == "high":
            facts_total += 1
            missing = [f for f in facts if _norm(f) not in _norm(a.answer)]
            if missing:
                misses.append((q, ", ".join(missing)))
            else:
                facts_ok += 1
        expected = {s for s in k["expected_sources"].split(" | ") if s}
        if expected and a.answer:
            cite_total += 1
            cite_ok += bool(expected & {c["source"] for c in a.citations})

    return {
        "risky": len(risky), "flagged": len(flagged), "false_confidence": false_conf, "over_flagged": over,
        "facts_ok": facts_ok, "facts_total": facts_total, "fact_misses": misses,
        "cite_ok": cite_ok, "cite_total": cite_total,
    }
