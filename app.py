"""RFP Response Agent — Streamlit app.

Four steps: add the RFP, add the knowledge base, draft the answers, see the results.
The drafted answers land in a Google Sheet (a new one, or the RFP sheet itself if it
came from Google Drive) where each tab's team reviews and signs off.

Run locally:  streamlit run app.py
"""
from __future__ import annotations

import html
import json
import os
import secrets
import sys
import time
from datetime import date, datetime
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from rfp_agent import accuracy  # noqa: E402
from rfp_agent.answerer import KB_MAX_CHARS, Answer, answer_rfp, kb_pages, kb_size  # noqa: E402
from rfp_agent.drive_kb import PICKER_MIME_TYPES, read_files  # noqa: E402
from rfp_agent.google_auth import (authorization_url, exchange_code, load_client_config,  # noqa: E402
                                   user_email)
from rfp_agent.kb import SUPPORTED, load_document, load_folder  # noqa: E402
from rfp_agent.picker import google_picker, picker_api_key, project_number  # noqa: E402
from rfp_agent.rfp_parser import parse_grids, parse_rfp  # noqa: E402
from rfp_agent.sheets_export import SheetsError, create_sheet, fill_in_place, read_sheet  # noqa: E402
from rfp_agent.workflow import (DRAFT, NEEDS_INPUT, OPEN, default_owner, initial_status,  # noqa: E402
                                progress)
from rfp_agent.writer import tracker_workbook, write_working_copy  # noqa: E402
from rfp_agent.sources import add_locations

SAMPLE_RFP = ROOT / "data" / "rfp" / "Agency_A_Programmatic_RFP_2027.xlsx"
SAMPLE_KB = ROOT / "data" / "kb"
SAVED_SAMPLE_RUN = ROOT / "data" / "sample_run" / "answers.json"
ANSWER_KEY = ROOT / "data" / "eval" / "answer_key.csv"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GITHUB = "https://github.com/ericsheuh/rfp-response-agent"
LINKEDIN = "https://www.linkedin.com/in/ericshia/"
# A view-only copy of the Demo Replay results, shown to visitors who aren't signed in to Google
SAMPLE_SHEET_ID = "1qAiCKApDBrqPUDhQHQJ0uNv62_KECIWOVbq-LyA3f78"

load_dotenv(ROOT / ".env", override=True)  # pick up .env edits without restarting the app

st.set_page_config(page_title="RFP Response Agent", layout="wide", initial_sidebar_state="collapsed")
try:  # AOL / AIM theme: see theme_aol.css
    st.markdown("<style>" + (ROOT / "theme_aol.css").read_text() + "</style>", unsafe_allow_html=True)
except FileNotFoundError:
    pass


# ------------------------------------------------------------------ settings and secrets
def _secrets():
    """st.secrets, or None when there's no secrets file (normal when running locally)."""
    try:
        st.secrets.to_dict()
        return st.secrets
    except Exception:
        return None


def _secret(name: str) -> str:
    s = _secrets()
    try:
        if s is not None and name in s:
            return str(s[name])
    except Exception:
        pass
    return os.getenv(name, "")


API_KEY = _secret("ANTHROPIC_API_KEY")
LIVE_PASSCODE = _secret("LIVE_PASSCODE")  # set on the public demo so visitors can't spend API credits
PASSCODE_NOTE = (f"Claude live runs are passcode-protected on this demo. To get the passcode, [contact Eric Shia on "
                 f"LinkedIn]({LINKEDIN}). The sample RFP runs free with Demo Replay.")

RFP_OPTIONS = ["Sample RFP", "Upload .xlsx", "Choose from Google Drive"]
KB_OPTIONS = ["Sample knowledge base", "Upload files", "Connect your Google Drive"]
STEPS = {1: "Add RFP", 2: "Add Knowledge Base", 3: "Draft Responses", 4: "Results"}


# Google's official Drive logo, used as Google's branding guidelines allow: to show the app integrates with Drive.
# https://developers.google.com/drive/branding
DRIVE_LOGO = ("https://fonts.gstatic.com/s/i/productlogos/drive_2020q4/v8/web-64dp/"
              "logo_drive_2020q4_color_2x_web_64dp.png")
st.markdown("<style>" + "".join(
    f".st-key-{k} label[data-baseweb='radio']:nth-of-type(3) [data-testid='stMarkdownContainer'] p::before,"
    f".st-key-{k} [data-testid='stRadioGroup'] > :nth-child(3) [data-testid='stMarkdownContainer'] p::before"
    f"{{content:'';display:inline-block;width:18px;height:18px;margin-right:6px;vertical-align:-3px;"
    f"background:url('{DRIVE_LOGO}') center/contain no-repeat}}" for k in ("rfp_radio", "kb_radio")) + "</style>",
    unsafe_allow_html=True)
ss = st.session_state
ss.setdefault("step", 1)
ss.setdefault("rfp_sel", RFP_OPTIONS[0])  # kept separately from the radio widgets, whose state Streamlit
ss.setdefault("kb_sel", KB_OPTIONS[0])    # discards whenever their step isn't on screen


def filled_count(r: dict) -> int:
    """Questions the agent drafted an answer for: open questions and rows from a failed tab have none."""
    return sum(1 for a in r["answers"] if a.answer and not a.error)


def filled_pct(r: dict) -> int:
    total = len(r["answers"])
    return round(100 * filled_count(r) / total) if total else 0


