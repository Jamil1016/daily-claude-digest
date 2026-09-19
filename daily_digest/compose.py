"""Compose the digest: ask Claude for a plan, validate it, render it.

Flow:
    1. Drop empty sections, so the model never sees a section it could be tempted to fill.
    2. Ask the model for a JSON plan (which items, what order, one summary each).
    3. Parse + schema-check. On failure retry once. On second failure, or if the API call
       itself fails, use the deterministic fallback plan.
    4. Ground the plan against the fetched items (validate.ground), logging what was dropped.
    5. Render HTML and plaintext in code (render.py).
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from .config import PROMPT_PATH
from .render import render_html, render_plaintext
from .validate import PLAN_SCHEMA, Dropped, PlanError, fallback_plan, ground, parse_plan

logger = logging.getLogger("digest.compose")

DEFAULT_MODEL = os.environ.get("CLAUDE_DIGEST_MODEL", "claude-sonnet-4-6")
MAX_TOKENS = 4096
MAX_ATTEMPTS = 2

# (system_prompt, user_message) -> raw model text
ModelCall = Callable[[str, str], str]


@dataclass
class Digest:
    subject: str
    html: str
    plaintext: str
    composed_by: str                      # "model", "sample" (offline demo) or "fallback"
    sections_present: list[str] = field(default_factory=list)
    tip_id: str | None = None
    dropped: Dropped = field(default_factory=Dropped)


def anthropic_call(model: str = DEFAULT_MODEL, api_key: str | None = None) -> ModelCall:
    """Build a ModelCall backed by the Anthropic Messages API."""
    from anthropic import Anthropic

    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    client = Anthropic(api_key=key)

    def call(system: str, user: str) -> str:
        response = client.messages.create(
            model=model, max_tokens=MAX_TOKENS, system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in response.content if getattr(b, "type", "") == "text")

    return call


def pick_tip(tips: list[dict], day: date) -> dict | None:
    """Rotate through the pool by date: deterministic, no repeat until the pool wraps."""
    tips = [t for t in tips if t.get("id") and t.get("title")]
    return tips[day.toordinal() % len(tips)] if tips else None


def build_user_message(fetched: dict[str, list[dict]], date_label: str) -> str:
    """Serialize the non-empty sections for the model."""
    payload = {
        sid: [{k: i.get(k) for k in ("url", "title", "summary", "source_name",
                                     "published_at", "score") if i.get(k) is not None}
              for i in items]
        for sid, items in fetched.items()
    }
    return (
        f"Digest date: {date_label}\n\n"
        "Fetched items, grouped by section id. These are the only items that exist.\n\n"
        f"```json\n{json.dumps(payload, indent=2, ensure_ascii=False)}\n```\n\n"
        "Reply with one raw JSON object matching this JSON Schema, and nothing else:\n\n"
        f"```json\n{json.dumps(PLAN_SCHEMA)}\n```"
    )


def _plan_from_model(call: ModelCall, system: str, user: str) -> dict | None:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return parse_plan(call(system, user))
        except PlanError as e:
            logger.warning("model reply rejected (attempt %d/%d): %s", attempt, MAX_ATTEMPTS, e)
        except Exception as e:
            logger.warning("model call failed (attempt %d/%d): %s: %s",
                           attempt, MAX_ATTEMPTS, type(e).__name__, e)
    return None


def compose(*, day: date, fetched: dict[str, list[dict]], tips: list[dict] | None = None,
            usage: dict | None = None, call_model: ModelCall | None = None,
            model_label: str = "model") -> Digest:
    """Build the digest. Never raises because of the model: it falls back instead."""
    date_label = day.strftime("%b %d, %Y")
    fetched = {sid: items for sid, items in fetched.items() if items}

    plan = None
    if fetched and call_model is not None:
        system = PROMPT_PATH.read_text(encoding="utf-8")
        plan = _plan_from_model(call_model, system, build_user_message(fetched, date_label))
    composed_by = model_label
    if plan is None:
        if fetched:
            logger.warning("using the deterministic fallback template")
        plan = fallback_plan(fetched)
        composed_by = "fallback"

    plan, dropped = ground(plan, fetched)
    tip = pick_tip(tips or [], day)
    kwargs = {"plan": plan, "date_label": date_label, "tip": tip, "usage": usage}
    present = [s["id"] for s in plan["sections"]]
    present += ["tip"] if tip else []
    present += ["usage"] if usage else []
    return Digest(
        subject=f"Daily Claude Digest - {date_label}",
        html=render_html(**kwargs, composed_by=composed_by),
        plaintext=render_plaintext(**kwargs),
        composed_by=composed_by,
        sections_present=present,
        tip_id=tip.get("id") if tip else None,
        dropped=dropped,
    )
