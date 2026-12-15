"""Drafts RFP answers with Claude, one call per tab, then verifies every citation.

The whole knowledge base goes into a cached system prompt. At this size (about
15K characters) that is more accurate than retrieval: the model sees every
document, so it can spot conflicts between them. A large real-world knowledge
base would need a retrieval step in front of this.
"""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

import anthropic

from .kb import Document
from .llm import call_tool
from .rfp_parser import Question

DEFAULT_MODEL = os.getenv("RFP_AGENT_MODEL", "claude-sonnet-5-5")
MATCH_MODEL = os.getenv("RFP_AGENT_MATCH_MODEL", "claude-haiku-5-5")  # spots the same question asked on two tabs
# The whole knowledge base goes into every request, so it has to fit the model's context with room to spare.
# About 500K characters is roughly 125K tokens, or 170 pages of text.
KB_MAX_CHARS = int(os.getenv("RFP_AGENT_KB_MAX_CHARS", "500000"))


def kb_size(docs: list[Document]) -> int:
    return sum(len(d.text) for d in docs)


def kb_pages(chars: int) -> int:
    """Rough page count (about 3,000 characters a page) for messages people can picture."""
    return max(1, round(chars / 3000))
CONFIDENCE_LEVELS = ("high", "review", "none")

RULES = """You draft answers to an RFP (request for proposal) on behalf of the company described in the knowledge base below. A human proposal manager reviews every answer you flag, and a wrong answer that looks confident is the worst possible outcome: it can end up in a signed contract. Being honest about uncertainty is more important than filling every row.

Rules:
1. Use only facts stated in the knowledge base. Never invent names, numbers, dates, contacts, certifications, case studies or capabilities. Do not fill gaps with industry norms or reasonable assumptions.
2. Give each answer a confidence level:
   - "high": the knowledge base fully answers the question, the sources agree, and nothing suggests the information is out of date.
   - "review": you can draft part of an answer, but a human must check it. Use this when sources conflict; when the newest source may itself be out of date or describes something still "in progress"; when the knowledge base answers only part of the question; when the answer depends on facts not in the knowledge base; or when the question asks for a commitment, exception or negotiation that the knowledge base does not explicitly cover.
   - "none": nothing in the knowledge base addresses the question. Leave the answer empty.
3. When sources conflict, draft the answer from the most recent document (compare the dates stated in each document), mark it "review", and name both sources and their values in the reason.
4. If the question asks for several things and the knowledge base covers only some, answer what is covered, say plainly what is not available, and mark it "review".
5. A clear "no" or "not supported" stated in the knowledge base is a complete answer and can be "high".
   Avoid over-flagging, because every flag costs a reviewer time:
   - A document's date alone is not a reason to flag. Flag staleness only when a document itself says something is in progress, pending, expiring or about to change, or when a newer document disagrees.
   - If the knowledge base states a policy with a condition (for example, a spend threshold), stating the policy with its condition is a complete answer and can be "high", even though you don't know which condition applies to this buyer.
   - Do not flag a complete answer just because the knowledge base lacks extra detail the question did not ask for.
6. Every "high" or "review" answer needs at least one citation. A citation's quote must be copied exactly, word for word, from the cited document: one sentence or table row, at most 40 words.
7. Write in the company's voice, using its name as the knowledge base does or "we" ("We offer..."), in plain professional language, usually 1 to 4 sentences. Follow any answer type or agency note shown with the question; for a Y/N answer type, start with "Yes" or "No".
8. Submit all answers in a single call to the submit_answers tool.
9. The reason is one short sentence for the reviewer. For "high" answers it can be brief, for example "Stated directly in the pricing document."
10. If a question shows a limit (for example "limit: 500 characters"), keep the answer within it.
"""

MATCH_RULES = """You review the questions in an RFP (request for proposal) that has several tabs, each owned by a different team. The same question is sometimes asked on more than one tab. Find the questions that must get the same answer.

Put questions in a group only when one answer would correctly and completely answer each of them: they ask for the same information about the same subject, at the same scope, in a compatible format (a Yes/No question and an open "describe" question are not compatible). Similar topics are not enough. For example, "How long do you retain log data?" and "How long do you retain audience data?" are different questions; "Do you support SSO?" and "Is single sign-on available for platform users?" are the same question.

Only group questions from different tabs. Most questions belong to no group; return an empty list when nothing matches. Submit with the submit_groups tool."""

MATCH_TOOL = {
    "name": "submit_groups",
    "description": "Submit groups of questions, from different tabs, that must get the same answer.",
    "input_schema": {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "string", "description": "qid"}, "minItems": 2},
            }
        },
        "required": ["groups"],
    },
}

LIMIT_RE = re.compile(r"(\d[\d,]*)\s*(?:-\s*)?(characters?|chars?|words?)\b", re.I)
LIMIT_CUE = re.compile(r"\b(max(?:imum)?|limit(?:ed)?|up to|no more than|not exceed|within|at most|or (?:fewer|less))\b"
                       r"|\u2264", re.I)