def set_step(n: int):
    """Button callback: switches step before the page reruns, so no extra reload."""
    ss.step = n


def go(n: int):
    ss.step = n
    st.rerun()


# ------------------------------------------------------------------ Google sign-in (only when a Google option is used)
# Fallback sign-in opens a new tab, which Streamlit treats as a new session. Uploaded files are held here in
# server memory, keyed by a random token carried through Google's signed state, so the new tab can pick
# them up. Each entry is removed when it's picked up, or after STASH_MINUTES if sign-in is abandoned.
STASH_KEYS = ("rfp_upload", "kb_uploads")
STASH_MINUTES = 30


@st.cache_resource
def _upload_stash() -> dict:
    return {}


def stash_uploads() -> str:
    """Saves this session's uploads for the sign-in tab and returns the token, or "" if there's nothing."""
    store, now = _upload_stash(), time.time()
    for k in [k for k, (t, _) in store.items() if now - t > STASH_MINUTES * 60]:
        store.pop(k, None)
    data = {k: ss[k] for k in STASH_KEYS if ss.get(k)}
    if not data:
        return ""
    token = ss.setdefault("stash_token", secrets.token_urlsafe(12))
    store[token] = (now, data)
    return token


# Popup sign-in: the popup is a separate Streamlit session. When it gets the user's Google credentials it
# leaves them here under a one-time token, and the window that opened it (which polls every 2 seconds)
# picks them up. Entries live for SIGNIN_MINUTES at most.
SIGNIN_MINUTES = 15


@st.cache_resource
def _signin_handoff() -> dict:
    return {"waiting": {}, "done": {}}


def _prune_handoff(store: dict) -> None:
    cutoff = time.time() - SIGNIN_MINUTES * 60
    for bucket in ("waiting", "done"):
        for k in [k for k, v in store[bucket].items() if (v if bucket == "waiting" else v[0]) < cutoff]:
            store[bucket].pop(k, None)


def restore_uploads(token: str) -> None:
    entry = _upload_stash().pop(token, None)
    if entry and time.time() - entry[0] <= STASH_MINUTES * 60:
        for k, v in entry[1].items():
            ss[k] = v


oauth_cfg = load_client_config(_secrets())
params = st.query_params
if oauth_cfg and "code" in params and "state" in params:
    try:
        c, extra = exchange_code(oauth_cfg, params["code"], params["state"])
        restore = dict(part.split("=", 1) for part in extra.split("|") if "=" in part)
        store = _signin_handoff()
        _prune_handoff(store)
        if store["waiting"].pop(restore.get("popup", ""), None):
            # The window that opened this popup is still waiting: hand the sign-in over and close
            store["done"][restore["popup"]] = (time.time(), c, user_email(c))
            _upload_stash().pop(restore.get("stash", ""), None)  # the opening window still has its uploads
            st.query_params.clear()
            st.markdown("<style>.stApp [data-testid='stMainBlockContainer']{max-width:420px}</style>",
                        unsafe_allow_html=True)
            st.title("Signed in")
            st.write("You're signed in to Google. This window will close, and the RFP Response Agent picks up "
                     "where you left off.")
            st.caption("If this window stays open, you can close it.")
            components.html("<script>setTimeout(function(){window.top.close()},900)</script>", height=0)
            st.stop()
        ss.google_creds, ss.google_email = c, user_email(c)
        if restore.get("rfp") in RFP_OPTIONS:
            ss.rfp_sel = restore["rfp"]
        if restore.get("kb") in KB_OPTIONS:
            ss.kb_sel = restore["kb"]
        if restore.get("step", "").isdigit():
            ss.step = int(restore["step"])
        if restore.get("stash"):
            restore_uploads(restore["stash"])
    except Exception as e:
        ss.signin_error = str(e) if isinstance(e, ValueError) else f"Google sign-in failed: {e}"
    st.query_params.clear()
    st.rerun()
if "error" in params:  # the user cancelled on Google's page
    st.query_params.clear()
creds = ss.get("google_creds")
PICKER_KEY = picker_api_key(_secrets())


@st.fragment(run_every=2)
def _await_signin(token: str) -> None:
    """Checks every 2 seconds whether the sign-in popup has finished, then signs this window in."""
    store = _signin_handoff()
    got = store["done"].pop(token, None)
    if got:
        store["waiting"].pop(token, None)
        ss.google_creds, ss.google_email = got[1], got[2]
        ss.pop("signin_token", None)
        st.rerun(scope="app")


POPUP_BUTTON = """
<style>
  body {{ margin: 0; font-family: Tahoma, Verdana, Geneva, sans-serif; }}
  button {{ font: 700 13px Tahoma, Verdana, Geneva, sans-serif; color: #0a2a8a; cursor: pointer;
           background: linear-gradient(180deg, #ffffff 0%, #e3eafb 100%); border: 1px solid #0a2a8a;
           border-radius: 4px; box-shadow: 1px 1px 0 #7a8fd4; min-height: 30px; padding: 2px 14px; }}
  button:hover {{ background: #dfe7fb; }}
  span {{ font-size: 12px; color: #8a2a00; margin-left: 8px; }}
</style>
<button id="go">Sign in with Google</button><span id="msg"></span>
<script>
  document.getElementById("go").onclick = function () {{
    var w = 500, h = 650;
    var left = (screen.availWidth - w) / 2, top = (screen.availHeight - h) / 2;
    var win = window.open({url}, "rfp_agent_google_signin",
                          "popup=yes,width=" + w + ",height=" + h + ",left=" + left + ",top=" + top);
    document.getElementById("msg").textContent = win ? "" :
      "Your browser blocked the popup. Use the new-tab link below.";
  }};
</script>
"""


