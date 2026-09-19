"""Collect yesterday's token usage and cost from the Anthropic Admin API.

STATUS: experimental. Request and response shapes follow the published reference for

    GET /v1/organizations/usage_report/messages
    GET /v1/organizations/cost_report

(https://platform.claude.com/docs/en/api/admin-api), and the parser is tested against
fixtures copied from that reference. It has not been run against a live admin key.

Requires an admin key (sk-ant-admin...) in ANTHROPIC_ADMIN_KEY. Without one, or on any
error, `collect()` returns None and the usage section is left out of the digest.
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx

logger = logging.getLogger("digest.usage")

API_BASE = "https://api.anthropic.com"
USAGE_PATH = "/v1/organizations/usage_report/messages"
COST_PATH = "/v1/organizations/cost_report"
ADMIN_KEY_ENV = ("ANTHROPIC_ADMIN_KEY", "ANTHROPIC_ADMIN_API_KEY")
MAX_PAGES = 5


def _admin_key() -> str | None:
    for name in ADMIN_KEY_ENV:
        if os.environ.get(name):
            return os.environ[name]
    return None


def _get_pages(path: str, params: list[tuple[str, str]], key: str) -> list[dict]:
    """Fetch every page of a report. Raises on HTTP errors; the caller handles them."""
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    buckets: list[dict] = []
    page: str | None = None
    for _ in range(MAX_PAGES):
        query = params + ([("page", page)] if page else [])
        r = httpx.get(API_BASE + path, params=query, headers=headers, timeout=20.0)
        r.raise_for_status()
        body = r.json()
        buckets.extend(body.get("data") or [])
        page = body.get("next_page")
        if not body.get("has_more") or not page:
            break
    return buckets


def summarize_usage(buckets: list[dict]) -> dict:
    """Reduce usage report buckets to per-model rows and totals."""
    models: dict[str, dict[str, int]] = {}
    for bucket in buckets:
        for row in bucket.get("results") or []:
            name = row.get("model") or "unknown"
            m = models.setdefault(name, {"input_tokens": 0, "cache_read_tokens": 0,
                                         "cache_write_tokens": 0, "output_tokens": 0})
            cache = row.get("cache_creation") or {}
            m["input_tokens"] += int(row.get("uncached_input_tokens") or 0)
            m["cache_read_tokens"] += int(row.get("cache_read_input_tokens") or 0)
            m["cache_write_tokens"] += int(cache.get("ephemeral_1h_input_tokens") or 0)
            m["cache_write_tokens"] += int(cache.get("ephemeral_5m_input_tokens") or 0)
            m["output_tokens"] += int(row.get("output_tokens") or 0)
    rows = [{"model": k, **v} for k, v in sorted(models.items())]
    totals = {f: sum(r[f] for r in rows) for f in
              ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")}
    return {"models": rows, "totals": totals}


def summarize_cost(buckets: list[dict]) -> float | None:
    """Sum the cost report. `amount` is a decimal string in cents; returns USD."""
    total = Decimal(0)
    found = False
    for bucket in buckets:
        for row in bucket.get("results") or []:
            if row.get("currency", "USD") != "USD":
                continue
            try:
                total += Decimal(str(row.get("amount")))
                found = True
            except (InvalidOperation, TypeError):
                continue
    return float(round(total / 100, 2)) if found else None


def collect(*, now: datetime | None = None) -> dict | None:
    """Usage for the previous UTC day, or None if unavailable for any reason."""
    key = _admin_key()
    if not key:
        logger.info("usage: no ANTHROPIC_ADMIN_KEY set; skipping usage section")
        return None
    end = (now or datetime.now(UTC)).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=1)
    window = [("starting_at", start.strftime("%Y-%m-%dT%H:%M:%SZ")),
              ("ending_at", end.strftime("%Y-%m-%dT%H:%M:%SZ")),
              ("bucket_width", "1d")]
    try:
        summary = summarize_usage(_get_pages(USAGE_PATH, window + [("group_by[]", "model")], key))
    except Exception as e:
        logger.warning("usage: usage report failed: %s: %s", type(e).__name__, e)
        return None
    if not summary["models"]:
        logger.info("usage: report returned no rows; skipping usage section")
        return None
    try:
        summary["cost_usd"] = summarize_cost(_get_pages(COST_PATH, window, key))
    except Exception as e:  # cost is optional; token counts alone are still useful
        logger.warning("usage: cost report failed: %s: %s", type(e).__name__, e)
        summary["cost_usd"] = None
    summary["period_start"] = start.date().isoformat()
    return summary