ANSWER_TOOL = {
    "name": "submit_answers",
    "description": "Submit drafted answers for every question in this tab.",
    "input_schema": {
        "type": "object",
        "properties": {
            "answers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "qid": {"type": "string"},
                        "answer": {"type": "string"},
                        "confidence": {"type": "string", "enum": list(CONFIDENCE_LEVELS)},
                        "reason": {"type": "string"},
                        "citations": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "source": {"type": "string", "description": "Exact document name"},
                                    "quote": {"type": "string", "description": "Verbatim passage from that document"},
                                },
                                "required": ["source", "quote"],
                            },
                        },
                    },
                    "required": ["qid", "answer", "confidence", "reason", "citations"],
                },
            }
        },
        "required": ["answers"],
    },
}


@dataclass
class Answer:
    qid: str
    tab: str
    question: str
    answer: str
    confidence: str
    reason: str
    citations: list = field(default_factory=list)   # [{"source", "quote", "verified"}]
    model_confidence: str = ""                       # before verification checks
    error: str = ""                                  # set when the tab couldn't be drafted

    def to_dict(self):
        return asdict(self)


def _kb_block(docs: list[Document]) -> str:
    parts = [f'<document name="{d.name}">\n{d.text}\n</document>' for d in docs]
    return "<knowledge_base>\n" + "\n\n".join(parts) + "\n</knowledge_base>"


def answer_limit(q: Question):
    """(number, "characters" or "words") if the question or its columns state a length limit, else None."""
    for text in [q.question, *q.context.values(), *q.context.keys()]:
        m = LIMIT_RE.search(str(text))
        if m and LIMIT_CUE.search(str(text)):
            unit = "words" if m.group(2).lower().startswith("word") else "characters"
            return int(m.group(1).replace(",", "")), unit
    for key, value in q.context.items():  # a column such as "Character limit" holding a number
        k, v = key.lower(), str(value).replace(",", "").strip()
        if v.isdigit() and LIMIT_CUE.search(k) and ("word" in k or "char" in k):
            return int(v), "words" if "word" in k else "characters"
    return None


def _length(text: str, unit: str) -> int:
    return len(text.split()) if unit == "words" else len(text)


def _check_limit(a: "Answer", q: Question) -> None:
    """Notes, without changing the status, when an answer runs over the question's limit."""
    lim = answer_limit(q)
    if lim and a.answer:
        n, unit = lim
        used = _length(a.answer, unit)
        if used > n:
            a.reason = f"{a.reason} Over the {n:,}-{unit[:-1]} limit ({used:,} {unit}); trim before sending.".strip()


def _question_block(tab: str, questions: list[Question]) -> str:
    lines = [f"RFP tab: {tab}", "Answer every question below. Return one entry per qid.", ""]
    for q in questions:
        lines.append(f"qid: {q.qid}")
        if q.section:
            lines.append(f"section: {q.section}")
        lines.append(f"question: {q.question}")
        for k, v in q.context.items():
            lines.append(f"{k}: {v}")
        lim = answer_limit(q)
        if lim:
            lines.append(f"limit: {lim[0]} {lim[1]}")
        lines.append("")
    return "\n".join(lines)


def _norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-").replace("**", "").replace("|", " ")
    return re.sub(r"\s+", " ", s).strip(" .")


def _verify(raw: dict, q: Question, docs_by_name: dict[str, str]) -> Answer:
    """Checks each citation against its source and downgrades confidence if needed."""
    confidence = raw.get("confidence") if raw.get("confidence") in CONFIDENCE_LEVELS else "review"
    reason = raw.get("reason", "").strip()
    citations = []
    for c in raw.get("citations") or []:
        src_text = docs_by_name.get(c.get("source", ""))
        ok = bool(src_text) and _norm(c.get("quote", "")) in src_text
        citations.append({"source": c.get("source", ""), "quote": c.get("quote", ""), "verified": ok})

    final = confidence
    notes = []
    if confidence != "none":
        if not citations:
            final, notes = "review", ["No citation provided."]
        elif not all(c["verified"] for c in citations):
            final = "review"
            notes.append("A citation could not be found in its source document.")
    if confidence == "none" and raw.get("answer", "").strip():
        final, notes = "review", ["Marked as not in the knowledge base but an answer was drafted."]
    if notes:
        reason = (reason + " " + " ".join(notes)).strip()

    return Answer(qid=q.qid, tab=q.tab, question=q.question, answer=raw.get("answer", "").strip(),
                  confidence=final, reason=reason, citations=citations, model_confidence=confidence)


def _answer_tab(client, model, system, tab, questions, docs_by_name) -> list[Answer]:
    result = call_tool(client, model=model, system=system, tool=ANSWER_TOOL,
                       messages=[{"role": "user", "content": _question_block(tab, questions)}])
    raw_by_qid = {a.get("qid"): a for a in result.get("answers", [])}
    results = []
    for q in questions:
        raw = raw_by_qid.get(q.qid)
        if raw is None:
            results.append(Answer(qid=q.qid, tab=q.tab, question=q.question, answer="", confidence="review",
                                  reason="The model returned no answer for this question.", model_confidence=""))
        else:
            results.append(_verify(raw, q, docs_by_name))
    return results