def signin_link(note: str):
    """Sign in with Google in a small popup. This window waits and picks up the sign-in when it's done,
    staying on the same step with everything as it was. A new-tab link is the fallback if popups are
    blocked; that path brings the user back to the same step and options in the new tab."""
    store = _signin_handoff()
    _prune_handoff(store)
    token = ss.setdefault("signin_token", secrets.token_urlsafe(16))
    store["waiting"][token] = time.time()
    extra = f"rfp={ss.rfp_sel}|kb={ss.kb_sel}|step={ss.step}|popup={token}"
    stash = stash_uploads()
    if stash:
        extra += f"|stash={stash}"
    url = authorization_url(oauth_cfg, extra)
    components.html(POPUP_BUTTON.format(url=json.dumps(url)), height=36)
    # Google's page refuses to load inside a frame, and Streamlit Cloud's frame may not navigate the whole
    # window, so the fallback opens a new tab
    st.markdown(f'<span style="font-size:12px">Popup blocked? <a href="{html.escape(url)}" target="_blank" '
                'rel="opener">Open sign-in in a new tab</a></span>', unsafe_allow_html=True)
    st.caption(note)
    _await_signin(token)


def fresh_token(c) -> str:
    """Access token for the browser-side picker, refreshed if it has expired."""
    if not c.valid:
        from google.auth.transport.requests import Request
        c.refresh(Request())
    return c.token


def google_ready(what: str) -> bool:
    """Shows what's missing for a Google option and returns True once it can be used."""
    if not oauth_cfg or not PICKER_KEY:
        st.info("Google Drive isn't set up for this copy of the app. See the README.")
        return False
    if not creds:
        signin_link(f"Sign in so the agent can {what}. It can only access the files you select, and "
                    "everything you've added here stays put while you sign in.")
        return False
    return True


def picker(key: str, **kw):
    return google_picker(token=fresh_token(creds), api_key=PICKER_KEY,
                         app_id=project_number(oauth_cfg["client_id"]), key=key, **kw)


# ------------------------------------------------------------------ current inputs
def current_rfp():
    """Returns (source, parsed) for the chosen RFP, or (None, None) if it isn't ready yet."""
    choice = ss.rfp_sel
    if choice == "Sample RFP":
        src = {"kind": "xlsx", "name": SAMPLE_RFP.name, "bytes": SAMPLE_RFP.read_bytes(), "sample": True}
    elif choice == "Upload .xlsx":
        src = ss.get("rfp_upload")
    else:
        picked = ss.get("picked_sheet")
        if not (picked and creds):
            return None, None
        cache = ss.setdefault("sheet_cache", {})
        if picked["id"] not in cache:
            try:
                cache[picked["id"]] = read_sheet(creds, picked["id"])
            except SheetsError as e:
                ss.rfp_error = str(e)
                return None, None
        info = cache[picked["id"]]
        src = {"kind": "gsheet", "id": picked["id"], "name": info["title"], **info}
    if not src:
        return None, None
    parsed = parse_rfp(src["bytes"]) if src["kind"] == "xlsx" else parse_grids(src["tabs"])
    return src, parsed


def current_kb():
    """Returns {"label", "docs" or "drive_files", "sample"} or None if not ready."""
    choice = ss.kb_sel
    if choice == "Sample knowledge base":
        docs = load_folder(SAMPLE_KB)
        return {"label": f"{len(docs)} sample documents", "docs": docs, "sample": True}
    if choice == "Upload files":
        ups = ss.get("kb_uploads") or []
        return {"label": f"{len(ups)} uploaded files", "docs": [load_document(n, b) for n, b in ups]} if ups else None
    files = ss.get("kb_drive_files")
    if files and creds:
        return {"label": f"{len(files)} files from Google Drive", "drive_files": files}
    return None


def inputs_signature(src, kb_) -> str:
    """What a draft was made from. If the RFP or knowledge base changes, the last run is out of date."""
    if not src or not kb_:
        return ""
    rfp_part = src.get("id") or f"{src['name']}:{len(src.get('bytes') or b'')}"
    docs = kb_.get("docs") or []
    kb_part = (kb_["label"] + "|" + ",".join(f"{d.name}:{len(d.text)}" for d in docs)
               + ",".join(f["id"] for f in kb_.get("drive_files") or []))
    return f"{rfp_part}||{kb_part}"


rfp_src, rfp_parsed = current_rfp()
kb = current_kb()
run = ss.get("run")
# A run drafted from a different RFP or knowledge base stays in memory (switching back brings it back)
# but isn't shown as the current result
stale = bool(run) and run.get("inputs") != inputs_signature(rfp_src, kb)
if stale:
    run = None
# 3. a step counts as done only once it's been reached, so the default sample isn't pre-checked
ss.max_step = max(ss.get("max_step", 1), ss.step)

# ------------------------------------------------------------------ header
st.title("RFP Response Agent")
h1, h2 = st.columns([1.85, 1], vertical_alignment="center")
h1.caption("Tired of chasing teams to fill out RFPs? This agent does the heavy lifting before you "
           "loop in a single stakeholder.")


