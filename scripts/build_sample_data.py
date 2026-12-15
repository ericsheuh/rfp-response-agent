"""Builds the synthetic sample data: the agency RFP workbook, the non-markdown
knowledge base files, and the answer key used for evaluation.

Run from the project root:  python scripts/build_sample_data.py
All companies, people and figures are fictional.
"""
import csv
from pathlib import Path

import docx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from rfp_questions import TABS

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "data" / "kb"
RFP = ROOT / "data" / "rfp"
EVAL = ROOT / "data" / "eval"

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
HEADER_FONT = Font(bold=True, color="FFFFFF")
SECTION_FILL = PatternFill("solid", fgColor="D9E1F2")
WRAP = Alignment(wrap_text=True, vertical="top")


def style_header(ws, row, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill, cell.font, cell.alignment = HEADER_FILL, HEADER_FONT, WRAP


def questions(tab):
    return [q for q in TABS[tab] if "qid" in q]


# ---------------------------------------------------------------- KB: MSA (.docx)
def build_msa():
    d = docx.Document()
    d.add_heading("Company X Master Services Agreement — Template", 0)
    d.add_paragraph("Template version 2023.2 — approved by Legal, March 2023")
    sections = [
        ("1. Services", "Company X will provide the Client with access to the X Platform platform and related services described in each Order Form."),
        ("2. Term", "This Agreement begins on the Effective Date and continues for an initial term of 12 months, renewing automatically for successive 12-month terms unless either party gives notice under Section 7."),
        ("3. Minimum Commitment", "The Client agrees to a minimum annual commitment of $300,000 in media spend through the platform. If actual spend is below the minimum, Company X may invoice the platform fee on the shortfall."),
        ("4. Fees", "Platform fees are set out in the applicable Order Form."),
        ("5. Payment Terms", "Invoices are payable within 45 days of the invoice date (net 45). Late amounts accrue interest at 1% per month."),
        ("6. Confidentiality", "Each party will protect the other's confidential information with at least reasonable care and use it only to perform this Agreement."),
        ("7. Termination", "Either party may terminate this Agreement for convenience with 90 days' written notice."),
        ("8. Data Protection", "Each party will comply with applicable data protection laws. Company X processes Client personal data only on the Client's documented instructions."),
    ]
    for head, body in sections:
        d.add_heading(head, level=2)
        d.add_paragraph(body)
    d.save(KB / "07_Master_Services_Agreement_Template_2023.docx")


# ---------------------------------------------------------- KB: past answers (.xlsx)
def build_past_answers():
    wb = Workbook()
    ws = wb.active
    ws.title = "Past Answers"
    ws.append(["Source RFP", "Date", "Question", "Approved Answer"])
    style_header(ws, 1, 4)
    rows = [
        ("Regional agency RFP", "2025-04-18", "How many employees does your company have?",
         "Company X has 160 full-time employees across New York, Chicago and Los Angeles."),
        ("Regional agency RFP", "2025-04-18", "How many active clients do you have?",
         "Approximately 110 agencies, trading desks and brands."),
        ("Regional agency RFP", "2025-04-18", "Do you own media or a supply-side platform?",
         "No. Company X is buy-side only and does not own media, publisher inventory or an SSP."),
        ("Regional agency RFP", "2025-04-18", "Which channels can be bought?",
         "Display, online video, CTV, audio and native."),
        ("Regional agency RFP", "2025-04-18", "Do you have a SOC 2 report?",
         "Yes. Our SOC 2 Type II report covers calendar year 2024 and is available under NDA."),
        ("Regional agency RFP", "2025-04-18", "Do you offer rebates?",
         "No. Company X does not pay rebates or volume incentives to agencies or holding companies."),
        ("Regional agency RFP", "2025-04-18", "Describe your supply path optimization.",
         "PathScore ranks every path to the same impression on fees, win rate and quality, in automatic or advisory mode."),
        ("Regional agency RFP", "2025-04-18", "What are your support hours?",
         "8am to 8pm Eastern, Monday to Friday, with a 24/7 line for critical issues."),
    ]
    for r in rows:
        ws.append(r)
    for col, w in zip("ABCD", (22, 12, 50, 80)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = WRAP
    wb.save(KB / "09_Past_RFP_Answers_2025.xlsx")


# ------------------------------------------------------------- the agency RFP
def build_rfp():
    wb = Workbook()

    # Instructions tab: not a question tab. The parser must skip it.
    ws = wb.active
    ws.title = "Instructions"
    lines = [
        "Agency A — 2027 Programmatic Partner Review: Request for Proposal",
        "",
        "Issued: January 12, 2027    Responses due: February 6, 2027, 5pm ET",
        "Contact: partnerships@agency-a.example",
        "",
        "Instructions",
        "1. Answer every question in the response column of each tab. Do not change question wording or order.",
        "2. If a question does not apply, write 'Not applicable' and explain briefly.",
        "3. Do not attach marketing collateral in place of answers.",
        "4. Finalists will be invited to present in early March 2027.",
        "",
        "Agency A is a Holding Group H company.",
    ]
    for i, line in enumerate(lines, start=1):
        ws.cell(row=i, column=1, value=line)
    ws["A1"].font = Font(bold=True, size=14)
    ws["A6"].font = Font(bold=True)
    ws.column_dimensions["A"].width = 110

    # Layout A: header on row 1 — ID | Question | Response
    ws = wb.create_sheet("Company Overview")
    ws.append(["ID", "Question", "Response"])
    style_header(ws, 1, 3)
    for q in questions("Company Overview"):
        ws.append([q["qid"], q["question"], None])
    widths(ws, (10, 70, 80))

    # Layout B: instructions above the table, header on row 4, extra Comments column
    ws = wb.create_sheet("Trading & Operations")
    ws["A1"] = "Section 2 — Trading & Operations"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"] = "Owner: Director of Programmatic Trading. Be specific about self-serve vs. managed-service capabilities."
    ws.append([])
    ws.append(["Req #", "Requirement", "Vendor Response", "Comments"])
    style_header(ws, 4, 4)
    for q in questions("Trading & Operations"):
        ws.append([q["qid"], q["question"], None, None])
    widths(ws, (10, 70, 80, 30))

    # Layout C: section rows interleaved with questions
    ws = wb.create_sheet("Data & Audiences")
    ws.append(["ID", "Question", "Response"])
    style_header(ws, 1, 3)
    for item in TABS["Data & Audiences"]:
        if "section" in item:
            ws.append([None, item["section"], None])
            r = ws.max_row
            for c in range(1, 4):
                ws.cell(row=r, column=c).fill = SECTION_FILL
            ws.cell(row=r, column=2).font = Font(bold=True)
        else:
            ws.append([item["qid"], item["question"], None])
    widths(ws, (10, 70, 80))

    # Layout D: an Answer Type column sits between the question and the response
    ws = wb.create_sheet("Measurement & Reporting")
    ws.append(["Question ID", "Question", "Answer Type", "Response"])
    style_header(ws, 1, 4)
    for q in questions("Measurement & Reporting"):
        ws.append([q["qid"], q["question"], q["answer_type"], None])
    widths(ws, (12, 70, 14, 80))

    # Layout E: title row, header on row 2, '#' as the ID label
    ws = wb.create_sheet("Brand Safety & Compliance")
    ws["A1"] = "Brand Safety, Privacy & Compliance — Legal review required"
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(["#", "Question", "Response"])
    style_header(ws, 2, 3)
    for q in questions("Brand Safety & Compliance"):
        ws.append([q["qid"], q["question"], None])
    widths(ws, (10, 70, 80))

    # Layout F: an agency notes column (partly filled) before the response
    ws = wb.create_sheet("Finance")
    ws.append(["ID", "Question", "Agency Notes", "Response"])
    style_header(ws, 1, 4)
    for q in questions("Finance"):
        ws.append([q["qid"], q["question"], q.get("note"), None])
    widths(ws, (10, 70, 30, 80))

    # Layout G: different header labels — No. | Question | Vendor Answer
    ws = wb.create_sheet("Service & Support")
    ws.append(["No.", "Question", "Vendor Answer"])
    style_header(ws, 1, 3)
    for q in questions("Service & Support"):
        ws.append([q["qid"], q["question"], None])
    widths(ws, (10, 70, 80))

    for sheet in wb.worksheets[1:]:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.alignment != WRAP and cell.fill != HEADER_FILL:
                    cell.alignment = WRAP
        sheet.freeze_panes = None

    wb.save(RFP / "Agency_A_Programmatic_RFP_2027.xlsx")


def widths(ws, ws_widths):
    for i, w in enumerate(ws_widths):
        ws.column_dimensions[chr(65 + i)].width = w


# --------------------------------------------------------------- answer key
def build_answer_key():
    with open(EVAL / "answer_key.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qid", "tab", "question", "expected_confidence", "key_facts", "expected_sources", "flag_reason"])
        for tab, items in TABS.items():
            for q in items:
                if "qid" not in q:
                    continue
                w.writerow([q["qid"], tab, q["question"], q["confidence"],
                            " | ".join(q["key_facts"]), " | ".join(q["sources"]), q.get("reason", "")])


if __name__ == "__main__":
    for p in (KB, RFP, EVAL):
        p.mkdir(parents=True, exist_ok=True)
    build_msa()
    build_past_answers()
    build_rfp()
    build_answer_key()
    print("Sample data built.")
