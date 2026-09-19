from __future__ import annotations

import json
import os
import subprocess

import pytest
from conftest import NOW, FakeResponse, fixture_text

from daily_digest import git_history, usage

# --- git history ---

def test_github_commits_parsed_from_api_fixture(serve):
    serve("github_commits.json")
    items = git_history.github_commits("example-org/sample-repo", now=NOW)
    assert [i["title"] for i in items] == [
        "example-org/sample-repo: Add retry with backoff to the feed fetcher",
        "example-org/sample-repo: Fix off-by-one in the recency window",
    ]
    assert items[0]["sha"] == "3f9c2ab"
    assert "author" not in json.dumps(items).lower()  # no names or emails collected


def test_github_request_uses_since_window_and_token(monkeypatch):
    seen = {}

    def fake_get(url, **kwargs):
        seen["url"], seen["headers"] = url, kwargs.get("headers")
        return None

    monkeypatch.setattr(git_history, "http_get", fake_get)
    assert git_history.github_commits("example-org/sample-repo", now=NOW, token="t0ken") == []
    assert "since=2026-01-14T05:00:00Z" in seen["url"]
    assert seen["headers"]["Authorization"] == "Bearer t0ken"


def test_github_unexpected_shape_returns_empty(monkeypatch):
    monkeypatch.setattr(git_history, "http_get",
                        lambda url, **kw: FakeResponse('{"message": "rate limited"}'))
    assert git_history.github_commits("example-org/sample-repo", now=NOW) == []


def _commit(repo, message, date=None):
    env = dict(os.environ)
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    (repo / f"{abs(hash(message))}.txt").write_text(message)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "-c", "commit.gpgsign=false", "commit", "-q", "-m", message],
        check=True, capture_output=True, env=env)


def test_local_commits_reads_a_real_repo_and_applies_the_window(tmp_path):
    repo = tmp_path / "sample-repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    _commit(repo, "Old change", date="2001-01-01T00:00:00+00:00")
    _commit(repo, "Add the first file")
    items = git_history.local_commits(repo)
    assert [i["title"] for i in items] == ["sample-repo: Add the first file"]
    assert items[0]["url"].startswith("git://sample-repo/")


def test_local_commits_on_a_non_repo_returns_empty(tmp_path):
    assert git_history.local_commits(tmp_path) == []
    assert git_history.local_commits(tmp_path / "missing") == []


def test_collect_survives_a_crashing_collector(monkeypatch):
    def explode(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(git_history, "github_commits", explode)
    assert git_history.collect({"github_repos": ["example-org/sample-repo"]}, now=NOW) == []


def test_collect_env_override(monkeypatch):
    monkeypatch.setenv("DIGEST_GITHUB_REPOS", "example-org/one, example-org/two")
    asked = []
    monkeypatch.setattr(git_history, "github_commits",
                        lambda repo, **kw: asked.append(repo) or [])
    git_history.collect({"github_repos": ["example-org/ignored"]}, now=NOW)
    assert asked == ["example-org/one", "example-org/two"]


# --- usage (Admin API): parser tested against the documented response shapes only ---

def test_summarize_usage_groups_by_model():
    buckets = json.loads(fixture_text("usage_report.json"))["data"]
    out = usage.summarize_usage(buckets)
    assert out["models"] == [
        {"model": "example-model-large", "input_tokens": 2000, "cache_read_tokens": 250,
         "cache_write_tokens": 400, "output_tokens": 600},
        {"model": "example-model-small", "input_tokens": 1000, "cache_read_tokens": 0,
         "cache_write_tokens": 0, "output_tokens": 250},
    ]
    assert out["totals"]["output_tokens"] == 850


def test_summarize_cost_converts_cents_to_usd():
    buckets = json.loads(fixture_text("cost_report.json"))["data"]
    assert usage.summarize_cost(buckets) == pytest.approx(3.42)
    assert usage.summarize_cost([]) is None


def test_usage_without_admin_key_is_none():
    assert usage.collect(now=NOW) is None


def _fake_pages(path, params, key):
    name = "usage_report.json" if path == usage.USAGE_PATH else "cost_report.json"
    return json.loads(fixture_text(name))["data"]


def test_usage_request_window_and_result(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_ADMIN_KEY", "dummy-admin-key")
    calls = []

    def recording(path, params, key):
        calls.append((path, dict(params)))
        return _fake_pages(path, params, key)

    monkeypatch.setattr(usage, "_get_pages", recording)
    out = usage.collect(now=NOW)
    assert out["period_start"] == "2026-01-14" and out["cost_usd"] == pytest.approx(3.42)
    _, params = calls[0]
    assert params["starting_at"] == "2026-01-14T00:00:00Z"
    assert params["ending_at"] == "2026-01-15T00:00:00Z"
    assert params["group_by[]"] == "model"


def test_usage_api_error_is_none(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_ADMIN_KEY", "dummy-admin-key")

    def explode(*a, **k):
        raise ConnectionError("api down")

    monkeypatch.setattr(usage, "_get_pages", explode)
    assert usage.collect(now=NOW) is None


def test_usage_survives_cost_report_failure(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_ADMIN_KEY", "dummy-admin-key")

    def pages(path, params, key):
        if path == usage.COST_PATH:
            raise ConnectionError("cost endpoint down")
        return _fake_pages(path, params, key)

    monkeypatch.setattr(usage, "_get_pages", pages)
    out = usage.collect(now=NOW)
    assert out["cost_usd"] is None and out["totals"]["input_tokens"] == 3000