def start_over():
    """Back to step 1 with the defaults. Keeps the Google sign-in."""
    keep = {"google_creds", "google_email", "about_seen"}
    for k in [k for k in ss.keys() if k not in keep]:
        del ss[k]


def sign_out():
    for k in ("google_creds", "google_email", "picked_sheet", "kb_drive_files", "sheet_cache"):
        ss.pop(k, None)


# One compact line at the right of the tagline, so nothing below moves when you sign in or out
with h2.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", key="account_bar"):
    if creds:
        email = html.escape(ss.get("google_email") or "your Google account")  # plain text, not a mailto link
        st.markdown(f"<span class='account-line'>Signed in as <b>{email}</b></span>", unsafe_allow_html=True,
                    width="content")
        st.button("Sign out", key="signout", on_click=sign_out)
    if ss.step > 1 or ss.get("run"):
        st.button("Reset", key="startover", on_click=start_over)
if ss.get("signin_error"):
    st.error(ss.pop("signin_error"))

if ss.step != 1:
    ss.about_seen = True
FLOW = [
    ("1", "Upload the RFP", "Drop in the client's spreadsheet or pull it from Google Drive. The agent finds the "
                            "question and answer columns on every tab, whatever the layout."),
    ("2", "Connect your knowledge base", "Product docs, pricing, security policies, past answers. Upload them or "
                                         "link Google Drive, and they're read fresh on every run."),
    ("3", "Generate your RFP draft", "Poof! \u2728\U0001F9D9 Your draft is ready. The agent matches each question to the "
                               "best answer in your knowledge base, cites the source behind it, and flags open "
                               "questions for a human to review. All in a Google Sheet."),
]
with st.expander("About this demo", expanded=not ss.get("about_seen", False)):
    cells = []
    for i, (num, title, text) in enumerate(FLOW):
        cells.append(f"<div class='flow-step'><div class='flow-num'>{num}</div>"
                     f"<div class='flow-title'>{title}</div><div class='flow-text'>{text}</div></div>")
        if i < len(FLOW) - 1:
            cells.append("<div class='flow-arrow'>&rarr;</div>")
    st.markdown("<div class='flow'>" + "".join(cells) + "</div>", unsafe_allow_html=True)
    st.caption("**In the sample:** Agency A, a media agency, sends its 2027 programmatic RFP to Company X, an ad "
               "tech platform (DSP) bidding for its business. Company X uses the agent to answer it.")
    st.caption("**How data is handled:** files you add are sent to Anthropic's API to draft answers. Anthropic "
               "doesn't train its models on API data and deletes it within 30 days. This app keeps nothing after "
               "you close the page, apart from holding your uploads for up to 30 minutes while you sign in to "
               "Google. Its Google access covers only files you pick or files it creates. The sample data is "
               "fictional.")

st.markdown(
    "<div class='y2k-status'>"
    "<span class='cell'>Built by <b>Eric Shia</b></span>"
    f"<span class='cell'><a href='{LINKEDIN}' target='_blank'>LinkedIn</a></span>"
    f"<span class='cell'><a href='{GITHUB}' target='_blank'>GitHub</a></span>"
    f"<span class='cell wide'><a href='{GITHUB}#readme' target='_blank'>How it works</a></span>"
    "<span class='cell grow wide'>A portfolio project in Python, Streamlit and Claude</span>"
    "<span class='cell wide'>Demo data is synthetic</span>"
    "</div>", unsafe_allow_html=True)

def nav(nxt: int, next_label: str = "Continue", ready: bool = True):
    """The step's wizard bar: an etched line with the main action under it."""
    with st.container(key=f"wizfoot_{ss.step}"):
        st.button(f"{next_label} →", type="primary", key=f"next_{ss.step}", disabled=not ready,
                  on_click=set_step, args=(nxt,))


