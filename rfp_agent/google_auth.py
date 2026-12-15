"""Sign in with Google, using only the narrow drive.file permission.

drive.file lets the app create files in the user's Drive and edit only the
files it created (or that the user picks for it). Google classifies it as
non-sensitive, so the app doesn't need Google's verification review to let
anyone sign in.

The flow is a standard OAuth web flow. Streamlit loses session state when the
browser comes back from Google, so the `state` value is signed with the client
secret instead of being stored in the session.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/drive.file",
]
STATE_MAX_AGE = 15 * 60  # seconds

# Google may list granted scopes in a different form than requested; don't treat that as an error.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")


def load_client_config(secrets_obj=None) -> dict | None:
    """Returns {"client_id", "client_secret", "redirect_uri"} or None if sign-in isn't set up.

    Hosted: Streamlit secrets, section [google_oauth].
    Local: GOOGLE_OAUTH_CLIENT_FILE (the JSON downloaded from Google Cloud) and
    GOOGLE_OAUTH_REDIRECT_URI (defaults to http://localhost:8501) in .env.
    """
    try:
        if secrets_obj is not None and "google_oauth" in secrets_obj:
            s = secrets_obj["google_oauth"]
            return {"client_id": s["client_id"], "client_secret": s["client_secret"],
                    "redirect_uri": s["redirect_uri"]}
    except Exception:
        pass
    path = os.getenv("GOOGLE_OAUTH_CLIENT_FILE")
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent.parent / p
    if not p.exists():
        return None
    raw = json.loads(p.read_text())
    web = raw.get("web") or raw.get("installed") or {}
    return {"client_id": web.get("client_id"), "client_secret": web.get("client_secret"),
            "redirect_uri": os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:8501")}


def _flow(cfg: dict):
    from google_auth_oauthlib.flow import Flow
    if cfg["redirect_uri"].startswith("http://localhost") or cfg["redirect_uri"].startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # plain http is only allowed for local testing
    client = {"web": {"client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                      "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                      "token_uri": "https://oauth2.googleapis.com/token",
                      "redirect_uris": [cfg["redirect_uri"]]}}
    flow = Flow.from_client_config(client, scopes=SCOPES, redirect_uri=cfg["redirect_uri"])
    # Confidential web client: the client secret proves who we are, so skip PKCE. (PKCE would need the
    # same random verifier on the way back, and Streamlit forgets it during the redirect.)
    flow.code_verifier = None
    flow.autogenerate_code_verifier = False
    return flow


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_state(cfg: dict, extra: str = "") -> str:
    """Signed state value. `extra` carries a little app state (the options the user had chosen)
    through the round trip to Google, since Streamlit forgets the session during the redirect."""
    extra_b64 = base64.urlsafe_b64encode(extra.encode()).decode().rstrip("=")
    payload = f"{int(time.time())}.{secrets.token_urlsafe(8).replace('.', '')}.{extra_b64}"
    raw = f"{payload}.{_sign(cfg['client_secret'], payload)}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def check_state(cfg: dict, state: str):
    """Returns the `extra` text if the state is genuine and recent, otherwise None."""
    try:
        raw = base64.urlsafe_b64decode(state + "=" * (-len(state) % 4)).decode()
        ts, nonce, extra_b64, sig = raw.split(".")
        if not hmac.compare_digest(sig, _sign(cfg["client_secret"], f"{ts}.{nonce}.{extra_b64}")):
            return None
        if time.time() - int(ts) >= STATE_MAX_AGE:
            return None
        return base64.urlsafe_b64decode(extra_b64 + "=" * (-len(extra_b64) % 4)).decode()
    except Exception:
        return None


def authorization_url(cfg: dict, extra: str = "") -> str:
    url, _ = _flow(cfg).authorization_url(
        state=make_state(cfg, extra), access_type="offline", prompt="select_account consent",
        include_granted_scopes="true",
    )
    return url


def exchange_code(cfg: dict, code: str, state: str):
    """Trades the code Google sent back for credentials. Returns (credentials, extra).
    Raises ValueError on a bad or expired state."""
    extra = check_state(cfg, state)
    if extra is None:
        raise ValueError("The sign-in link expired or was tampered with. Please sign in again.")
    flow = _flow(cfg)
    flow.fetch_token(code=code)
    return flow.credentials, extra


def user_email(creds) -> str:
    token = getattr(creds, "id_token", None)
    if not token:
        return ""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email", "")
    except Exception:
        return ""
