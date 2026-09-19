from __future__ import annotations

import base64
import email
import json

import pytest

from daily_digest import send

TOKEN_INFO = {
    "token": "dummy-access-token",
    "refresh_token": "dummy-refresh-token",
    "token_uri": "https://oauth2.googleapis.com/token",
    "client_id": "dummy-client-id.apps.googleusercontent.com",
    "client_secret": "dummy-client-secret",
    "scopes": send.SCOPES,
}


def test_token_loaded_from_env_json(monkeypatch):
    monkeypatch.setenv("GMAIL_TOKEN_JSON", json.dumps(TOKEN_INFO))
    info, from_env = send.load_token_info()
    assert from_env and info["refresh_token"] == "dummy-refresh-token"


def test_token_loaded_from_json_file(monkeypatch, tmp_path):
    path = tmp_path / "gmail_token.json"
    path.write_text(json.dumps(TOKEN_INFO), encoding="utf-8")
    monkeypatch.setenv("GMAIL_TOKEN_PATH", str(path))
    info, from_env = send.load_token_info()
    assert not from_env and info["client_id"].startswith("dummy-client-id")


def test_missing_token_raises_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setenv("GMAIL_TOKEN_PATH", str(tmp_path / "nope.json"))
    with pytest.raises(FileNotFoundError, match="--authorize-gmail"):
        send.load_token_info()


def test_token_json_round_trips_through_google_credentials():
    from google.oauth2.credentials import Credentials
    creds = Credentials.from_authorized_user_info(TOKEN_INFO, send.SCOPES)
    again = json.loads(creds.to_json())
    assert again["refresh_token"] == "dummy-refresh-token"
    assert again["client_secret"] == "dummy-client-secret"


def test_build_message_is_multipart_with_both_bodies():
    body = send.build_message(to="reader@example.com", subject="Digest - Jan 15",
                              html="<p>Hello</p>", plaintext="Hello")
    msg = email.message_from_bytes(base64.urlsafe_b64decode(body["raw"]))
    assert msg["To"] == "reader@example.com" and msg["Subject"] == "Digest - Jan 15"
    assert [p.get_content_type() for p in msg.get_payload()] == ["text/plain", "text/html"]


def test_no_pickle_anywhere_in_the_package():
    from daily_digest.config import REPO_ROOT
    for path in (REPO_ROOT / "daily_digest").glob("*.py"):
        assert "import pickle" not in path.read_text(encoding="utf-8"), path.name