# ------------------------------------------------------------------ step 1: RFP
def step_1():
    st.caption("The spreadsheet the client sent, with a tab per section or team. The agent finds the question and "
               "answer columns on each tab itself.")
    if "rfp_radio" not in ss:  # restore the widget after Streamlit dropped it on another step
        ss.rfp_radio = ss.rfp_sel
    choice = st.radio("Where's the RFP?", RFP_OPTIONS, key="rfp_radio", horizontal=True)
    if choice != ss.rfp_sel:
        ss.rfp_sel = choice
        st.rerun()
    if choice == "Sample RFP":
        st.caption("Agency A's 2027 programmatic partner RFP: 7 sections, each owned by a different team.")
    elif choice == "Upload .xlsx":
        up = st.file_uploader("RFP workbook (.xlsx)", type=["xlsx"], key="rfp_uploader")
        if up and (ss.get("rfp_upload") or {}).get("bytes") != up.getvalue():
            ss.rfp_upload = {"kind": "xlsx", "name": up.name, "bytes": up.getvalue()}
            st.rerun()  # refresh the header and summary with the new file
        elif ss.get("rfp_upload") and not up:
            st.caption(f"Using **{ss.rfp_upload['name']}**. Upload another file to replace it.")
    elif google_ready("open the RFP sheet you choose and write the answers into it"):
        if not ss.get("picked_sheet"):
            st.write("Google's file picker shows your spreadsheets. Select the RFP to let the agent read and fill "
                     "that one sheet. It can't see anything else in your Drive.")
            chosen = picker(f"picker_{ss.get('picker_round', 0)}",
                            hint="Use the search box in Google's window to find the sheet by name.")
            if chosen and chosen.get("id"):
                ss.picked_sheet = {"id": chosen["id"], "name": chosen.get("name", "")}
                st.rerun()
        else:
            if st.button("Choose a different sheet"):
                ss.pop("picked_sheet", None)
                ss.picker_round = ss.get("picker_round", 0) + 1
                st.rerun()
    if ss.get("rfp_error"):
        st.error(ss.pop("rfp_error"))

    if rfp_src and rfp_parsed:
        with st.container(border=True, key="win_rfp"):
            tabs = list(dict.fromkeys(q.tab for q in rfp_parsed.questions))
            st.markdown(f"**{rfp_src['name']}**")
            if not rfp_parsed.questions:
                st.error("No questions found. Each tab needs a header row with a Question column and a Response "
                         "or Answer column.")
            else:
                st.caption(f"{len(rfp_parsed.questions)} questions across {len(tabs)} tabs: " + ", ".join(
                    f"{t} ({sum(q.tab == t for q in rfp_parsed.questions)})" for t in tabs))
                if rfp_parsed.already_answered:
                    st.caption(f"{len(rfp_parsed.already_answered)} already have an answer and will be left as is.")
                if rfp_parsed.skipped_tabs:
                    st.caption("Tabs without questions, skipped: " + ", ".join(rfp_parsed.skipped_tabs))
    nav(2, ready=bool(rfp_src and rfp_parsed and rfp_parsed.to_answer))

# ------------------------------------------------------------------ step 2: knowledge base
def step_2():
    st.caption("The documents the answers should come from: product guides, pricing, security and support "
               "policies, past RFP answers.")
    if "kb_radio" not in ss:
        ss.kb_radio = ss.kb_sel
    choice = st.radio("Where's the knowledge base?", KB_OPTIONS, key="kb_radio", horizontal=True)
    if choice != ss.kb_sel:
        ss.kb_sel = choice
        st.rerun()
    if choice == "Sample knowledge base":
        st.caption("9 of Company X's documents, including a few planted problems: two documents that disagree "
                   "on the minimum commitment, an out-of-date security summary, and questions nothing covers.")
    elif choice == "Upload files":
        ups = st.file_uploader("Documents", type=[s.lstrip(".") for s in SUPPORTED], accept_multiple_files=True,
                               key="kb_uploader")
        st.caption("PDF, Word, Excel, CSV, Markdown and text files.")
        if ups and [(f.name, f.getvalue()) for f in ups] != ss.get("kb_uploads"):
            ss.kb_uploads = [(f.name, f.getvalue()) for f in ups]
            st.rerun()
        elif ss.get("kb_uploads") and not ups:
            st.caption(f"Using {len(ss.kb_uploads)} files uploaded earlier. Upload again to replace them.")
    elif google_ready("read the knowledge base files you choose"):
        if not ss.get("kb_drive_files"):
            st.write("Open the folder that holds your knowledge base, select all the files in it (click the first "
                     "file, then Shift-click the last), and click **Select**. The agent can read only the files you "
                     "select, and reads them fresh every time you draft, so edits in Drive are always used.")
            picked = picker(f"kb_picker_{ss.get('kb_picker_round', 0)}", label="Select knowledge base files",
                            title="Select your knowledge base files", view="docs", multi=True,
                            mime_types=PICKER_MIME_TYPES, include_folders=True,
                            hint="Google Docs, Sheets, Slides, PDF, Word, Excel, CSV, Markdown and text files.")
            if picked and picked.get("files"):
                ss.kb_drive_files = picked["files"]
                st.rerun()
        else:
            if st.button("Reconnect files", help="Select the files again, for example after adding new ones."):
                ss.pop("kb_drive_files", None)
                ss.kb_picker_round = ss.get("kb_picker_round", 0) + 1
                st.rerun()

    if kb:
        with st.container(border=True, key="win_kb"):
            st.markdown(f"**{kb['label']}**")
            names = [d.name for d in kb["docs"]] if "docs" in kb else [f["name"] for f in kb["drive_files"]]
            st.caption(", ".join(names[:15]) + (f", and {len(names) - 15} more" if len(names) > 15 else ""))
            if "drive_files" in kb:
                last = ss.get("kb_last_read")
                st.caption("Read fresh from Google Drive each time you draft." + (f" Last read at {last}." if last else ""))
    too_big = kb_too_big(kb["docs"]) if kb and kb.get("docs") else ""
    if too_big:
        st.warning(too_big)
    nav(3, ready=bool(kb) and not too_big)

# ------------------------------------------------------------------ step 3: draft
def kb_too_big(docs) -> str:
    """A message if the knowledge base won't fit in one request, else ""."""
    size = kb_size(docs)
    if size <= KB_MAX_CHARS:
        return ""
    return (f"This knowledge base is about **{kb_pages(size)} pages**, more than the agent can read in one go "
            f"(about {kb_pages(KB_MAX_CHARS)} pages). Choose fewer or smaller files: the documents most RFP "
            "questions draw on, such as product, security, pricing and past answers.")


