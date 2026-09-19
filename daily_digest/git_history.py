"""Collect recent commits from GitHub repos (REST API) and local checkouts (`git log`).

Returns the same item dicts as the news fetchers so commits go through the same
validation as everything else. Author names and emails are deliberately not collected.
Fails soft: any error for a repo logs a warning and contributes no items.
"""
from __future__ import annotations

import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .fetch import http_get

logger = logging.getLogger("digest.git")

GITHUB_API = "https://api.github.com"
MAX_COMMITS_PER_REPO = 10
_SEP = "\x1f"


def _since(now: datetime | None, hours: int) -> datetime:
    return (now or datetime.now(UTC)) - timedelta(hours=hours)


def _commit_item(repo: str, sha: str, message: str, date: str | None, url: str) -> dict:
    subject = (message.splitlines() or [""])[0].strip()
    return {
        "title": f"{repo}: {subject}",
        "url": url,
        "summary": "",
        "image_url": None,
        "published_at": date,
        "source_id": f"git:{repo}",
        "source_name": repo,
        "sha": sha[:7],
    }


def github_commits(repo: str, *, now: datetime | None = None, hours: int = 24,
                   token: str | None = None) -> list[dict]:
    """Commits on the default branch of `owner/name` in the last `hours`.

    Works unauthenticated for public repos (60 requests/hour per IP). A token from
    GITHUB_TOKEN raises the limit and allows private repos.
    """
    token = token or os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    since = _since(now, hours).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"{GITHUB_API}/repos/{repo}/commits?since={since}&per_page={MAX_COMMITS_PER_REPO}"
    r = http_get(url, headers=headers)
    if not r:
        return []
    try:
        data = r.json()
    except ValueError:
        logger.warning("github: non-JSON response for %s", repo)
        return []
    if not isinstance(data, list):
        logger.warning("github: unexpected response shape for %s", repo)
        return []
    items = []
    for c in data:
        commit = c.get("commit") or {}
        sha, html_url = c.get("sha"), c.get("html_url")
        if not sha or not html_url or not commit.get("message"):
            continue
        date = (commit.get("author") or {}).get("date")
        items.append(_commit_item(repo, sha, commit["message"], date, html_url))
    return items


def local_commits(path: str | Path, *, hours: int = 24) -> list[dict]:
    """Commits in a local checkout in the last `hours`, via `git log`."""
    path = Path(path).expanduser().resolve()
    if not (path / ".git").exists():
        logger.warning("local git: %s is not a git checkout; skipping", path)
        return []
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "log", f"--since={hours} hours ago",
             f"--max-count={MAX_COMMITS_PER_REPO}", f"--pretty=format:%H{_SEP}%aI{_SEP}%s"],
            capture_output=True, text=True, encoding="utf-8", timeout=20, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("local git: `git log` failed in %s: %s", path, e)
        return []
    items = []
    for line in out.splitlines():
        parts = line.split(_SEP)
        if len(parts) != 3:
            continue
        sha, date, subject = parts
        # Local commits have no public URL. A stable pseudo-URL keeps them checkable.
        items.append(_commit_item(path.name, sha, subject, date, f"git://{path.name}/{sha}"))
    return items


def collect(config: dict, *, now: datetime | None = None) -> list[dict]:
    """Collect commits for every configured repo. `config` is the `git` block of sources.yaml.

    DIGEST_GITHUB_REPOS and DIGEST_LOCAL_REPOS (comma separated) override the file.
    """
    hours = int(config.get("hours", 24))
    repos = _env_list("DIGEST_GITHUB_REPOS") or config.get("github_repos") or []
    paths = _env_list("DIGEST_LOCAL_REPOS") or config.get("local_paths") or []
    items: list[dict] = []
    for repo in repos:
        try:
            found = github_commits(repo, now=now, hours=hours)
        except Exception as e:
            logger.exception("github collector crashed for %s: %s", repo, e)
            found = []
        logger.info("git: %s -> %d commit(s)", repo, len(found))
        items.extend(found)
    for p in paths:
        try:
            found = local_commits(p, hours=hours)
        except Exception as e:
            logger.exception("local git collector crashed for %s: %s", p, e)
            found = []
        logger.info("git: %s -> %d commit(s)", p, len(found))
        items.extend(found)
    return items


def _env_list(name: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, "").split(",") if v.strip()]
