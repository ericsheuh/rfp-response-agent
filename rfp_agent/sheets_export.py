"""Creates a Google Sheet in the signed-in user's Drive and writes the working copy into it.

The app signs in as the user with the narrow drive.file permission (see
google_auth.py), so it can create sheets in their Drive and edit only the
sheets it created.

The working copy .xlsx (built by writer.py) is the single source of truth:
this module translates it cell by cell into Sheets API requests, so the Google
Sheet and the .xlsx download always match.
"""
from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime

from openpyxl import load_workbook

from .workflow import STATUSES
from .writer import STATUS_FILLS, TRACKER
from .rfp_parser import SOURCE_HEADERS
from .sources import format_sources
from .writer import source_values


class SheetsError(Exception):
    """An error with a message that can be shown to the user as is."""


def _api_message(e) -> str:
    text = str(e)
    if "has not been used" in text or "is disabled" in text or "SERVICE_DISABLED" in text:
        api = "Google Drive API" if "drive" in text.lower() else "Google Sheets API"
        return f"The {api} is turned off for this Google Cloud project. Turn it on in Google Cloud Console."
    if "invalid_grant" in text or "UNAUTHENTICATED" in text or "401" in text:
        return "Your Google sign-in expired. Sign out and sign in again."
    if "PERMISSION_DENIED" in text or "403" in text:
        return "Google refused access. Sign out, sign in again, and allow access to Google Drive when asked."
    return f"Google Sheets error: {text[:300]}"


def create_sheet(creds, title: str, working_copy_xlsx: bytes) -> str:
    """Creates a new sheet in the user's Drive, fills it, and returns its URL."""
    import gspread
    try:
        gc = gspread.authorize(creds)
        spreadsheet = gc.create(title)
        return write_to_sheet(spreadsheet, working_copy_xlsx)
    except gspread.exceptions.APIError as e:
        raise SheetsError(_api_message(e))
    except Exception as e:
        if "RefreshError" in type(e).__name__:
            raise SheetsError("Your Google sign-in expired. Sign out and sign in again.")
        raise


# ------------------------------------------------------------------ xlsx -> Sheets requests
def _color(rgb: str | None):
    if not rgb or not isinstance(rgb, str) or len(rgb) < 6:
        return None
    h = rgb[-6:]
    return {"red": int(h[0:2], 16) / 255, "green": int(h[2:4], 16) / 255, "blue": int(h[4:6], 16) / 255}


def _cell_data(cell, allow_formula: bool) -> dict:
    data: dict = {}
    v = cell.value
    if v is not None:
        if isinstance(v, bool):
            data["userEnteredValue"] = {"boolValue": v}
        elif isinstance(v, (int, float)):
            data["userEnteredValue"] = {"numberValue": v}
        elif isinstance(v, (date, datetime)):
            data["userEnteredValue"] = {"stringValue": v.isoformat()[:10]}
        elif allow_formula and isinstance(v, str) and v.startswith("="):
            data["userEnteredValue"] = {"formulaValue": v}
        else:
            data["userEnteredValue"] = {"stringValue": str(v)}

    fmt: dict = {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}
    text_fmt = {}
    if cell.font is not None:
        if cell.font.bold:
            text_fmt["bold"] = True
        if cell.font.sz and cell.font.sz != 11:
            text_fmt["fontSize"] = int(cell.font.sz)
        font_rgb = cell.font.color.rgb if cell.font.color is not None and cell.font.color.type == "rgb" else None
        if font_rgb and font_rgb[-6:].upper() != "000000":
            text_fmt["foregroundColor"] = _color(font_rgb)
        if cell.font.underline:
            text_fmt["underline"] = True
    if text_fmt:
        fmt["textFormat"] = text_fmt
    if cell.fill is not None and cell.fill.fill_type == "solid":
        bg = _color(cell.fill.fgColor.rgb if cell.fill.fgColor.type == "rgb" else None)
        if bg:
            fmt["backgroundColor"] = bg
    data["userEnteredFormat"] = fmt
    if cell.comment is not None:
        data["note"] = cell.comment.text
    if cell.hyperlink is not None and cell.hyperlink.location and v is not None:
        data["_link"] = cell.hyperlink.location  # resolved to a HYPERLINK formula once tab ids are known
    return data


