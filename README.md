# RFP Response Agent

Fills in a multi-tab RFP spreadsheet from a company knowledge base, cites the source for every answer, and flags rows a human needs to review.

The sample scenario: **Agency A**, a media agency, sends a multi-tab RFP to **Company X**, an ad tech platform (DSP) bidding for its business. Company X uses the agent to answer it from its own documents. All sample data is synthetic.

**Live demo:** [rfp-response-agent.streamlit.app](https://rfp-response-agent.streamlit.app/)

**Built by:** Eric Shia. See my other projects at [ericshia.com](https://ericshia.com).

## How it works

1. **Sign in with Google**, add the RFP (an .xlsx file, or a Google Sheet chosen from your Drive) and the knowledge base (uploaded files, or files connected from your Drive), and click **Draft Responses**.
2. **Parse.** Each RFP tab can have a different layout; the parser finds the question and response columns itself and skips non-question tabs.
3. **Answer.** Claude drafts each tab using the whole knowledge base as context. Every answer gets a confidence level, a reason, and verbatim citations.
4. **Verify.** Every citation is checked against its source document; an answer whose quote can't be found is sent to review.
   - **Same question, same answer.** A question asked on more than one tab (judged by Claude, not by matching words) gets one answer everywhere, so the RFP never contradicts itself. If the drafts disagreed, every copy is flagged for review.
   - **Length limits.** Limits such as "max 500 characters" or a "Word limit" column are passed to Claude, and an answer that still runs over gets a note on its cell. Nothing is blocked.
   - **Failures stay contained.** If one tab's request fails, the other tabs finish; that tab's rows are left blank with a note, and **Retry** on Results drafts just those rows again.
   - **Size check.** The whole knowledge base goes into each request, so the app stops early with a clear message above about 170 pages of text.
5. **Triage.** Each row becomes an Open question (nothing in the knowledge base), Needs input (a gap or conflict to resolve) or Ready to verify. Nothing is approved automatically.
6. **Deliver.** The app creates a Google Sheet in your Drive with every tab filled in, rows shaded by status, the agent's notes on each answer (with the exact passage quoted), **Source** and **Source section** columns beside each tab's answers (the document, then the section, sheet and row, or page it came from), and a Review Tracker tab where each tab owner marks rows Approved. It also offers an .xlsx download and a paste-ready handoff message per tab.

## Setup

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then put your Anthropic API key in .env
```

## Run the app

```
streamlit run app.py
```

The app has four steps across the top, with the same look as my [Data Onboarding Agent](https://github.com/ericsheuh/data-onboarding-agent):

1. **Add RFP:** the sample RFP, an uploaded .xlsx, or a Google Sheet chosen from your Drive.
2. **Add Knowledge Base:** the sample documents, uploaded files, or files connected from Google Drive.
3. **Draft Responses:** **Demo Replay** (free; replays Claude's saved answers on the sample) or **Claude live**. Each tab ticks off as it's drafted. On the public demo, live runs need a passcode (`LIVE_PASSCODE` in secrets) so visitors can't spend API credits.
4. **Results:** the filled Google Sheet (embedded, with a link), an .xlsx download, a **Needs your team** list of open questions and flagged drafts by tab and owner, and, on the sample, an **Accuracy Check** against the answer key. A Demo Replay on the sample shows a view-only copy of its Google Sheet (`SAMPLE_SHEET_ID` in `app.py`), so visitors see the Google Sheets output without signing in.

Google sign-in only appears when a Google Drive option is chosen.

## Google Sheets output

RFP teams work in Google Sheets, so after drafting, the app creates a new Google Sheet in your Drive with every tab filled in, a Review Tracker tab, and status shading, ready to share with the tab owners.

The app uses **Sign in with Google** with the narrow `drive.file` permission: it can create sheets in your Drive and edit only the sheets it created. Google classifies this permission as non-sensitive, so the app doesn't need Google's verification review.

One-time setup in [Google Cloud Console](https://console.cloud.google.com):

1. Select or create a project, then in **APIs & Services → Library** enable the **Google Sheets API** and the **Google Drive API**.
2. **Google Auth Platform → Branding**: app name "RFP Response Agent", your email as support and developer contact.
3. **Audience**: choose **External** and add your Google account as a test user. (Later, click **Publish app** so anyone can sign in; with only non-sensitive permissions, no review is needed.)
4. **Data Access → Add or remove scopes**: add `.../auth/drive.file`, `openid` and `.../auth/userinfo.email`.
5. **Clients → Create client → Web application**. Under **Authorized redirect URIs** add `http://localhost:8501` (and your Streamlit Cloud URL when you deploy). Create it and download the JSON.
6. Rename the file `google_oauth_client.json` and move it into this folder. It's in `.gitignore`, so it never goes to GitHub.
7. In `.env`: `GOOGLE_OAUTH_CLIENT_FILE=google_oauth_client.json` and `GOOGLE_OAUTH_REDIRECT_URI=http://localhost:8501`.

### Filling an RFP that's already a Google Sheet

Choose **Choose from Google Drive** in step 2. Google's file picker opens on your spreadsheets; selecting the RFP gives the agent access to that one file (still under `drive.file`, so no extra permission). The agent writes answers into the sheet's own response column, shades and annotates each answered cell, adds a Review Tracker tab, and leaves any rows the team already answered untouched.

### Connecting the knowledge base from Google Drive

Choose **Connect your Google Drive** in step 3, open the knowledge base folder in Google's picker, select its files and click **Select**. The agent reads those files fresh from Drive every time you click **Draft Responses**, so edits made in Drive are always used. Google Docs, Sheets and Slides are exported automatically; uploaded PDF, Word, Excel, CSV, Markdown and text files are downloaded and read.

The app selects files rather than a whole folder on purpose: with the narrow `drive.file` permission, selecting a folder only grants access to the folder itself, not the files inside it. A new file added to the folder later is included after **Reconnect files**. In production, this would become a background sync into a search index.

Extra setup for both Google Drive options:

1. **APIs & Services → Library**: enable the **Google Picker API**.
2. **APIs & Services → Credentials → Create credentials → API key**. Edit the key, and under **API restrictions** choose **Restrict key** and select the Google Picker API and the Google Drive API.
3. In `.env`: `GOOGLE_PICKER_API_KEY=` followed by the key.

On Streamlit Cloud, put `client_id`, `client_secret`, `redirect_uri` (the app's URL) and `picker_api_key` in the app's secrets under `[google_oauth]` instead.

Without sign-in set up, the app still works and offers the results as an .xlsx download.

## Evaluate

```
python scripts/evaluate.py            # answer the sample RFP and score it
python scripts/evaluate.py --rescore  # re-score the latest run without re-answering
python scripts/evaluate.py --save-sample  # also save the run as the app's saved sample run
```

Scores against `data/eval/answer_key.csv`:

- **Flag recall:** share of risky rows (conflicts, stale or partial info, no answer) sent to review
- **False confidence:** risky rows marked high. The number that matters most.
- **Over-flagging:** answerable rows sent to review
- **Answer correctness:** high-confidence rows containing every key fact (graded by a small Claude model)
- **Citation correctness:** answers citing an expected source

Each run is saved in `data/eval/runs/` with the answers, a scorecard and the filled RFP.
