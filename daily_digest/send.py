"""Send the digest through the Gmail API using this project's own OAuth client.

The authorized-user token is stored as JSON (never pickle). It is read from, in order:

    GMAIL_TOKEN_JSON   the token JSON itself (for CI; put it in a repository secret)
    GMAIL_TOKEN_PATH   path to a token file (default: gmail_token.json)

Create the token once on a machine with a browser:

    python -m daily_digest --authorize-gmail

which needs the OAuth client file from Google Cloud Console at GMAIL_CREDENTIALS_PATH
(default: gmail_credentials.json). The token JSON contains the refresh token, client id
and client secret, so it is the only Gmail secret CI needs.
"""
from __future__ import annotations

import base64
import json
import logging
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

logger = logging.getLogger("digest.send")

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]


def _token_path() -> Path:
    return Path(os.environ.get("GMAIL_TOKEN_PATH", "gmail_token.json"))


def load_token_info() -> tuple[dict, bool]:
    """Return (token info, came_from_env). Raises FileNotFoundError if there is no token."""
    env = os.environ.get("GMAIL_TOKEN_JSON", "").strip()
    if env:
        return json.loads(env), True
    path = _token_path()
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")), False
    raise FileNotFoundError(
        f"No Gmail token: set GMAIL_TOKEN_JSON or create {path} with "
        "`python -m daily_digest --authorize-gmail`."
    )


def get_credentials():
    """Load credentials from JSON and refresh the access token if needed."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    info, from_env = load_token_info()
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not creds.valid:
        if not creds.refresh_token:
            raise RuntimeError("Gmail token has no refresh token; run --authorize-gmail again")
        creds.refresh(Request())
        if not from_env:
            _token_path().write_text(creds.to_json(), encoding="utf-8")
    return creds


def authorize() -> Path:
    """Run the browser consent flow and write the token JSON. Interactive; not for CI."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_path = Path(os.environ.get("GMAIL_CREDENTIALS_PATH", "gmail_credentials.json"))
    if not client_path.exists():
        raise FileNotFoundError(
            f"OAuth client file not found at {client_path}. Create a Desktop OAuth client in "
            "Google Cloud Console (APIs & Services > Credentials) and download its JSON."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(client_path), SCOPES)
    creds = flow.run_local_server(port=0)
    path = _token_path()
    path.write_text(creds.to_json(), encoding="utf-8")
    return path


def build_message(*, to: str, subject: str, html: str, plaintext: str | None = None) -> dict:
    """Build the Gmail API request body."""
    msg = MIMEMultipart("alternative")
    msg["To"] = to
    msg["Subject"] = subject
    if plaintext:
        msg.attach(MIMEText(plaintext, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    return {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}


def send_via_gmail(*, to: str, subject: str, html: str, plaintext: str | None = None) -> str:
    """Send the email. Returns the Gmail message id."""
    from googleapiclient.discovery import build

    service = build("gmail", "v1", credentials=get_credentials(), cache_discovery=False)
    body = build_message(to=to, subject=subject, html=html, plaintext=plaintext)
    result = service.users().messages().send(userId="me", body=body).execute()
    return result.get("id", "")
