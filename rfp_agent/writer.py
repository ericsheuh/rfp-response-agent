"""Builds the two output files from the original RFP workbook.

- Working copy: for the internal team (upload to Google Sheets). Answers are
  shaded by status, each response cell carries a note with the agent's reason
  and sources, and a Review Tracker tab at the front lists every question with
  its owner and a Status dropdown.
- Client copy: what goes to the agency. Same layout as the RFP they sent, with
  final answers only. No tracker, no shading, no internal notes.
"""
from __future__ import annotations

import io

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from .workflow import APPROVED, DRAFT, NEEDS_INPUT, OPEN, STATUSES
from copy import copy

from .rfp_parser import SOURCE_HEADERS
from .sources import format_sources, source_documents, source_sections

STATUS_FILLS = {
    OPEN: PatternFill("solid", fgColor="F8CBAD"),         # light red
    NEEDS_INPUT: PatternFill("solid", fgColor="FFE699"),  # amber
    DRAFT: PatternFill("solid", fgColor="DDEBF7"),        # light blue
    APPROVED: PatternFill("solid", fgColor="C6EFCE"),     # green
}
HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
WRAP = Alignment(wrap_text=True, vertical="top")
TRACKER = "Review Tracker"


def _final_text(a, edits):
    return (edits or {}).get(a.qid, a.answer) or None


def _sources(a):
    return format_sources(a)


NO_SOURCE = "None in the knowledge base"


def source_values(a) -> tuple[str, str]:
    """Values for a question's Source and Source section cells."""
    return (source_documents(a) or NO_SOURCE, source_sections(a)) if a.citations else (NO_SOURCE, "")


def _add_source_columns(wb, questions, by_qid):
    """Adds Source and Source section columns to the right of each tab's table, styled like its header."""
    done_tabs = set()
    for q in questions:
        a = by_qid.get(q.qid)
        if not a or not q.source_col:
            continue
        ws = wb[q.tab]
        if q.tab not in done_tabs:
            done_tabs.add(q.tab)
            like = ws.cell(row=q.header_row, column=q.response_col)
            for i, title in enumerate(SOURCE_HEADERS):
                h = ws.cell(row=q.header_row, column=q.source_col + i, value=title)
                if like.has_style:
                    h._style = copy(like._style)
                letter = h.column_letter
                ws.column_dimensions[letter].width = 34 if i == 0 else 40
        for i, value in enumerate(source_values(a)):
            c = ws.cell(row=q.row, column=q.source_col + i, value=value or None)
            c.alignment = WRAP


def write_working_copy(rfp_bytes: bytes, questions, answers, statuses: dict, owners: dict,
                       edits: dict | None = None) -> bytes:
    wb = load_workbook(io.BytesIO(rfp_bytes))
    by_qid = {a.qid: a for a in answers}

    for q in questions:
        a = by_qid.get(q.qid)
        if not a:
            continue
        status = statuses.get(q.qid, NEEDS_INPUT)
        cell = wb[q.tab].cell(row=q.row, column=q.response_col)
        cell.value = _final_text(a, edits)
        cell.fill = STATUS_FILLS[status]
        cell.alignment = WRAP
        cell.comment = Comment(f"Status: {status}\nAgent note: {a.reason}\nSources:\n{_sources(a)}",
                               "RFP Agent", width=420, height=240)

    _add_source_columns(wb, questions, by_qid)
    add_tracker(wb, questions, answers, statuses, owners)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def write_client_copy(rfp_bytes: bytes, questions, answers, edits: dict | None = None) -> bytes:
    wb = load_workbook(io.BytesIO(rfp_bytes))
    by_qid = {a.qid: a for a in answers}
    for q in questions:
        a = by_qid.get(q.qid)
        if a:
            cell = wb[q.tab].cell(row=q.row, column=q.response_col)
            cell.value = _final_text(a, edits)
            cell.alignment = WRAP
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


LINK_FONT = Font(color="0563C1", underline="single")


def cell_location(tab: str, row: int, col: int) -> str:
    """An in-workbook link target such as 'Company Overview'!C5."""
    return "'" + tab.replace("'", "''") + f"'!{get_column_letter(col)}{row}"


def add_tracker(wb, questions, answers, statuses: dict, owners: dict):
    """Adds the Review Tracker tab at the front of a workbook."""
    by_qid = {a.qid: a for a in answers}
    ws = wb.create_sheet(TRACKER, 0)
    n = len(questions)
    first, last = 5, 4 + n
    ws["A1"] = ("Review Tracker — internal only. Delete this tab, and the Source and Source section columns on each "
                "tab, before sending the RFP to the client.")
    ws["A1"].font = Font(bold=True)
    ws["A2"] = f'=COUNTIF(E{first}:E{last},"{APPROVED}")&" of {n} rows approved"'
    ws["A2"].font = Font(bold=True, size=12)
    headers = ["Tab", "ID", "Question", "Owner", "Status", "Agent note", "Source", "Source section", "Approved by",
               "Comments"]
    ws.append([])
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        h = ws.cell(row=4, column=c)
        h.fill, h.font, h.alignment = HEADER_FILL, Font(bold=True, color="FFFFFF"), WRAP

    tab_order = {}
    for q in questions:
        tab_order.setdefault(q.tab, len(tab_order))
    ordered = sorted(questions, key=lambda q: (tab_order[q.tab], STATUSES.index(statuses.get(q.qid, NEEDS_INPUT))))
    for q in ordered:
        a = by_qid.get(q.qid)
        ws.append([q.tab, q.qid, q.question, owners.get(q.tab, "Unassigned"),
                   statuses.get(q.qid, NEEDS_INPUT), a.reason if a else "",
                   *(source_values(a) if a else ("", "")), None, None])
        # The ID jumps straight to the question's response cell on its own tab
        id_cell = ws.cell(row=ws.max_row, column=2)
        id_cell.hyperlink = Hyperlink(ref=id_cell.coordinate, location=cell_location(q.tab, q.row, q.response_col))
        id_cell.font = LINK_FONT
    for row in ws.iter_rows(min_row=first, max_row=last):
        for cell in row:
            cell.alignment = WRAP

    dv = DataValidation(type="list", formula1='"' + ",".join(STATUSES) + '"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add(f"E{first}:E{last}")
    for status, fill in STATUS_FILLS.items():
        ws.conditional_formatting.add(f"E{first}:E{last}",
                                      CellIsRule(operator="equal", formula=[f'"{status}"'], fill=fill))
    for col, w in zip("ABCDEFGHIJ", (22, 8, 50, 16, 15, 50, 34, 40, 14, 30)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A5"



def tracker_workbook(questions, answers, statuses: dict, owners: dict) -> bytes:
    """A workbook holding only the Review Tracker tab (used when filling a Google Sheet in place)."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    add_tracker(wb, questions, answers, statuses, owners)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
