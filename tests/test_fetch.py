from __future__ import annotations

from datetime import timedelta

from conftest import NOW, FakeResponse

from daily_digest import fetch


def src(kind, **extra):
    return {"id": "s1", "name": "Source One", "url": "https://news.example.com/news",
            "kind": kind, "section": "whats_new", **extra}


def titles(items):
    return [i["title"] for i in items]


# --- recency filter ---

def test_is_recent_window():
    assert fetch.is_recent((NOW - timedelta(hours=3)).isoformat(), now=NOW)
    assert fetch.is_recent((NOW - timedelta(hours=25)).isoformat(), now=NOW)  # inside buffer
    assert not fetch.is_recent((NOW - timedelta(hours=27)).isoformat(), now=NOW)


def test_is_recent_accepts_rfc822_and_z_suffix():
    assert fetch.is_recent("Thu, 15 Jan 2026 02:10:00 +0000", now=NOW)
    assert not fetch.is_recent("Wed, 31 Dec 2025 09:00:00 +0000", now=NOW)
    assert fetch.is_recent("2026-01-15T01:12:00Z", now=NOW)


def test_is_recent_passes_unknown_dates():
    assert fetch.is_recent(None, now=NOW)
    assert fetch.is_recent("sometime last week", now=NOW)


# --- html_page ---

def test_html_page_extracts_dated_article_cards(serve):
    serve("listing.html")
    items = fetch.fetch_source(src("html_page"), now=NOW)
    assert titles(items) == [
        "Example Labs releases version 2 of its assistant API",
        "Coding assistant CLI adds a plan-review mode",
    ]
    assert items[0]["url"] == "https://news.example.com/news/assistant-api-v2"
    assert items[0]["published_at"] == "2026-01-14T16:30:00+00:00"
    assert items[0]["source_id"] == "s1"


def test_html_page_skips_nav_mailto_offsite_old_and_undated(serve):
    serve("listing.html")
    urls = " ".join(i["url"] for i in fetch.fetch_source(src("html_page"), now=NOW))
    for unwanted in ("about", "mailto", "other.example.org", "old-funding-round", "undated"):
        assert unwanted not in urls


def test_html_page_keep_undated_is_opt_in(serve):
    serve("listing.html")
    items = fetch.fetch_source(src("html_page", keep_undated=True), now=NOW)
    assert "An evergreen guide with no date" in titles(items)


def test_html_page_with_no_article_links_returns_empty_not_the_page_itself(serve):
    serve("empty_listing.html")
    assert fetch.fetch_source(src("html_page", keep_undated=True), now=NOW) == []


# --- rss / atom ---

def test_rss_parses_and_filters_by_date(serve):
    serve("feed.rss")
    items = fetch.fetch_source(src("rss"), now=NOW)
    assert titles(items) == [
        "Survey: a third of support teams now draft replies with a language model",
        "Chip maker reports quarterly results",
    ]
    assert items[0]["summary"].startswith("A survey of 1,200 support teams")  # HTML stripped
    assert items[0]["published_at"] == "2026-01-15T02:10:00+00:00"


def test_rss_keyword_filter(serve):
    serve("feed.rss")
    items = fetch.fetch_source(src("rss", keyword="assistant"), now=NOW)
    assert len(items) == 1 and "Survey" in items[0]["title"]


def test_atom_feed(serve):
    serve("feed.atom")
    items = fetch.fetch_source(src("rss"), now=NOW)
    assert titles(items) == ["v3.4.0"]
    assert items[0]["url"].endswith("/releases/tag/v3.4.0")


def test_rss_garbage_returns_empty(monkeypatch):
    monkeypatch.setattr(fetch, "http_get", lambda url, **kw: FakeResponse("<rss><channel>"))
    assert fetch.fetch_source(src("rss"), now=NOW) == []


# --- reddit / hn ---

def test_reddit_applies_min_score_and_recency(serve):
    serve("reddit.json")
    items = fetch.fetch_source(src("reddit_api", min_score=50), now=NOW)
    assert titles(items) == ["Show: a 40-line script that turns meeting notes into tickets"]
    assert items[0]["url"].startswith("https://www.reddit.com/r/example/comments/abc123")
    assert items[0]["score"] == 312 and items[0]["image_url"] is None


def test_hn_applies_min_points_recency_and_item_url_fallback(serve):
    serve("hn.json")
    items = fetch.fetch_source(src("hn_algolia", min_points=25), now=NOW)
    assert [i["url"] for i in items] == [
        "https://news.ycombinator.com/item?id=90000001",
        "https://blog.example.com/eval-harness",
    ]


def test_json_fetchers_survive_non_json(serve):
    serve("listing.html")
    assert fetch.fetch_source(src("reddit_api"), now=NOW) == []
    assert fetch.fetch_source(src("hn_algolia"), now=NOW) == []


# --- fail soft ---

def test_source_down_returns_empty(serve):
    serve(None)  # http_get returns None, as it does on any HTTP error
    for kind in fetch.FETCHERS:
        assert fetch.fetch_source(src(kind), now=NOW) == []


def test_fetcher_raising_returns_empty(monkeypatch):
    def explode(source):
        raise RuntimeError("boom")
    monkeypatch.setitem(fetch.FETCHERS, "rss", explode)
    assert fetch.fetch_source(src("rss"), now=NOW) == []


def test_unknown_kind_returns_empty():
    assert fetch.fetch_source(src("carrier_pigeon"), now=NOW) == []


def test_fetch_all_omits_sections_whose_sources_failed(monkeypatch):
    def fake_fetch(source):
        if source["id"] == "down":
            raise ConnectionError("source is down")
        return [{"title": "A healthy item title", "url": "https://news.example.com/a",
                 "summary": "", "image_url": None, "published_at": None}]
    monkeypatch.setitem(fetch.FETCHERS, "rss", fake_fetch)
    sources = [
        {"id": "up", "kind": "rss", "url": "x", "section": "whats_new"},
        {"id": "down", "kind": "rss", "url": "x", "section": "community"},
    ]
    sections = fetch.fetch_all(sources, now=NOW, delay=0)
    assert list(sections) == ["whats_new"]


def test_fetch_all_dedupes_urls_across_sources(monkeypatch):
    item = {"title": "Same story twice", "url": "https://news.example.com/a", "summary": "",
            "image_url": None, "published_at": None}
    monkeypatch.setitem(fetch.FETCHERS, "rss", lambda s: [dict(item)])
    sources = [{"id": n, "kind": "rss", "url": "x", "section": "whats_new"} for n in "ab"]
    assert len(fetch.fetch_all(sources, now=NOW, delay=0)["whats_new"]) == 1
