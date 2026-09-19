"""Check the model's reply against a schema and against what was actually fetched.

The model returns a plan: which fetched items to include, in what order, with a short
summary each. `ground()` enforces that the plan only refers to fetched items:

* an item whose URL was not fetched for that section is dropped,
* a section that ends up with no items is dropped,
* titles, image URLs and source names are always taken from the fetched item, never
  from the model.

What this does not check: the wording of the model-written summaries.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

import jsonschema

logger = logging.getLogger("digest.validate")

SECTION_IDS = ["whats_new", "community", "things_to_know", "newsletters", "wins"]
MAX_SUMMARY_CHARS = 400

PLAN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sections"],
    "properties": {
        "headline_url": {"type": ["string", "null"]},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "items"],
                "properties": {
                    "id": {"type": "string", "enum": SECTION_IDS},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["url", "title", "summary"],
                            "properties": {
                                "url": {"type": "string", "minLength": 1},
                                "title": {"type": "string"},
                                "summary": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
    },
}


class PlanError(ValueError):
    """The model reply is not valid JSON or does not match PLAN_SCHEMA."""


@dataclass
class Dropped:
    items: list[dict] = field(default_factory=list)      # [{section, url, title, reason}]
    sections: list[dict] = field(default_factory=list)   # [{section, reason}]

    def __bool__(self) -> bool:
        return bool(self.items or self.sections)


def parse_plan(raw: str) -> dict:
    """Extract and schema-validate the JSON object in a model reply. Raises PlanError."""
    s = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, flags=re.DOTALL)
    if fence:
        s = fence.group(1)
    elif not s.startswith("{"):
        first, last = s.find("{"), s.rfind("}")
        if first != -1 and last > first:
            s = s[first:last + 1]
    try:
        data = json.loads(s)
    except json.JSONDecodeError as e:
        raise PlanError(f"reply is not valid JSON: {e}") from e
    try:
        jsonschema.validate(data, PLAN_SCHEMA)
    except jsonschema.ValidationError as e:
        raise PlanError(f"reply does not match schema: {e.message}") from e
    return data


def _norm(url: str) -> str:
    return (url or "").strip().rstrip("/")


def ground(plan: dict, fetched: dict[str, list[dict]]) -> tuple[dict, Dropped]:
    """Return a copy of `plan` containing only items that exist in `fetched`."""
    dropped = Dropped()
    out_sections: list[dict] = []
    seen: set[str] = set()

    for section in plan.get("sections", []):
        sid = section["id"]
        index = {_norm(i["url"]): i for i in fetched.get(sid, [])}
        if not index:
            dropped.sections.append({"section": sid, "reason": "no fetched items for section"})
            for it in section["items"]:
                dropped.items.append({"section": sid, "url": it["url"], "title": it["title"],
                                      "reason": "section has no fetched items"})
            continue
        kept: list[dict] = []
        for it in section["items"]:
            key = _norm(it["url"])
            src = index.get(key)
            if src is None:
                dropped.items.append({"section": sid, "url": it["url"], "title": it["title"],
                                      "reason": "url not in fetched input"})
                continue
            if key in seen:
                dropped.items.append({"section": sid, "url": it["url"], "title": it["title"],
                                      "reason": "duplicate"})
                continue
            seen.add(key)
            if it["title"].strip() != src["title"]:
                logger.info("title for %s replaced with the fetched title", src["url"])
            kept.append({**src, "summary": it["summary"].strip()[:MAX_SUMMARY_CHARS]})
        if kept:
            out_sections.append({"id": sid, "items": kept})
        else:
            dropped.sections.append({"section": sid, "reason": "no valid items left"})

    headline = _norm(plan.get("headline_url") or "")
    if headline and headline not in seen:
        dropped.items.append({"section": "headline", "url": plan["headline_url"], "title": "",
                              "reason": "headline url not among kept items"})
        headline = ""

    for d in dropped.items:
        logger.warning("dropped item [%s] %s (%s): %s",
                       d["section"], d["url"], d["title"], d["reason"])
    for d in dropped.sections:
        logger.warning("dropped section %s: %s", d["section"], d["reason"])
    return {"headline_url": headline or None, "sections": out_sections}, dropped


def fallback_plan(fetched: dict[str, list[dict]], *, per_section: int = 5) -> dict:
    """Deterministic plan used when the model is unavailable or its reply is unusable.

    Items appear in fetch order with the source's own summary text, truncated.
    """
    sections = []
    for sid in SECTION_IDS:
        items = fetched.get(sid) or []
        if items:
            sections.append({"id": sid, "items": [
                {"url": i["url"], "title": i["title"], "summary": (i.get("summary") or "")[:200]}
                for i in items[:per_section]
            ]})
    return {"headline_url": None, "sections": sections}