def _failed_tab(tab: str, questions: list[Question], err: Exception) -> list[Answer]:
    """Blank answers for a tab whose drafting call failed. The rows stay empty, so drafting again retries them."""
    msg = str(err).splitlines()[0][:200] if str(err) else type(err).__name__
    return [Answer(qid=q.qid, tab=tab, question=q.question, answer="", confidence="review",
                   reason=f"This tab couldn't be drafted ({msg}). Draft again to retry these rows.", error=msg)
            for q in questions]


def find_matches(client, questions: list[Question], model: str = MATCH_MODEL) -> list[list[str]]:
    """Groups of qids, from different tabs, that ask the same thing. Returns [] if the check fails."""
    if len({q.tab for q in questions}) < 2:
        return []
    lines = []
    for q in questions:
        extra = "; ".join(f"{k}: {v}" for k, v in q.context.items())
        lines.append(f"qid: {q.qid} | tab: {q.tab} | question: {q.question}" + (f" | {extra}" if extra else ""))
    try:
        result = call_tool(client, model=model, system=MATCH_RULES, tool=MATCH_TOOL,
                           messages=[{"role": "user", "content": "\n".join(lines)}])
    except Exception:
        return []
    tab_of = {q.qid: q.tab for q in questions}
    groups, seen = [], set()
    for g in result.get("groups") or []:
        g = [qid for qid in dict.fromkeys(g) if qid in tab_of and qid not in seen]
        if len(g) > 1 and len({tab_of[qid] for qid in g}) > 1:
            groups.append(g)
            seen.update(g)
    return groups


def make_consistent(answers: list[Answer], groups: list[list[str]]) -> None:
    """Gives every question in a group the same answer, so the RFP never contradicts itself.

    The text comes from the most confident draft. If the drafts disagreed on confidence, every copy is
    flagged for review and keeps the cautious draft's reason, since it may have spotted a conflict or gap.
    """
    rank = {"high": 0, "review": 1, "none": 2}
    by_qid = {a.qid: a for a in answers}
    for g in groups:
        members = [by_qid[q] for q in g if q in by_qid and not by_qid[q].error]
        if len(members) < 2:
            continue
        canon = min(members, key=lambda a: (rank.get(a.confidence, 1), not a.answer))
        cautious = max(members, key=lambda a: rank.get(a.confidence, 1))
        agree = len({a.confidence for a in members}) == 1
        confidence = canon.confidence if agree else "review"
        reason = canon.reason
        if not agree:
            reason += (" Another tab's draft found nothing in the knowledge base for this question, so please check it."
                       if cautious.confidence == "none" else f" Another tab's draft flagged: {cautious.reason}")
        for a in members:
            others = [f"{o.qid} ({o.tab})" for o in members if o is not a]
            a.answer, a.citations = canon.answer, [dict(c) for c in canon.citations]
            a.confidence = confidence
            a.reason = f"Same question as {', '.join(others)}; answered the same way. {reason}".strip()


def answer_rfp(questions: list[Question], docs: list[Document], model: str = DEFAULT_MODEL,
               api_key: str | None = None, max_workers: int = 4, on_tab_done=None,
               match_questions: bool = True) -> list[Answer]:
    """Answers every question. Calls on_tab_done(tab_name) as each tab finishes, for progress bars.

    Tabs are drafted in parallel; a tab whose call fails comes back as blank rows flagged for review
    (Answer.error set) while the rest finish. Questions asked on more than one tab get one answer.
    """
    if kb_size(docs) > KB_MAX_CHARS:
        raise ValueError(f"The knowledge base is about {kb_pages(kb_size(docs))} pages; the limit is about "
                         f"{kb_pages(KB_MAX_CHARS)}. Choose fewer or smaller files.")
    client = anthropic.Anthropic(api_key=api_key, max_retries=4)
    system = [
        {"type": "text", "text": RULES},
        {"type": "text", "text": _kb_block(docs), "cache_control": {"type": "ephemeral"}},
    ]
    docs_by_name = {d.name: _norm(d.text) for d in docs}

    tabs: dict[str, list[Question]] = {}
    for q in questions:
        tabs.setdefault(q.tab, []).append(q)

    by_tab = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        matches = pool.submit(find_matches, client, questions) if match_questions else None
        futures = {pool.submit(_answer_tab, client, model, system, t, qs, docs_by_name): t for t, qs in tabs.items()}
        for f in futures:
            t = futures[f]
            try:
                by_tab[t] = f.result()
            except Exception as e:  # one failed tab shouldn't sink the others
                by_tab[t] = _failed_tab(t, tabs[t], e)
            if on_tab_done:
                on_tab_done(t)
        groups = matches.result() if matches else []
    answers = [a for t in tabs for a in by_tab[t]]
    make_consistent(answers, groups)
    q_by_id = {q.qid: q for q in questions}
    for a in answers:  # after matching, since a shared answer must fit each question's own limit
        _check_limit(a, q_by_id[a.qid])
    return answers
