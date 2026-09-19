"""Paths and config loading. The package runs from a repository checkout."""
from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCES_PATH = REPO_ROOT / "config" / "sources.yaml"
TIPS_PATH = REPO_ROOT / "config" / "tips_pool.yaml"
PROMPT_PATH = REPO_ROOT / "prompts" / "daily_digest_prompt.md"
OFFLINE_FETCHED_PATH = REPO_ROOT / "fixtures" / "fetched.json"
OFFLINE_MODEL_RESPONSE_PATH = REPO_ROOT / "fixtures" / "model_response.json"


def load_config(path: Path = SOURCES_PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_sources(config: dict) -> list[dict]:
    """The `sources` list, minus entries marked `enabled: false`."""
    return [s for s in config.get("sources", []) if s.get("enabled", True)]


def load_tips(path: Path = TIPS_PATH) -> list[dict]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else []
