"""Reads knowledge base files straight from the user's Google Drive.

The user selects the files once with Google's picker (which grants the app
access to exactly those files). Every time they click Draft Responses, the files
are read again, so edits made in Drive are always used.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .kb import SUPPORTED, Document, load_document

DRIVE = "https://www.googleapis.com/drive/v3/files"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Google's own formats are exported to a format the loader understands.
EXPORTS = {
    "application/vnd.google-apps.document": ("text/plain", ".txt"),
    "application/vnd.google-apps.spreadsheet": (XLSX, ".xlsx"),
    "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
}
# What the picker offers: Google Docs, Sheets and Slides, plus uploaded files the loader can read.
PICKER_MIME_TYPES = ",".join(list(EXPORTS) + [
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    XLSX, "application/pdf", "text/plain", "text/markdown", "text/csv", "text/x-markdown",
])


@dataclass
class DriveReadResult:
    docs: list[Document]
    skipped: list[str]   # "name: reason"


def read_files(creds, files: list[dict]) -> DriveReadResult:
    """files: [{"id", "name"}] as returned by the picker."""
    from google.auth.transport.requests import AuthorizedSession
    session = AuthorizedSession(creds)
    docs, skipped = [], []
    for f in files:
        name = f.get("name") or f["id"]
        try:
            meta = session.get(f"{DRIVE}/{f['id']}", params={"fields": "id,name,mimeType,trashed",
                                                              "supportsAllDrives": "true"}, timeout=30)
            if meta.status_code == 404:
                skipped.append(f"{name}: no longer available (deleted, or access was removed)")
                continue
            meta.raise_for_status()
            m = meta.json()
            name, mime = m["name"], m["mimeType"]
            if m.get("trashed"):
                skipped.append(f"{name}: in the trash")
                continue
            if mime in EXPORTS:
                export_mime, suffix = EXPORTS[mime]
                r = session.get(f"{DRIVE}/{f['id']}/export", params={"mimeType": export_mime}, timeout=60)
                fname = name + suffix
            else:
                suffix = Path(name).suffix.lower()
                if suffix not in SUPPORTED:
                    skipped.append(f"{name}: file type not supported")
                    continue
                r = session.get(f"{DRIVE}/{f['id']}", params={"alt": "media", "supportsAllDrives": "true"},
                                timeout=60)
                fname = name
            r.raise_for_status()
            doc = load_document(fname, r.content)
            doc.name = name  # cite the file by its name in Drive
            if not doc.text:
                skipped.append(f"{name}: no readable text")
                continue
            docs.append(doc)
        except Exception as e:  # one bad file shouldn't stop the rest
            skipped.append(f"{name}: couldn't be read ({str(e)[:120]})")
    return DriveReadResult(docs=docs, skipped=skipped)
