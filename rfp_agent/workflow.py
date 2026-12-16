"""Review workflow: row status, tab owners and per-tab handoff summaries.

Confidence decides what a reviewer looks at first. It never approves anything:
every row needs a person to mark it Approved before the RFP can go to the client.
"""
from __future__ import annotations

OPEN = "Open question"
NEEDS_INPUT = "Needs input"
DRAFT = "Ready to verify"
APPROVED = "Approved"
STATUSES = [OPEN, NEEDS_INPUT, DRAFT, APPROVED]
STATUS_ORDER = {s: i for i, s in enumerate(STATUSES)}

_FROM_CONFIDENCE = {"none": OPEN, "review": NEEDS_INPUT, "high": DRAFT}

# Default team per tab, matched on keywords in the tab name. Editable in the app.
_OWNER_RULES = [
    (("finance", "commercial", "pricing", "billing"), "Finance"),
    (("brand safety", "compliance", "legal", "privacy", "security"), "Legal & Privacy"),
    (("data", "audience", "identity"), "Data"),
    (("measurement", "reporting", "analytics"), "Analytics"),
    (("trading", "operations", "activation"), "Ad Operations"),
    (("service", "support", "account management"), "Client Services"),
    (("company", "overview", "general"), "Sales"),
]


def initial_status(confidence: str) -> str:
    return _FROM_CONFIDENCE.get(confidence, NEEDS_INPUT)


def default_owner(tab: str) -> str:
    name = tab.lower()
    for keywords, owner in _OWNER_RULES:
        if any(k in name for k in keywords):
            return owner
    return "Unassigned"


def progress(statuses: dict[str, str]) -> dict[str, int]:
    counts = {s: 0 for s in STATUSES}
    for s in statuses.values():
        counts[s] = counts.get(s, 0) + 1
    counts["total"] = len(statuses)
    return counts


def handoff_summary(tab: str, owner: str, answers, statuses: dict[str, str], due: str = "") -> str:
    """Plain-text message an account lead can paste into Slack or email to the tab owner."""
    rows = [a for a in answers if a.tab == tab]
    by_status = {s: [a for a in rows if statuses.get(a.qid) == s] for s in STATUSES}
    n_open, n_input, n_draft, n_done = (len(by_status[s]) for s in STATUSES)

    lines = [f"{tab} — owner: {owner}",
             f"{len(rows)} questions: {n_open} open, {n_input} need input, {n_draft} drafts to verify, {n_done} approved."]
    if by_status[OPEN]:
        lines += ["", "Open questions (no answer in our knowledge base, please supply one):"]
        lines += [f"- {a.qid}: {a.question}" for a in by_status[OPEN]]
    if by_status[NEEDS_INPUT]:
        lines += ["", "Needs input (draft written, but something must be confirmed):"]
        lines += [f"- {a.qid}: {a.reason}" for a in by_status[NEEDS_INPUT]]
    if by_status[DRAFT]:
        lines += ["", f"Drafts to verify: {', '.join(a.qid for a in by_status[DRAFT])}"]
    ask = "Please review every row in the Review Tracker tab and mark each one Approved"
    lines += ["", ask + (f" by {due}." if due else ".")]
    return "\n".join(lines)
