"""Finds the questions in a multi-tab RFP, from an .xlsx file or a Google Sheet.

Tabs differ in layout, so for each tab we look for a header row that has a
question-like column and a response-like column. Tabs without one (cover
pages, instructions) are skipped. Rows without an ID are treated as section
dividers. Rows whose response cell already has text are left for the team:
the agent doesn't overwrite answers someone already wrote.

Both sources are turned into the same thing, a list of (tab name, cell grid),
so the logic below doesn't care where the RFP came from.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from openpyxl import load_workbook

HEADER_SCAN_ROWS = 15
QUESTION_RE = re.compile(r"^(question|requirement|question text|item|description)s?$", re.I)
RESPONSE_RE = re.compile(r"^(vendor |supplier |your )?(response|answer)s?$", re.I)
# The agent's own columns, added to the right of each tab's table; reused on later runs
SOURCE_HEADERS = ("Source", "Source section")
ID_RE = re.compile(r"^(id|#|no\.?|req\.? ?#|question id|ref\.?|item #|number)$", re.I)


@dataclass
class Question:
    tab: str
    row: int                 # 1-based row in the tab
    qid: str
    question: str
    response_col: int        # 1-based column in the tab
    section: str = ""
    context: dict = field(default_factory=dict)  # other columns, e.g. Answer Type, Agency Notes
    existing_response: str = ""                  # text already in the response cell
    header_row: int = 0                          # 1-based row of the tab's header
    source_col: int = 0                          # 1-based column for "Source"; "Source section" is the next one


@dataclass
class ParsedRFP:
    questions: list[Question]      # every question found, including ones already answered
    skipped_tabs: list[str]

    @property
    def to_answer(self) -> list[Question]:
        return [q for q in self.questions if not q.existing_response]

    @property
    def already_answered(self) -> list[Question]:
        return [q for q in self.questions if q.existing_response]


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def _cell(grid, r, c):
    """1-based lookup that tolerates ragged rows."""
    if r - 1 >= len(grid):
        return None
    row = grid[r - 1]
    return row[c - 1] if c - 1 < len(row) else None


def _find_header(grid):
    width = max((len(r) for r in grid), default=0)
    for r in range(1, min(len(grid), HEADER_SCAN_ROWS) + 1):
        labels = {c: _clean(_cell(grid, r, c)) for c in range(1, width + 1)}
        q_col = next((c for c, v in labels.items() if QUESTION_RE.match(v)), None)
        a_col = next((c for c, v in labels.items() if RESPONSE_RE.match(v)), None)
        if q_col and a_col:
            id_col = next((c for c, v in labels.items() if ID_RE.match(v)), None)
            return r, q_col, a_col, id_col, labels
    return None


def parse_grids(tabs: list[tuple[str, list[list]]]) -> ParsedRFP:
    questions, skipped = [], []
    for title, grid in tabs:
        header = _find_header(grid)
        if not header:
            skipped.append(title)
            continue
        h_row, q_col, a_col, id_col, labels = header
        ours = {c for c, v in labels.items() if v in SOURCE_HEADERS}
        existing = next((c for c, v in labels.items() if v == SOURCE_HEADERS[0]), None)
        width = max((len(r) for r in grid), default=0)
        while width and not any(_clean(_cell(grid, r, width)) for r in range(1, len(grid) + 1)):
            width -= 1  # ignore empty trailing columns
        source_col = existing or width + 1
        other_cols = {c: v for c, v in labels.items() if c not in (q_col, a_col, id_col) and v and c not in ours}
        section = ""
        for r in range(h_row + 1, len(grid) + 1):
            text = _clean(_cell(grid, r, q_col))
            if not text:
                continue
            qid = _clean(_cell(grid, r, id_col)) if id_col else ""
            if id_col and not qid:
                section = text  # a divider row such as "Identity"
                continue
            context = {name: _clean(_cell(grid, r, c)) for c, name in other_cols.items() if _clean(_cell(grid, r, c))}
            questions.append(Question(
                tab=title, row=r, qid=qid or f"{title}!{r}", question=text, response_col=a_col,
                section=section, context=context, existing_response=_clean(_cell(grid, r, a_col)),
                header_row=h_row, source_col=source_col,
            ))
    return ParsedRFP(questions=questions, skipped_tabs=skipped)


def parse_rfp(data: bytes) -> ParsedRFP:
    """Parses an .xlsx file."""
    wb = load_workbook(io.BytesIO(data), data_only=True)
    tabs = [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    return parse_grids(tabs)