def _sheet_spec(ws) -> dict:
    is_tracker = ws.title == TRACKER
    max_row, max_col = max(ws.max_row, 1), max(ws.max_column, 1)
    rows = []
    for r in range(1, max_row + 1):
        rows.append({"values": [_cell_data(ws.cell(row=r, column=c), allow_formula=is_tracker)
                                for c in range(1, max_col + 1)]})
    widths = []
    for c in range(1, max_col + 1):
        letter = ws.cell(row=1, column=c).column_letter
        dim = ws.column_dimensions.get(letter)
        if dim is not None and dim.width:
            widths.append((c - 1, int(dim.width * 7)))
    frozen = 0
    if ws.freeze_panes:
        frozen = int(re.sub(r"\D", "", ws.freeze_panes) or 1) - 1
    status_range = None
    for dv in ws.data_validations.dataValidation:
        for rng in dv.sqref.ranges:
            status_range = (rng.min_row - 1, rng.max_row, rng.min_col - 1, rng.max_col)
    if is_tracker:  # the two notes at the top run across the row instead of wrapping in column A
        for r in rows[:2]:
            if r["values"]:
                r["values"][0]["userEnteredFormat"]["wrapStrategy"] = "OVERFLOW_CELL"
    return {"title": ws.title, "rows": rows, "n_rows": max_row, "n_cols": max_col,
            "widths": widths, "frozen": frozen, "status_range": status_range}


def build_specs(working_copy_xlsx: bytes) -> list[dict]:
    wb = load_workbook(io.BytesIO(working_copy_xlsx))
    return [_sheet_spec(ws) for ws in wb.worksheets]


def _parse_location(location: str):
    """'Tab name'!C5 -> ("Tab name", "C5")."""
    tab, _, ref = location.rpartition("!")
    if tab.startswith("'") and tab.endswith("'"):
        tab = tab[1:-1].replace("''", "'")
    return tab, ref


def _resolve_links(rows: list, tab_ids: dict) -> list:
    """Turns in-workbook links into Google Sheets HYPERLINK formulas that jump to the cell."""
    out = []
    for row in rows:
        values = []
        for cell in row["values"]:
            cell = dict(cell)
            location = cell.pop("_link", None)
            if location:
                tab, ref = _parse_location(location)
                text = (cell.get("userEnteredValue") or {}).get("stringValue")
                if tab in tab_ids and text is not None:
                    label = text.replace('"', '""')
                    cell["userEnteredValue"] = {
                        "formulaValue": f'=HYPERLINK("#gid={tab_ids[tab]}&range={ref}","{label}")'}
            values.append(cell)
        out.append({"values": values})
    return out


def _content_requests(spec: dict, sheet_id: int, tab_ids: dict | None = None) -> list[dict]:
    reqs = [{
        "updateCells": {
            "start": {"sheetId": sheet_id, "rowIndex": 0, "columnIndex": 0},
            "rows": _resolve_links(spec["rows"], tab_ids or {}),
            "fields": "userEnteredValue,userEnteredFormat,note",
        }
    }]
    for col, px in spec["widths"]:
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": px}, "fields": "pixelSize"}})
    if spec["frozen"]:
        reqs.append({"updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": spec["frozen"]}},
            "fields": "gridProperties.frozenRowCount"}})
    if spec["status_range"]:
        r0, r1, c0, c1 = spec["status_range"]
        grid = {"sheetId": sheet_id, "startRowIndex": r0, "endRowIndex": r1,
                "startColumnIndex": c0, "endColumnIndex": c1}
        reqs.append({"setDataValidation": {"range": grid, "rule": {
            "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": s} for s in STATUSES]},
            "strict": True, "showCustomUi": True}}})
        for i, status in enumerate(STATUSES):
            reqs.append({"addConditionalFormatRule": {"index": i, "rule": {
                "ranges": [grid],
                "booleanRule": {"condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": status}]},
                                "format": {"backgroundColor": _color(STATUS_FILLS[status].fgColor.rgb)}}}}})
    return reqs


