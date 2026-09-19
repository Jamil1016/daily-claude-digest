"""Command line entry point.

    python -m daily_digest --offline --dry-run --save out.html   # no network, no keys
    python -m daily_digest --dry-run --save out.html             # live fetch + Claude
    python -m daily_digest --send                                # live run, send via Gmail
    python -m daily_digest --authorize-gmail                     # one-time OAuth consent

Environment (all optional except where noted; a .env file in the repo root is loaded):

    ANTHROPIC_API_KEY     Claude API key. Without it the fallback template is used.
    CLAUDE_DIGEST_MODEL   Model override (default: claude-sonnet-4-6).
    DIGEST_RECIPIENT      Recipient address. Required for --send unless --to is given.
    GMAIL_TOKEN_JSON / GMAIL_TOKEN_PATH / GMAIL_CREDENTIALS_PATH   See send.py.
    ANTHROPIC_ADMIN_KEY   Admin key for the usage section (experimental).
    GITHUB_TOKEN          Optional, raises GitHub API rate limits.
    DIGEST_GITHUB_REPOS / DIGEST_LOCAL_REPOS   Comma separated overrides for the git block.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from dotenv import load_dotenv

from . import git_history, usage
from .compose import DEFAULT_MODEL, ModelCall, anthropic_call, compose
from .config import (
    OFFLINE_FETCHED_PATH,
    OFFLINE_MODEL_RESPONSE_PATH,
    REPO_ROOT,
    load_config,
    load_sources,
    load_tips,
)
from .fetch import fetch_all

log = logging.getLogger("digest.main")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="daily_digest", description="Daily Claude Digest")
    ap.add_argument("--dry-run", action="store_true", help="compose and print, do not send")
    ap.add_argument("--send", action="store_true", help="send through Gmail")
    ap.add_argument("--offline", action="store_true",
                    help="use fixtures/ instead of the network and the Claude API")
    ap.add_argument("--to", default=None, help="recipient (default: $DIGEST_RECIPIENT)")
    ap.add_argument("--date", default=None, help="digest date, YYYY-MM-DD (default: today UTC)")
    ap.add_argument("--save", default=None, help="write the HTML to this path")
    ap.add_argument("--limit-sources", type=int, default=None, help="fetch only the first N")
    ap.add_argument("--authorize-gmail", action="store_true",
                    help="run the one-time Gmail OAuth consent flow and exit")
    args = ap.parse_args(argv)
    if not (args.dry_run or args.send or args.authorize_gmail):
        ap.error("specify --dry-run, --send or --authorize-gmail")
    if args.offline and args.send:
        ap.error("--offline renders dummy fixture content and cannot be combined with --send")
    return args


def _collect_live(args: argparse.Namespace) -> tuple[dict, dict | None, ModelCall | None]:
    config = load_config()
    sources = load_sources(config)
    if args.limit_sources:
        sources = sources[: args.limit_sources]
    log.info("fetching %d source(s)", len(sources))
    fetched = fetch_all(sources)

    commits = git_history.collect(config.get("git") or {})
    if commits:
        fetched["wins"] = commits
    usage_stats = usage.collect()

    call: ModelCall | None = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        call = anthropic_call(DEFAULT_MODEL)
    else:
        log.warning("ANTHROPIC_API_KEY is not set; the fallback template will be used")
    return fetched, usage_stats, call


def _collect_offline() -> tuple[dict, dict | None, ModelCall, date]:
    data = json.loads(OFFLINE_FETCHED_PATH.read_text(encoding="utf-8"))
    canned = OFFLINE_MODEL_RESPONSE_PATH.read_text(encoding="utf-8")
    log.info("offline: using %s and %s", OFFLINE_FETCHED_PATH.name,
             OFFLINE_MODEL_RESPONSE_PATH.name)
    return (data["sections"], data.get("usage"), lambda _system, _user: canned,
            date.fromisoformat(data["date"]))


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, datefmt="%H:%M:%S",
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    load_dotenv(REPO_ROOT / ".env")
    args = _parse_args(argv)

    if args.authorize_gmail:
        from .send import authorize
        print(f"Token written to {authorize()}")
        return 0

    day = datetime.now(UTC).date()
    label = "sample" if args.offline else "model"
    if args.offline:
        fetched, usage_stats, call, day = _collect_offline()
    else:
        fetched, usage_stats, call = _collect_live(args)
    if args.date:
        day = date.fromisoformat(args.date)

    total = sum(len(v) for v in fetched.values())
    log.info("collected %d item(s) in %d section(s): %s", total, len(fetched), sorted(fetched))

    digest = compose(day=day, fetched=fetched, tips=load_tips(), usage=usage_stats,
                     call_model=call, model_label=label)
    log.info("composed by %s: sections=%s, dropped %d item(s) and %d section(s), html=%d chars",
             digest.composed_by, digest.sections_present, len(digest.dropped.items),
             len(digest.dropped.sections), len(digest.html))

    if args.save:
        Path(args.save).write_text(digest.html, encoding="utf-8", newline="\n")
        log.info("wrote HTML to %s", args.save)

    if args.dry_run:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="replace")
        print(f"\nSUBJECT: {digest.subject}\n")
        print(digest.plaintext)

    if args.send:
        to = args.to or os.environ.get("DIGEST_RECIPIENT")
        if not to:
            log.error("no recipient: pass --to or set DIGEST_RECIPIENT")
            return 2
        from .send import send_via_gmail
        try:
            msg_id = send_via_gmail(to=to, subject=digest.subject, html=digest.html,
                                    plaintext=digest.plaintext)
        except Exception as e:
            log.exception("send failed: %s", e)
            return 3
        log.info("sent (gmail message id: %s)", msg_id)
    return 0