def write_outputs(r: dict) -> None:
    """Writes a run's answers to Google Sheets and/or an .xlsx. Run again after a retry to update them."""
    qs, ans, sts, owners = r["questions"], r["answers"], r["statuses"], r["owners"]
    r.pop("sheet_error", None)
    try:
        if r["source"] == "gsheet":
            r["sheet_url"] = fill_in_place(creds, r["file_id"], r["sheet_ids"], qs, ans, sts,
                                           tracker_workbook(qs, ans, sts, owners))
            r["xlsx_url"] = f"https://docs.google.com/spreadsheets/d/{r['file_id']}/export?format=xlsx"
        else:
            r["xlsx"] = write_working_copy(r["rfp_bytes"], qs, ans, sts, owners)
            if creds and r.get("sheet_url"):  # a retry: update the sheet made on the first run
                sid = r["sheet_url"].split("/d/")[1].split("/")[0]
                fill_in_place(creds, sid, read_sheet(creds, sid)["sheet_ids"], qs, ans, sts,
                              tracker_workbook(qs, ans, sts, owners))
            elif creds:
                title = f"{Path(r['rfp_name']).stem.replace('_', ' ')} - draft responses {date.today():%Y-%m-%d}"
                r["sheet_url"] = create_sheet(creds, title, r["xlsx"])
    except SheetsError as e:
        r["sheet_error"] = str(e)
    except Exception as e:  # keep the answers even if Google fails
        r["sheet_error"] = f"Couldn't write to Google Sheets: {e}"


def retry_failed(r: dict) -> None:
    """Drafts again only the rows from tabs that failed, then updates the outputs."""
    failed = {a.qid for a in r["answers"] if a.error}
    qs = [q for q in r["questions"] if q.qid in failed]
    with st.status(f"Retrying {len(qs)} rows...", expanded=True) as box:
        new = {a.qid: a for a in answer_rfp(qs, r["docs"], api_key=API_KEY, match_questions=False)}
        add_locations(list(new.values()), r["docs"])
        r["answers"] = [new.get(a.qid, a) for a in r["answers"]]
        r["statuses"] = {a.qid: initial_status(a.confidence) for a in r["answers"]}
        st.write("Updating your sheet..." if r.get("sheet_url") else "Rebuilding the .xlsx...")
        write_outputs(r)
        still = sum(1 for a in r["answers"] if a.error)
        box.update(label=f"{still} rows still failed" if still else "Done", state="error" if still else "complete",
                   expanded=False)
    st.rerun()


def step_3():
    if not (rfp_src and rfp_parsed and kb):
        st.info("Add the RFP and the knowledge base first.")
        return

    to_answer = rfp_parsed.to_answer
    if rfp_src["kind"] == "gsheet":
        output = f"Answers are written into **{rfp_src['name']}**, with a Review Tracker tab added."
    elif creds:
        output = "Answers go into a **new Google Sheet** in your Drive, with a Review Tracker tab."
    else:
        output = "Answers come back as an **.xlsx file** with a Review Tracker tab."
    with st.container(border=True, key="win_plan"):
        st.markdown(f"**RFP:** {rfp_src['name']} · {len(to_answer)} questions to draft  \n"
                    f"**Knowledge base:** {kb['label']}  \n**Output:** {output}")
        if rfp_src["kind"] == "xlsx" and not creds and oauth_cfg and PICKER_KEY:
            signin_link("Optional: sign in to get the results as a Google Sheet instead of an .xlsx file.")

    can_replay = bool(rfp_src.get("sample") and kb.get("sample") and SAVED_SAMPLE_RUN.exists())
    modes = (["Demo Replay (free)"] if can_replay else []) + ["Claude live"]
    mode = st.radio("How the agent uses AI", modes, key="draft_mode", horizontal=True,
                    help="**Demo Replay (free):** reuses Claude's answers from an earlier live run on the sample. "
                         "Free and takes seconds.\n\n**Claude live:** drafts every answer with Claude now. "
                         "Under $0.50 and about a minute for the sample.")
    live = mode == "Claude live"
    blocked = None
    if live and not API_KEY:
        blocked = "Claude live needs an Anthropic API key in .env (local) or Streamlit secrets (hosted)."
    elif live and LIVE_PASSCODE:
        code = st.text_input("Passcode for Live Runs (demo owner only)", type="password", key="passcode")
        if code != LIVE_PASSCODE:
            blocked = PASSCODE_NOTE
    if blocked:
        st.info(blocked)
    if kb.get("docs") and kb_too_big(kb["docs"]):
        blocked = kb_too_big(kb["docs"])
        st.warning(blocked)

    with st.container(key="wizfoot_3"):
        clicked = st.button("Draft Responses →", type="primary", disabled=bool(blocked))
    if clicked:
        tab_names = list(dict.fromkeys(q.tab for q in to_answer))
        with st.status("Drafting answers...", expanded=True) as box:
            docs = kb.get("docs")
            if "drive_files" in kb:
                st.write("Reading the knowledge base from Google Drive...")
                res = read_files(creds, kb["drive_files"])
                docs = res.docs
                ss.kb_last_read = datetime.now().strftime("%I:%M %p").lstrip("0")
                if res.skipped:
                    st.warning("Skipped: " + "; ".join(res.skipped))
            if not docs:
                box.update(label="None of the knowledge base files could be read", state="error")
                st.stop()
            if kb_too_big(docs):
                st.warning(kb_too_big(docs))
                box.update(label="The knowledge base is too large", state="error")
                st.stop()
            rows = {t: st.empty() for t in tab_names}
            for t in tab_names:
                rows[t].markdown(f":material/radio_button_unchecked: {t}")
            started = time.monotonic()
            if live:
                def tick(tab):
                    n = sum(q.tab == tab for q in to_answer)
                    rows[tab].markdown(f":green[:material/check_circle:] {tab} · {n} answers drafted")
                answers = answer_rfp(to_answer, docs, api_key=API_KEY, on_tab_done=tick)
                for t in dict.fromkeys(a.tab for a in answers if a.error):
                    rows[t].markdown(f":red[:material/error:] {t} · couldn't be drafted, you can retry it from Results")
            else:
                saved = {a["qid"]: Answer(**a) for a in json.loads(SAVED_SAMPLE_RUN.read_text())}
                answers = [saved[q.qid] for q in to_answer if q.qid in saved]
                for t in tab_names:
                    rows[t].markdown(f":green[:material/check_circle:] {t} · saved answers loaded")

            add_locations(answers, docs)  # section, or sheet and row, for each quoted source
            st.write("Writing to Google Sheets..." if (creds or rfp_src["kind"] == "gsheet") else "Building the .xlsx...")
            new_run = {"rfp_name": rfp_src["name"], "source": rfp_src["kind"], "questions": to_answer,
                       "answers": answers, "statuses": {a.qid: initial_status(a.confidence) for a in answers},
                       "owners": {q.tab: default_owner(q.tab) for q in to_answer}, "docs": docs,
                       "rfp_bytes": rfp_src.get("bytes"), "file_id": rfp_src.get("id"),
                       "sheet_ids": rfp_src.get("sheet_ids"),
                       "already_answered": len(rfp_parsed.already_answered), "skipped": rfp_parsed.skipped_tabs,
                       "sample": bool(rfp_src.get("sample") and kb.get("sample")),
                       "mode": "Claude live" if live else "Demo Replay", "at": datetime.now().strftime("%I:%M %p").lstrip("0"),
                       "seconds": round(time.monotonic() - started) if live else None,
                       "inputs": inputs_signature(rfp_src, kb)}
            write_outputs(new_run)
            box.update(label="Done", state="complete", expanded=False)
        ss.run = new_run
        ss.pop("accuracy", None)
        go(4)