# ------------------------------------------------------------------ write
def write_to_sheet(spreadsheet, working_copy_xlsx: bytes) -> str:
    """Replaces every tab in the spreadsheet with the working copy. Returns the sheet URL."""
    specs = build_specs(working_copy_xlsx)
    existing = spreadsheet.worksheets()
    tmp_title = f"_rfp_agent_{uuid.uuid4().hex[:6]}"

    # A spreadsheet must always keep one tab, so park a temporary tab, clear the rest,
    # add the new tabs, fill them, then drop the temporary tab.
    resp = spreadsheet.batch_update({"requests": [{"addSheet": {"properties": {"title": tmp_title}}}]})
    tmp_id = resp["replies"][0]["addSheet"]["properties"]["sheetId"]
    if existing:
        spreadsheet.batch_update({"requests": [{"deleteSheet": {"sheetId": ws.id}} for ws in existing]})

    resp = spreadsheet.batch_update({"requests": [
        {"addSheet": {"properties": {"title": s["title"], "index": i, "gridProperties": {
            "rowCount": max(s["n_rows"] + 20, 100), "columnCount": max(s["n_cols"], 10)}}}}
        for i, s in enumerate(specs)
    ]})
    ids = [r["addSheet"]["properties"]["sheetId"] for r in resp["replies"]]

    tab_ids = {s["title"]: sid for s, sid in zip(specs, ids)}
    content = []
    for spec, sid in zip(specs, ids):
        content += _content_requests(spec, sid, tab_ids)
    content.append({"deleteSheet": {"sheetId": tmp_id}})
    spreadsheet.batch_update({"requests": content})
    return spreadsheet.url


# ------------------------------------------------------------------ the user's own sheet
def _gspread_call(fn):
    import gspread
    try:
        return fn()
    except gspread.exceptions.SpreadsheetNotFound:
        raise SheetsError("The agent doesn't have access to that sheet yet. Click Confirm access in Google "
                          "and select the sheet.")
    except gspread.exceptions.APIError as e:
        text = str(e)
        if "404" in text or "NOT_FOUND" in text or "not found" in text.lower():
            raise SheetsError("The agent doesn't have access to that sheet yet. Click Confirm access in Google "
                              "and select the sheet.")
        raise SheetsError(_api_message(e))
    except Exception as e:
        if "RefreshError" in type(e).__name__:
            raise SheetsError("Your Google sign-in expired. Sign out and sign in again.")
        raise


def read_sheet(creds, file_id: str) -> dict:
    """Reads every tab of a sheet the user gave the app access to.

    Returns {"title", "url", "tabs": [(tab name, rows)], "sheet_ids": {tab name: sheet id}}.
    """
    import gspread

    def _read():
        sh = gspread.authorize(creds).open_by_key(file_id)
        tabs, ids = [], {}
        for ws in sh.worksheets():
            if ws.title == TRACKER:  # our own tab from an earlier run
                continue
            tabs.append((ws.title, ws.get_all_values()))
            ids[ws.title] = ws.id
        return {"title": sh.title, "url": sh.url, "tabs": tabs, "sheet_ids": ids}

    return _gspread_call(_read)


