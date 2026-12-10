"""Event print list.

Pure function over the catalog producing paper-oriented text: event header,
each song in manual order, then its slides.  Pure and easily testable, so
future clients can reuse it too."""
from __future__ import annotations

import html
from typing import List

from ..services import catalog

_SLIDE_MARKERS = {
    "verse": "Verse:",
    "choir": "Korol:",
    "chorus": "Chor:",
    "bridge": "Brid:",
    "other": "-",
    "blank": "",
}


def _slide_marker(slide_type: str) -> str:
    return _SLIDE_MARKERS.get(slide_type, "-")


def _song_block(s, song_id, order_number, title_override) -> List[str]:
    """Render a single song's slides as print-list lines.

    `title_override` is the per-event title; it is preferred over the song's
    stored title.  `song_id` is used to fetch the song's slides through the
    catalog."""
    row = catalog.get_song_by_id(s, song_id)
    if row is None:
        return []
    title = (title_override or row.title) or row.title
    author = (" - " + row.author) if row.author else ""
    lines = [f"{order_number}.  {title}{author}"]
    slides = catalog.list_slides(s, song_id)
    if not slides:
        lines.append("  (brak slajdów)")
        return lines
    for sl in slides:
        marker = _slide_marker(sl.type)
        text = (sl.text or "").rstrip()
        lines.append(f"   {marker} {text}".rstrip())
    return lines


def event_print_text(s, event_id, title=None, show_authors: bool = True,
                     song_id: int | None = None) -> str:
    """Render the full print list for an event as plain text.

    Uses catalog.list_event_songs, which returns dicts already ordered by the
    per-event link order and which carry the per-song title override."""
    ev = catalog.get_event(s, event_id)
    if ev is None:
        raise KeyError("event not found: %s" % event_id)
    # list_event_songs returns dicts already sorted by link order; pass them
    # straight through so the per-event title_override wins over the song title.
    links = catalog.list_event_songs(s, event_id)
    if song_id is not None:
        links = [link for link in links if link["song_id"] == song_id]
    out: List[str] = []
    out.append((title or ev.name).upper())
    if ev.date:
        out.append("Data: " + ev.date)
    if ev.description:
        out.append(ev.description)
    out.append("=" * 40)
    order = 1
    for link in links:
        block = _song_block(
            s, link["song_id"], order, link.get("title", ""))
        if block:
            out.extend(block)
            out.append("")
        order += 1
    return "\n".join(out).rstrip() + "\n"


# G5.2 (V2): HTML preview mode — the operator can open this in the browser and
# print it directly (`window.print()`), or copy/export the rendered HTML.
# The markup is generated from the same catalog data so the text and HTML
# outputs always agree.

_SLIDE_LABELS = {
    "verse": "Zwrotka",
    "choir": "Korol",
    "chorus": "Refren",
    "bridge": "Bridge",
    "other": "",
    "blank": "",
}

_PRINT_CSS = """
@page   { size: A4; margin: 1.5cm; }
*       { box-sizing: border-box; }
body    { font-family: Georgia, 'Times New Roman', serif; font-size: 14px;
          line-height: 1.6; color: #1a1a1a; margin: 0; padding: 2cm; }
h1      { font-size: 28px; text-align: center; margin-bottom: 4px; }
.meta   { text-align: center; font-size: 13px; color: #555; margin-bottom: 12px; }
.desc   { text-align: center; font-style: italic; margin-bottom: 20px; }
.song   { margin-bottom: 18px; page-break-inside: avoid; }
.song h2{ font-size: 17px; margin: 0 0 6px 0;
          border-bottom: 1px solid #ccc; padding-bottom: 3px; }
.author  { font-size: 13px; color: #555; font-weight: normal; }
.slide   { margin: 4px 0; }
.slide .label { font-weight: bold; font-size: 12px;
          text-transform: uppercase; letter-spacing: 0.04em; color: #333; }
.slide .text  { display: inline; white-space: pre-wrap; }
.empty   { color: #999; font-style: italic; font-size: 12px; }
@media screen {
  body { max-width: 720px; margin: 0 auto; background: #f7f7f7; }
}
@media print {
  body { padding: 0; color: #000; background: #fff; }
  .song { page-break-inside: avoid; }
  .slide .text { white-space: normal; }
}
"""


def event_print_html(s, event_id, title=None, show_authors: bool = True,
                     song_id: int | None = None) -> str:
    """Render an HTML document suitable for printing.

    Uses the same catalog data that `event_print_text` uses, so the two
    outputs always agree.  `title`, when given, overrides the event name."""
    ev = catalog.get_event(s, event_id)
    if ev is None:
        raise KeyError("event not found: %s" % event_id)

    links = catalog.list_event_songs(s, event_id)
    if song_id is not None:
        links = [link for link in links if link["song_id"] == song_id]
    parts = [
        '<!doctype html>',
        '<html lang="pl"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(title or ev.name)} — Napisownia</title>",
        f"<style>{_PRINT_CSS}</style></head>",
        "<body>",
    ]
    parts.append(f"<h1>{html.escape(title or ev.name).upper()}</h1>")
    if ev.date:
        parts.append(f"<div class='meta'>Data: {html.escape(ev.date)}</div>")
    if ev.description:
        parts.append(f"<div class='desc'>{html.escape(ev.description)}</div>")

    order = 1
    for link in links:
        row = catalog.get_song_by_id(s, link["song_id"])
        if row is None:
            continue
        title_val = (link.get("title") or row.title or "")
        author = (f" — {html.escape(row.author)}"
                  if (show_authors and row.author) else "")
        parts.append("<div class='song'>")
        parts.append(
            f"<h2>{order}. {html.escape(title_val)}"
            + (f"<span class='author'>{author}</span>" if author else "")
            + "</h2>")
        slides = catalog.list_slides(s, link["song_id"])
        if not slides:
            parts.append("<div class='empty'>(brak slajdów)</div>")
        else:
            for sl in slides:
                label = _SLIDE_LABELS.get(sl.type or "", "")
                text = html.escape((sl.text or "").rstrip())
                lbl = (f"<span class='label'>{html.escape(label)}</span> "
                       if label else "")
                parts.append(
                    f"<div class='slide'>"
                    f"{lbl}<span class='text'>{text}</span></div>")
        parts.append("</div>")
        order += 1

    parts.append("</body></html>")
    return "\n".join(parts)
