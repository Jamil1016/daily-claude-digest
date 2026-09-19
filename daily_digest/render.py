"""Render a grounded plan to an HTML email and a plaintext alternative.

Rendering is plain Python so that every link, title and number in the email comes from
collected data. All text is HTML-escaped. Layout is a single 680px column with inline
styles and no flexbox/grid, which is what Gmail and Outlook handle reliably.
"""
from __future__ import annotations

from html import escape

REPO_URL = "https://github.com/Jamil1016/daily-claude-digest"

SECTION_TITLES = {
    "whats_new": "What's new",
    "community": "Community signals",
    "things_to_know": "Things to know",
    "newsletters": "From the newsletters",
    "wins": "Recent commits",
}
ACCENTS = {"things_to_know": "#e65100", "wins": "#455a64"}

FONT = "Arial,-apple-system,'Segoe UI',sans-serif"
CARD = ("background:#fff;border:1px solid #e0e0e0;border-radius:8px;"
        "padding:18px 20px;margin-bottom:14px;")


def _is_web(url: str | None) -> bool:
    return bool(url) and url.startswith(("https://", "http://"))


def _link(url: str, text: str, style: str = "color:#1565c0;text-decoration:none;") -> str:
    if not _is_web(url):
        return escape(text)
    return f'<a href="{escape(url, quote=True)}" style="{style}">{escape(text)}</a>'


def _meta(item: dict) -> str:
    bits = [item.get("source_name") or ""]
    if item.get("score") is not None:
        bits.append(f"{item['score']} points")
    if item.get("sha"):
        bits.append(item["sha"])
    if item.get("published_at"):
        bits.append(item["published_at"][:10])
    return " | ".join(b for b in bits if b)


def _item_html(item: dict) -> str:
    out = [f'<p style="margin:12px 0 2px;font:bold 14px {FONT};line-height:1.4;">'
           f'{_link(item["url"], item["title"])}</p>']
    if item.get("summary"):
        out.append(f'<p style="margin:0 0 2px;font:14px {FONT};color:#222;line-height:1.55;">'
                   f'{escape(item["summary"])}</p>')
    out.append(f'<p style="margin:0;font:12px {FONT};color:#666;">{escape(_meta(item))}</p>')
    return "\n".join(out)


def _hero_html(item: dict) -> str:
    img = ""
    if _is_web(item.get("image_url")):
        img = (f'<img src="{escape(item["image_url"], quote=True)}" alt="" '
               'style="display:block;width:100%;max-width:680px;height:auto;">')
    return (
        '<div style="background:#fff;border:1px solid #e0e0e0;border-radius:8px;'
        f'overflow:hidden;margin-bottom:14px;">{img}<div style="padding:16px 20px;">'
        f'<p style="margin:0 0 4px;font:bold 12px {FONT};color:#7c3aed;'
        'text-transform:uppercase;letter-spacing:0.5px;">Headline</p>'
        f'<h1 style="margin:0 0 8px;font:bold 22px {FONT};line-height:1.3;">'
        f'{_link(item["url"], item["title"], "color:#1a1a1a;text-decoration:none;")}</h1>'
        f'<p style="margin:0 0 6px;font:14px {FONT};color:#444;line-height:1.5;">'
        f'{escape(item.get("summary") or "")}</p>'
        f'<p style="margin:0;font:12px {FONT};color:#666;">{escape(_meta(item))}</p>'
        '</div></div>'
    )


def _tip_html(tip: dict) -> str:
    return (
        f'<!-- tip-id: {escape(str(tip.get("id", "")))} -->'
        '<div style="background:#fff;border:1px solid #c8e6c9;border-left:4px solid #2e7d32;'
        'border-radius:8px;padding:18px 20px;margin-bottom:14px;">'
        f'<p style="margin:0 0 4px;font:bold 12px {FONT};color:#2e7d32;'
        'text-transform:uppercase;letter-spacing:0.5px;">Tip of the day</p>'
        f'<h2 style="margin:0 0 10px;font:bold 17px {FONT};color:#1a1a1a;">'
        f'{escape(tip.get("title", ""))}</h2>'
        f'<p style="margin:0 0 10px;font:15px {FONT};color:#222;line-height:1.6;">'
        f'{escape(" ".join((tip.get("body") or "").split()))}</p>'
        f'<p style="margin:0;font:12px {FONT};color:#666;">Source: '
        f'{_link(tip.get("source", ""), tip.get("source", ""))}</p></div>'
    )