# ------------------------------------------------------------------ step 4: results
def step_4():
    if not run:
        st.info("The RFP or knowledge base changed since the last draft, so those results are out of date. "
                "Draft again to see new results." if stale else "Nothing drafted yet.")
        nav(3, next_label="Go to Draft Responses")
        return

    counts = progress(run["statuses"])
    took = (f" · drafted in {run['seconds'] // 60}m {run['seconds'] % 60:02d}s"
            if run.get("seconds") is not None else "")
    st.caption(f"{run['rfp_name']} · {run['mode']} · {run['at']}{took}")
    failed = [a for a in run["answers"] if a.error]
    if failed:
        tabs = list(dict.fromkeys(a.tab for a in failed))
        st.warning(f"**{', '.join(tabs)}** couldn't be drafted ({failed[0].error}). Those {len(failed)} rows are blank "
                   "and marked Needs input; the rest of the RFP is done.")
        if API_KEY and run.get("docs") and st.button(f"Retry {len(failed)} rows", key="retry_failed"):
            retry_failed(run)
    filled = filled_count(run)
    c = st.columns(5)
    c[1].metric("Questions", counts["total"])
    c[0].metric("Filled by the agent", f"{filled_pct(run)}%",
                help=f"{filled} of {counts['total']} questions have a drafted answer (Ready to verify plus Needs input). "
                     "Open questions have none.")
    c[2].metric("Ready to verify", counts[DRAFT], help="A confident draft with sources. The owner checks and approves it.")
    c[3].metric(NEEDS_INPUT, counts[NEEDS_INPUT], help="A draft with a gap, a conflict or out-of-date information.")
    c[4].metric("Open questions", counts[OPEN], help="Nothing in the knowledge base covers it. The team supplies the answer.")
    if run.get("already_answered"):
        n = run["already_answered"]
        st.caption(f"{n} question{'s' if n != 1 else ''} already had an answer in the sheet and "
                   f"{'were' if n != 1 else 'was'} left as is.")

    b1 = b2 = st.container(horizontal=True, gap="small")  # the actions sit side by side, sized to their labels
    sample_sheet = (not run.get("sheet_url") and run.get("sample") and run["mode"] == "Demo Replay"
                    and SAMPLE_SHEET_ID)
    if sample_sheet:
        st.success("Here's the Google Sheet the agent produced for this sample. Sign in to Google before drafting "
                   "and you'd get your own copy in your Drive.")
        b1.link_button("Open in Google Sheets", f"https://docs.google.com/spreadsheets/d/{SAMPLE_SHEET_ID}/edit",
                       type="primary")
    elif run.get("sheet_url"):
        st.success("Your sheet is ready. Share it with each tab's team to review and approve their section.")
        b1.link_button("Open in Google Sheets", run["sheet_url"], type="primary")
    elif run.get("sheet_error"):
        st.error(run["sheet_error"] + (" Your answers are still available as an .xlsx download." if run.get("xlsx") else ""))
    dl = b2 if run.get("sheet_url") or sample_sheet else b1  # sit next to Open in Google Sheets, or first if there's no sheet
    if run.get("xlsx"):
        dl.download_button("Download .xlsx", data=run["xlsx"], mime=XLSX_MIME,
                           file_name=f"{Path(run['rfp_name']).stem} - draft responses.xlsx")
    elif run.get("xlsx_url") and run.get("sheet_url"):
        dl.link_button("Download .xlsx", run["xlsx_url"])

    # What the proposal manager scans before sharing the sheet
    st.markdown("#### Needs your team")
    st.caption("Open questions and drafts with a gap or conflict, by tab and owning team. Everything else is a "
               "draft ready for the owner to verify.")
    by_qid = {a.qid: a for a in run["answers"]}
    any_flag = False
    for tab in dict.fromkeys(q.tab for q in run["questions"]):
        flagged = [q for q in run["questions"] if q.tab == tab and run["statuses"].get(q.qid) in (OPEN, NEEDS_INPUT)]
        if not flagged:
            continue
        any_flag = True
        with st.expander(f"{tab} · {run['owners'][tab]} · {len(flagged)} to resolve"):
            for q in flagged:
                st.markdown(f"**{q.qid}** ({run['statuses'][q.qid]}): {q.question}")
                st.caption(by_qid[q.qid].reason)
    if not any_flag:
        st.caption("Nothing flagged. Every answer is a draft ready to verify.")

    if run.get("sheet_url") or sample_sheet:
        st.markdown("#### Your sheet")
        sheet_id = run["sheet_url"].split("/d/")[1].split("/")[0] if run.get("sheet_url") else SAMPLE_SHEET_ID
        components.iframe(f"https://docs.google.com/spreadsheets/d/{sheet_id}/preview", height=520, scrolling=True)
        st.caption("If the sheet doesn't show here, your browser is blocking embedded Google content. "
                   "Use Open in Google Sheets instead.")

    if run.get("sample"):
        st.markdown("#### Accuracy check")
        st.caption("The sample RFP has an answer key: 15 of its 59 questions were written to be risky (conflicting "
                   "documents, out-of-date information, partial answers, or nothing in the knowledge base).")
        if st.button("Check accuracy", key="acc"):
            ss.accuracy = accuracy.check(run["answers"], ANSWER_KEY)
        a = ss.get("accuracy")
        if a:
            m = st.columns(4)
            m[0].metric("Risky rows flagged", f"{a['flagged']}/{a['risky']}")
            m[1].metric("Risky rows marked confident", len(a["false_confidence"]),
                        help="The number that matters most: a confident answer that should have gone to a person.")
            m[2].metric("Answers citing the right document", f"{a['cite_ok']}/{a['cite_total']}")
            m[3].metric("Key facts found (text match)", f"{a['facts_ok']}/{a['facts_total']}",
                        help="Strict text matching: a fact written in different words counts as missed.")
            if a["false_confidence"]:
                st.caption("Marked confident but should have been flagged: " + ", ".join(a["false_confidence"]))
            if a["over_flagged"]:
                st.caption("Flagged although the knowledge base answers them: " + ", ".join(a["over_flagged"]))
            if a["fact_misses"]:
                st.caption("Key facts not found word for word: " + "; ".join(f"{q} ({f})" for q, f in a["fact_misses"][:8]))


