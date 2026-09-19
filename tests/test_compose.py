from __future__ import annotations

import json
import logging
from datetime import date

import pytest

from daily_digest import cli, compose, validate
from daily_digest.config import OFFLINE_FETCHED_PATH, OFFLINE_MODEL_RESPONSE_PATH

DAY = date(2026, 1, 15)
INVENTED_URL = "https://news.example.com/2026/01/surprise-acquisition"


@pytest.fixture
def fetched():
    return json.loads(OFFLINE_FETCHED_PATH.read_text(encoding="utf-8"))["sections"]


@pytest.fixture
def canned():
    """The saved model reply used by --offline. It contains one invented item on purpose."""
    return OFFLINE_MODEL_RESPONSE_PATH.read_text(encoding="utf-8")


def plan_for(url, title="Some title", section="whats_new"):
    return {"sections": [{"id": section,
                          "items": [{"url": url, "title": title, "summary": "A summary."}]}]}


# --- schema ---

def test_parse_plan_accepts_raw_fenced_and_wrapped_json(canned):
    assert validate.parse_plan(canned)["sections"]
    assert validate.parse_plan(f"```json\n{canned}\n```")["sections"]
    assert validate.parse_plan(f"Here is the plan:\n{canned}\nDone.")["sections"]


@pytest.mark.parametrize("bad", [
    "",
    "I could not produce a digest today.",
    '{"sections": [{"id": "whats_new", "items": [{"url": "https://x.example.com"',  # truncated
    '{"sections": "none"}',
    '{"sections": [{"id": "made_up_section", "items": []}]}',
    '{"sections": [{"id": "whats_new", "items": [{"url": "https://x.example.com"}]}]}',
    '{"sections": [], "html": "<p>extra field</p>"}',
])
def test_parse_plan_rejects_invalid_replies(bad):
    with pytest.raises(validate.PlanError):
        validate.parse_plan(bad)


# --- grounding: nothing the model invents survives ---

def test_invented_item_is_dropped_and_logged(fetched, canned, caplog):
    with caplog.at_level(logging.WARNING, logger="digest.validate"):
        plan, dropped = validate.ground(validate.parse_plan(canned), fetched)
    kept_urls = [i["url"] for s in plan["sections"] for i in s["items"]]
    assert INVENTED_URL not in kept_urls
    assert len(kept_urls) == 8
    assert INVENTED_URL in [d["url"] for d in dropped.items]
    assert INVENTED_URL in caplog.text


def test_section_with_no_fetched_items_is_dropped(fetched, canned):
    plan, dropped = validate.ground(validate.parse_plan(canned), fetched)
    assert "newsletters" not in [s["id"] for s in plan["sections"]]
    assert {"section": "newsletters", "reason": "no fetched items for section"} in dropped.sections


def test_section_left_with_no_valid_items_is_dropped(fetched):
    plan, dropped = validate.ground(plan_for(INVENTED_URL), fetched)
    assert plan["sections"] == []
    assert dropped.sections == [{"section": "whats_new", "reason": "no valid items left"}]


def test_item_moved_to_another_section_is_dropped(fetched):
    url = fetched["community"][0]["url"]
    plan, dropped = validate.ground(plan_for(url, section="whats_new"), fetched)
    assert plan["sections"] == [] and dropped.items[0]["reason"] == "url not in fetched input"


def test_invented_title_is_replaced_with_the_fetched_title(fetched):
    src = fetched["whats_new"][0]
    plan, dropped = validate.ground(plan_for(src["url"], title="SHOCKING: totally new title"),
                                    fetched)
    item = plan["sections"][0]["items"][0]
    assert item["title"] == src["title"] and item["source_name"] == src["source_name"]
    assert not dropped


def test_duplicates_and_bad_headline_are_dropped(fetched):
    url = fetched["whats_new"][0]["url"]
    plan = plan_for(url)
    plan["sections"][0]["items"] *= 2
    plan["headline_url"] = INVENTED_URL
    grounded, dropped = validate.ground(plan, fetched)
    assert len(grounded["sections"][0]["items"]) == 1
    assert grounded["headline_url"] is None
    assert sorted(d["reason"] for d in dropped.items) == [
        "duplicate", "headline url not among kept items"]


# --- compose ---

