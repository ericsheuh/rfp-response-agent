"""Python side of the Google Picker component (see picker_component/index.html)."""
from __future__ import annotations

import os
from pathlib import Path

import streamlit.components.v1 as components

_component = components.declare_component("google_picker", path=str(Path(__file__).parent / "picker_component"))


def project_number(client_id: str) -> str:
    """OAuth client ids start with the Google Cloud project number, which the Picker needs as its app id."""
    return (client_id or "").split("-", 1)[0]


def picker_api_key(secrets_obj=None) -> str | None:
    try:
        if secrets_obj is not None and "google_oauth" in secrets_obj and "picker_api_key" in secrets_obj["google_oauth"]:
            return secrets_obj["google_oauth"]["picker_api_key"]
    except Exception:
        pass
    return os.getenv("GOOGLE_PICKER_API_KEY")


def google_picker(*, token: str, api_key: str, app_id: str, key: str, file_id: str | None = None,
                  label: str = "Choose from Google Drive", hint: str = "", title: str = "Select the RFP sheet",
                  view: str = "spreadsheets", multi: bool = False, mime_types: str = "",
                  include_folders: bool = False):
    """Shows a button that opens Google's file picker. Returns {"id", "name", "files": [{"id", "name",
    "mimeType"}]} once the user selects one or more files. Selecting a file is what gives the app
    access to it under the drive.file permission."""
    return _component(token=token, api_key=api_key, app_id=app_id, file_id=file_id or "", label=label,
                      hint=hint, title=title, view=view, multi=multi, mime_types=mime_types,
                      include_folders=include_folders, key=key, default=None)