def _usage_html(usage: dict) -> str:
    cell = f'padding:4px 10px 4px 0;font:13px {FONT};color:#222;text-align:right;'
    head = cell + "color:#666;"
    rows = []
    for r in usage["models"] + [{"model": "Total", **usage["totals"]}]:
        weight = "font-weight:bold;" if r["model"] == "Total" else ""
        rows.append(
            f'<tr><td style="{cell}text-align:left;{weight}">{escape(r["model"])}</td>'
            + "".join(f'<td style="{cell}{weight}">{r[k]:,}</td>' for k in
                      ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"))
            + "</tr>")
    cost = usage.get("cost_usd")
    cost_line = (f'<p style="margin:8px 0 0;font:14px {FONT};color:#222;">Cost reported by the '
                 f'API: <b>${cost:,.2f}</b></p>') if cost is not None else ""
    return (
        f'<div style="{CARD}"><h2 style="margin:0 0 8px;font:bold 16px {FONT};color:#1565c0;">'
        f'API usage, {escape(usage.get("period_start", "previous day"))} (UTC)</h2>'
        '<table role="presentation" cellspacing="0" cellpadding="0" style="border-collapse:'
        f'collapse;"><tr><th style="{head}text-align:left;">Model</th><th style="{head}">Input'
        f'</th><th style="{head}">Cache read</th><th style="{head}">Cache write</th>'
        f'<th style="{head}">Output</th></tr>{"".join(rows)}</table>{cost_line}</div>'
    )


def render_html(*, plan: dict, date_label: str, tip: dict | None, usage: dict | None,
                composed_by: str) -> str:
    sections = plan.get("sections", [])
    headline = plan.get("headline_url")
    hero = None
    if headline:
        hero = next((i for s in sections for i in s["items"]
                     if i["url"].rstrip("/") == headline), None)

    body: list[str] = []
    if hero:
        body.append(_hero_html(hero))
    for s in sections:
        items = [i for i in s["items"] if i is not hero]
        if not items:
            continue
        accent = ACCENTS.get(s["id"], "#1565c0")
        body.append(
            f'<div style="{CARD}"><h2 style="margin:0;font:bold 16px {FONT};color:{accent};">'
            f'{escape(SECTION_TITLES.get(s["id"], s["id"]))}</h2>'
            + "\n".join(_item_html(i) for i in items) + "</div>")
    if not sections:
        body.append(f'<div style="{CARD}"><p style="margin:0;font:14px {FONT};color:#222;">'
                    'No source returned new items in the last 24 hours.</p></div>')
    if tip:
        body.append(_tip_html(tip))
    if usage:
        body.append(_usage_html(usage))

    note = {
        "model": "Summaries written by Claude from the linked sources.",
        "sample": "Offline demo: made-up items and a saved sample model reply.",
    }.get(composed_by,
          "Plain listing: the model step was unavailable, so items are shown unsummarized.")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Daily Claude Digest - {escape(date_label)}</title></head>\n'
        '<body style="margin:0;padding:16px;background:#f5f7fa;">\n'
        f'<!-- composed-by: {composed_by} -->\n'
        '<div style="max-width:680px;margin:0 auto;">\n'
        f'<p style="margin:0 0 12px;font:bold 13px {FONT};color:#666;">Daily Claude Digest'
        f' | {escape(date_label)}</p>\n'
        + "\n".join(body) +
        f'\n<p style="margin:24px 0 8px;font:11px {FONT};color:#999;text-align:center;">'
        f'{note} Generated by {_link(REPO_URL, "daily-claude-digest", "color:#999;")}.</p>\n'
        '</div>\n</body></html>\n'
    )


def render_plaintext(*, plan: dict, date_label: str, tip: dict | None,
                     usage: dict | None) -> str:
    lines = [f"Daily Claude Digest | {date_label}", ""]
    for s in plan.get("sections", []):
        lines += [SECTION_TITLES.get(s["id"], s["id"]).upper(), ""]
        for i in s["items"]:
            lines.append(f"* {i['title']}")
            if i.get("summary"):
                lines.append(f"  {i['summary']}")
            if _is_web(i["url"]):
                lines.append(f"  {i['url']}")
            lines.append("")
    if not plan.get("sections"):
        lines += ["No source returned new items in the last 24 hours.", ""]
    if tip:
        lines += ["TIP OF THE DAY", "", tip.get("title", ""),
                  " ".join((tip.get("body") or "").split()), tip.get("source", ""), ""]
    if usage:
        t = usage["totals"]
        lines += [f"API USAGE {usage.get('period_start', '')} (UTC)", "",
                  f"input {t['input_tokens']:,} | cache read {t['cache_read_tokens']:,} | "
                  f"cache write {t['cache_write_tokens']:,} | output {t['output_tokens']:,}"]
        if usage.get("cost_usd") is not None:
            lines.append(f"cost ${usage['cost_usd']:,.2f}")
        lines.append("")
    return "\n".join(lines)