# ------------------------------------------------------------------ the stacked steps
def summary(n: int):
    """One-line recap shown for a step that isn't open: (done, text)."""
    if n == 1:
        return bool(rfp_src), (f"{rfp_src['name']} · {len(rfp_parsed.to_answer)} questions to draft"
                               if rfp_src and rfp_parsed else "Choose the RFP to answer")
    if n == 2:
        if kb and ss.max_step >= 2:
            return True, kb["label"]
        return False, "Choose the documents the answers come from"
    if n == 3:
        return bool(run), (f"Drafted at {run['at']} with {run['mode']}" if run else "Draft every answer with Claude")
    if stale:
        return False, "Out of date: the RFP or knowledge base changed, so draft again"
    if run:
        c = progress(run["statuses"])
        return True, f"{filled_pct(run)}% filled by the agent · {c[OPEN] + c[NEEDS_INPUT]} need your team"
    return False, "Your sheet and the open questions"


def reachable(n: int) -> bool:
    return {1: True, 2: bool(rfp_src), 3: bool(rfp_src and kb and ss.max_step >= 2), 4: bool(run)}[n] or n < ss.step


BODIES = {1: step_1, 2: step_2, 3: step_3, 4: step_4}
st.markdown(f"<style>.stApp .st-key-sec_{ss.step}{{border:2px solid #0a2a8a !important;background:#fff !important}}"
            "</style>", unsafe_allow_html=True)
for n, name in STEPS.items():
    if n == ss.step:
        with st.container(border=True, key=f"sec_{n}"):
            st.subheader(f"{n}\\. {name}")
            BODIES[n]()
        continue
    done, text = summary(n)
    with st.container(border=True, key=f"row_{n}"):
        left, right = st.columns([5, 1], vertical_alignment="center")
        mark = ":green[:material/check_circle:]" if done else ":gray[:material/radio_button_unchecked:]"
        left.markdown(f"{mark} **{n}\\. {name}** · {text}" if done else f"{mark} :gray[**{n}\\. {name}** · {text}]")
        if reachable(n):
            right.button("Change" if n < ss.step and n < 3 else "Open", key=f"open_{n}",
                         on_click=set_step, args=(n,))
