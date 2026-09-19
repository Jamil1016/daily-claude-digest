"""Fetch the public sources listed in config/sources.yaml.

Every fetcher returns a list of item dicts:

    {title, url, summary, image_url, published_at, score?}

Rules that hold for all fetchers:

* Fail soft. Any network or parse error yields [] and a log line. Nothing raises.
* No placeholders. If nothing parses, the result is [], never the source page itself.
* Recency. Items with a parseable date older than the window are dropped. API and feed
  items that carry no date are kept with published_at=None. Scraped HTML links with no
  date are skipped by default (see fetch_html_page).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from defusedxml import ElementTree

logger = logging.getLogger("digest.fetch")

USER_AGENT = (
    "Mozilla/5.0 (compatible; DailyClaudeDigest/1.0; "
    "+https://github.com/Jamil1016/daily-claude-digest)"
)
DEFAULT_TIMEOUT = 12.0
RECENCY_HOURS = 26  # 24h plus a small buffer for schedule jitter
MAX_ITEMS_PER_SOURCE = 5
ATOM = "{http://www.w3.org/2005/Atom}"


def http_get(
    url: str, *, timeout: float = DEFAULT_TIMEOUT, headers: dict | None = None
) -> httpx.Response | None:
    """GET a URL. Returns None on any HTTP or transport error."""
    try:
        h = {"User-Agent": USER_AGENT, "Accept": "text/html, application/json, */*"}
        if headers:
            h.update(headers)
        r = httpx.get(url, timeout=timeout, headers=h, follow_redirects=True)
        r.raise_for_status()
        return r
    except httpx.HTTPError as e:
        logger.warning("GET %s failed: %s: %s", url, type(e).__name__, e)
        return None


# === Dates ===

def parse_date(value: str | None) -> datetime | None:
    """Parse an ISO 8601 or RFC 822 timestamp into an aware UTC datetime."""
    if not value:
        return None
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_recent(value: str | None, *, now: datetime | None = None,
              hours: int = RECENCY_HOURS) -> bool:
    """True if the timestamp is inside the window. Unknown or unparseable dates pass."""
    dt = parse_date(value)
    if dt is None:
        return True
    now = now or datetime.now(UTC)
    return (now - dt) < timedelta(hours=hours)


def filter_recent(items: list[dict], *, now: datetime | None = None) -> list[dict]:
    kept = [i for i in items if is_recent(i.get("published_at"), now=now)]
    if len(kept) != len(items):
        logger.info("  recency filter dropped %d of %d item(s)", len(items) - len(kept), len(items))
    return kept


def _item(title: str, url: str, *, summary: str = "", image_url: str | None = None,
          published_at: str | None = None, score: int | None = None) -> dict:
    dt = parse_date(published_at)
    item = {
        "title": " ".join(title.split()),
        "url": url.strip(),
        "summary": " ".join(summary.split()),
        "image_url": image_url,
        "published_at": dt.isoformat() if dt else None,
    }
    if score is not None:
        item["score"] = score
    return item


# === HTML pages ===

_DAY_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y")
_HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def _time_value(time_el) -> str | None:
    """Timestamp from a date element: the datetime attribute, else its visible text.

    A value with day precision is placed at the end of that day, so an article dated
    "yesterday" is still inside the window when the digest runs the next morning.
    """
    if time_el is None:
        return None
    if time_el.get("datetime"):
        return time_el["datetime"]
    text = time_el.get_text(" ", strip=True)
    for fmt in _DAY_FORMATS:
        try:
            day = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return day.replace(hour=23, minute=59, second=59, tzinfo=UTC).isoformat()
    return None


def _card_title(a) -> str:
    """Title of a link card: its heading or *title* element if any, else the link text."""
    el = a.find(_HEADING_TAGS) or a.find(class_=lambda c: c and "title" in c.lower())
    return (el or a).get_text(" ", strip=True)


def _date_el(node):
    """A <time>, or failing that an element whose class mentions "date"."""
    if node is None:
        return None
    return node.find("time") or node.find(class_=lambda c: c and "date" in c.lower())


def fetch_html_page(source: dict) -> list[dict]:
    """Extract article links from a listing page.

    A link counts as an article if it sits inside a heading (h1-h3), contains a heading,
    or contains a date. Links to other hosts, mailto: links and fragments are ignored;
    `link_prefix` narrows this further.

    Listing pages show old articles next to new ones, so a link with no readable date is
    skipped: keeping it would repeat the same items every day. Set `keep_undated: true`
    on a source to keep such links.
    """
    r = http_get(source["url"])
    if not r:
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    host = urlparse(source["url"]).netloc
    prefix = source.get("link_prefix")
    items: list[dict] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        date_el = _date_el(a)
        in_heading = a.find_parent(["h1", "h2", "h3"]) is not None
        if date_el is None and not in_heading and a.find(_HEADING_TAGS) is None:
            continue
        href = urljoin(source["url"], a["href"]).split("#")[0]
        parsed = urlparse(href)
        if parsed.scheme not in ("http", "https") or parsed.netloc != host:
            continue
        if href in seen or href.rstrip("/") == source["url"].rstrip("/"):
            continue
        if prefix and not href.startswith(prefix):
            continue
        title = _card_title(a)
        if not 8 <= len(title) <= 200:
            continue
        if date_el is None:
            date_el = _date_el(a.find_parent(["article", "li"]))
        published = _time_value(date_el)
        if parse_date(published) is None and not source.get("keep_undated"):
            continue
        seen.add(href)
        items.append(_item(title, href, published_at=published))
    return items


# === RSS / Atom ===

def fetch_rss(source: dict) -> list[dict]:
    """Parse an RSS 2.0 or Atom feed."""
    r = http_get(source["url"], headers={"Accept": "application/rss+xml, application/xml"})
    if not r:
        return []
    try:
        root = ElementTree.fromstring(r.text)
    except Exception as e:  # defusedxml raises several unrelated exception types
        logger.warning("rss: could not parse %s: %s", source["url"], e)
        return []

    items: list[dict] = []
    for node in root.iter("item"):  # RSS
        title = node.findtext("title") or ""
        link = node.findtext("link") or ""
        if not title.strip() or not link.strip():
            continue
        desc = BeautifulSoup(node.findtext("description") or "", "html.parser").get_text(" ")
        items.append(_item(title, link, summary=desc[:500],
                           published_at=node.findtext("pubDate")))
    for node in root.iter(f"{ATOM}entry"):  # Atom
        title = node.findtext(f"{ATOM}title") or ""
        link_el = node.find(f"{ATOM}link[@rel='alternate']")
        if link_el is None:  # Elements without children are falsy, so no `or` here
            link_el = node.find(f"{ATOM}link")
        link = link_el.get("href", "") if link_el is not None else ""
        if not title.strip() or not link:
            continue
        desc = BeautifulSoup(node.findtext(f"{ATOM}summary") or "", "html.parser").get_text(" ")
        published = node.findtext(f"{ATOM}published") or node.findtext(f"{ATOM}updated")
        items.append(_item(title, link, summary=desc[:500], published_at=published))

    keyword = (source.get("keyword") or "").lower()
    if keyword:
        items = [i for i in items if keyword in (i["title"] + " " + i["summary"]).lower()]
    return items


# === Reddit ===

def fetch_reddit_top(source: dict) -> list[dict]:
    """Reddit top-of-day via the public .json endpoint."""
    r = http_get(source["url"])
    if not r:
        return []
    try:
        data = r.json()
    except ValueError:
        logger.warning("reddit: non-JSON response from %s", source["url"])
        return []

    min_score = source.get("min_score", 0)
    items: list[dict] = []
    for child in data.get("data", {}).get("children", []):
        d = child.get("data", {})
        score = d.get("score", 0)
        title = d.get("title", "")
        if score < min_score or not title or not d.get("permalink"):
            continue
        created = d.get("created_utc")
        thumb = d.get("thumbnail") or ""
        items.append(_item(
            title,
            "https://www.reddit.com" + d["permalink"],
            summary=(d.get("selftext") or "")[:500],
            image_url=thumb if thumb.startswith("http") else None,
            published_at=datetime.fromtimestamp(created, tz=UTC).isoformat() if created else None,
            score=score,
        ))
    return items


# === Hacker News (Algolia API) ===

def fetch_hn_algolia(source: dict) -> list[dict]:
    """HN Algolia search results."""
    r = http_get(source["url"])
    if not r:
        return []
    try:
        data = r.json()
    except ValueError:
        logger.warning("hn: non-JSON response from %s", source["url"])
        return []

    min_points = source.get("min_points", 0)
    items: list[dict] = []
    for hit in data.get("hits", []):
        pts = hit.get("points") or 0
        title = hit.get("title") or ""
        if pts < min_points or not title:
            continue
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
        items.append(_item(title, url, published_at=hit.get("created_at"), score=pts))
    return items


# === Dispatcher ===

FETCHERS: dict[str, Callable[[dict], list[dict]]] = {
    "html_page": fetch_html_page,
    "rss": fetch_rss,
    "reddit_api": fetch_reddit_top,
    "hn_algolia": fetch_hn_algolia,
}


def fetch_source(source: dict, *, now: datetime | None = None) -> list[dict]:
    """Run one source. Returns [] for an unknown kind or any failure."""
    kind = source.get("kind")
    fetcher = FETCHERS.get(kind)
    if not fetcher:
        logger.warning("no fetcher for source kind %r (%s); skipping", kind, source.get("id"))
        return []
    try:
        items = fetcher(source)
    except Exception as e:
        logger.exception("fetcher for %s crashed: %s", source.get("id"), e)
        return []
    items = filter_recent(items, now=now)[: source.get("max_items", MAX_ITEMS_PER_SOURCE)]
    for item in items:
        item["source_id"] = source.get("id")
        item["source_name"] = source.get("name", source.get("id"))
    return items


def fetch_all(sources: list[dict], *, now: datetime | None = None,
              delay: float = 0.5) -> dict[str, list[dict]]:
    """Fetch every source sequentially and group items by digest section.

    Returns {section_id: [items]}. Sections with no items are absent from the result,
    which is what makes a failed source drop its section downstream.
    """
    sections: dict[str, list[dict]] = {}
    seen_urls: set[str] = set()
    for src in sources:
        logger.info("fetching: %s", src.get("id"))
        items = fetch_source(src, now=now)
        logger.info("  -> %d item(s)", len(items))
        for item in items:
            if item["url"] in seen_urls:
                continue
            seen_urls.add(item["url"])
            sections.setdefault(src.get("section", "whats_new"), []).append(item)
        if delay:
            time.sleep(delay)
    return sections