def _source_column_requests(sh, sheet_ids: dict, questions, by_qid) -> list:
    """Source and Source section columns to the right of each tab's table, headed like its Response column."""
    reqs, tabs = [], {}
    col_counts = {ws.id: ws.col_count for ws in sh.worksheets()}
    for q in questions:
        a = by_qid.get(q.qid)
        if a is None or q.tab not in sheet_ids or not q.source_col:
            continue
        sid = sheet_ids[q.tab]
        if q.tab not in tabs:
            tabs[q.tab] = q
            c0 = q.source_col - 1
            missing = c0 + 2 - col_counts.get(sid, 26)
            if missing > 0:
                reqs.append({"appendDimension": {"sheetId": sid, "dimension": "COLUMNS", "length": missing}})
            hdr = {"sheetId": sid, "startRowIndex": q.header_row - 1, "endRowIndex": q.header_row}
            reqs.append({"copyPaste": {
                "source": {**hdr, "startColumnIndex": q.response_col - 1, "endColumnIndex": q.response_col},
                "destination": {**hdr, "startColumnIndex": c0, "endColumnIndex": c0 + 2},
                "pasteType": "PASTE_FORMAT"}})
            reqs.append({"updateCells": {
                "start": {"sheetId": sid, "rowIndex": q.header_row - 1, "columnIndex": c0},
                "rows": [{"values": [{"userEnteredValue": {"stringValue": t}} for t in SOURCE_HEADERS]}],
                "fields": "userEnteredValue"}})
            for i, px in enumerate((240, 280)):
                reqs.append({"updateDimensionProperties": {
                    "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": c0 + i, "endIndex": c0 + i + 1},
                    "properties": {"pixelSize": px}, "fields": "pixelSize"}})
        reqs.append({"updateCells": {
            "start": {"sheetId": sid, "rowIndex": q.row - 1, "columnIndex": q.source_col - 1},
            "rows": [{"values": [{"userEnteredValue": {"stringValue": v},
                                  "userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}}
                                 for v in source_values(a)]}],
            "fields": "userEnteredValue,userEnteredFormat.wrapStrategy,userEnteredFormat.verticalAlignment"}})
    return reqs


def fill_in_place(creds, file_id: str, sheet_ids: dict, questions, answers, statuses: dict,
                  tracker_xlsx: bytes) -> str:
    """Writes answers into the user's own response cells and adds a Review Tracker tab.

    Only the response cell's value, background colour, wrapping and note change, and Source and
    Source section columns are added to the right of each tab's table; the rest of the user's
    formatting and every other cell stay as they were.
    """
    import gspread

    by_qid = {a.qid: a for a in answers}

    def _fill():
        sh = gspread.authorize(creds).open_by_key(file_id)
        old = [ws.id for ws in sh.worksheets() if ws.title == TRACKER]
        reqs = [{"deleteSheet": {"sheetId": i}} for i in old]
        spec = build_specs(tracker_xlsx)[0]
        reqs.append({"addSheet": {"properties": {"title": TRACKER, "index": 0, "gridProperties": {
            "rowCount": max(spec["n_rows"] + 20, 100), "columnCount": max(spec["n_cols"], 10)}}}})
        resp = sh.batch_update({"requests": reqs})
        tracker_id = resp["replies"][-1]["addSheet"]["properties"]["sheetId"]

        content = _content_requests(spec, tracker_id, sheet_ids)
        content += _source_column_requests(sh, sheet_ids, questions, by_qid)
        for q in questions:
            a = by_qid.get(q.qid)
            if a is None or q.tab not in sheet_ids:
                continue
            status = statuses.get(q.qid)
            sources = format_sources(a)
            cell = {
                "userEnteredFormat": {"backgroundColor": _color(STATUS_FILLS[status].fgColor.rgb),
                                      "wrapStrategy": "WRAP"},
                "note": f"Status: {status}\nAgent note: {a.reason}\nSources:\n{sources}",
            }
            fields = "userEnteredFormat.backgroundColor,userEnteredFormat.wrapStrategy,note"
            if a.answer:
                cell["userEnteredValue"] = {"stringValue": a.answer}
                fields = "userEnteredValue," + fields
            content.append({"updateCells": {
                "start": {"sheetId": sheet_ids[q.tab], "rowIndex": q.row - 1, "columnIndex": q.response_col - 1},
                "rows": [{"values": [cell]}], "fields": fields}})
        sh.batch_update({"requests": content})
        return sh.url

    return _gspread_call(_fill)