def test_compose_with_saved_model_reply(fetched, canned):
    seen = {}

    def call(system, user):
        seen["system"], seen["user"] = system, user
        return canned

    d = compose.compose(day=DAY, fetched={**fetched, "newsletters": []}, tips=[],
                        call_model=call)
    assert d.composed_by == "model"
    assert d.subject == "Daily Claude Digest - Jan 15, 2026"
    assert d.sections_present == ["whats_new", "community", "things_to_know", "wins"]
    assert "Worth a look if you run high-volume jobs" in d.html      # model summary used
    assert "surprise-acquisition" not in d.html and "robotics" not in d.html
    assert "surprise-acquisition" not in d.plaintext
    assert len(d.dropped.items) == 2
    assert '"newsletters"' not in seen["user"].split("JSON Schema")[0]  # empty section not sent


def test_compose_retries_once_then_succeeds(fetched, canned):
    replies = iter(["Sorry, here you go: {not json", canned])
    calls = []

    def call(system, user):
        calls.append(1)
        return next(replies)

    d = compose.compose(day=DAY, fetched=fetched, call_model=call)
    assert len(calls) == 2 and d.composed_by == "model"


def test_compose_falls_back_after_two_bad_replies(fetched, caplog):
    calls = []

    def call(system, user):
        calls.append(1)
        return "{broken"

    with caplog.at_level(logging.WARNING):
        d = compose.compose(day=DAY, fetched=fetched, call_model=call)
    assert len(calls) == 2
    assert d.composed_by == "fallback" and "<!-- composed-by: fallback -->" in d.html
    assert "fallback template" in caplog.text
    for items in fetched.values():           # every fetched item is listed, none invented
        for item in items:
            assert item["url"] in d.html
    assert d.sections_present == ["whats_new", "community", "things_to_know", "wins"]


def test_compose_falls_back_when_the_api_call_raises(fetched):
    def call(system, user):
        raise ConnectionError("api unreachable")

    d = compose.compose(day=DAY, fetched=fetched, call_model=call)
    assert d.composed_by == "fallback" and fetched["community"][0]["url"] in d.html


def test_compose_without_model_or_items_still_renders():
    def call(system, user):
        raise AssertionError("model must not be called when nothing was fetched")

    d = compose.compose(day=DAY, fetched={"whats_new": []}, call_model=call,
                        tips=[{"id": "t1", "title": "A tip", "body": "Body.", "source": ""}])
    assert d.sections_present == ["tip"]
    assert "No source returned new items" in d.html


def test_render_escapes_html_and_refuses_non_web_links():
    fetched = {"wins": [{"title": "repo: <script>alert(1)</script>", "url": "git://repo/abc",
                         "summary": "", "source_name": "repo", "published_at": None}]}
    d = compose.compose(day=DAY, fetched=fetched)
    assert "<script>" not in d.html and "&lt;script&gt;" in d.html
    assert 'href="git://' not in d.html


def test_pick_tip_rotates_by_date():
    tips = [{"id": f"t{i}", "title": f"Tip {i}"} for i in range(5)]
    picked = [compose.pick_tip(tips, date.fromordinal(DAY.toordinal() + n))["id"]
              for n in range(5)]
    assert sorted(picked) == ["t0", "t1", "t2", "t3", "t4"]
    assert compose.pick_tip([], DAY) is None


# --- CLI offline demo ---

def test_offline_cli_writes_html_without_network_or_keys(tmp_path, capsys):
    out = tmp_path / "out.html"
    assert cli.main(["--offline", "--dry-run", "--save", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and "composed-by: sample" in html
    assert "surprise-acquisition" not in html
    assert "API usage, 2026-01-14" in html
    assert "SUBJECT: Daily Claude Digest - Jan 15, 2026" in capsys.readouterr().out


def test_committed_sample_matches_the_offline_demo(tmp_path):
    from daily_digest.config import REPO_ROOT
    out = tmp_path / "out.html"
    cli.main(["--offline", "--dry-run", "--save", str(out)])
    sample = (REPO_ROOT / "samples" / "sample_digest.html").read_text(encoding="utf-8")
    assert out.read_text(encoding="utf-8") == sample


def test_offline_and_send_cannot_be_combined():
    with pytest.raises(SystemExit):
        cli.main(["--offline", "--send"])
