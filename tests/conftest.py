from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 1, 15, 5, 0, tzinfo=UTC)


class FakeResponse:
    def __init__(self, text: str):
        self.text = text

    def json(self):
        return json.loads(self.text)


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def serve(monkeypatch):
    """Make fetch.http_get (and git_history.http_get) return a saved fixture."""
    def _serve(name: str | None):
        def fake_get(url, **kwargs):
            return FakeResponse(fixture_text(name)) if name else None
        monkeypatch.setattr("daily_digest.fetch.http_get", fake_get)
        monkeypatch.setattr("daily_digest.git_history.http_get", fake_get)
    return _serve


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any real HTTP call in a test is a bug. Also clear env vars that change behaviour."""
    def boom(*args, **kwargs):
        raise AssertionError("network access attempted in a test")
    monkeypatch.setattr("httpx.get", boom)
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_ADMIN_KEY", "ANTHROPIC_ADMIN_API_KEY",
                "GITHUB_TOKEN", "DIGEST_GITHUB_REPOS", "DIGEST_LOCAL_REPOS",
                "GMAIL_TOKEN_JSON", "GMAIL_TOKEN_PATH"):
        monkeypatch.delenv(var, raising=False)
