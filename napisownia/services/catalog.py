"""Catalog CRUD: songs, slides, events, and display profiles."""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..core.db import (
    DisplayProfileTable,
    EventSongTable,
    EventTable,
    PlaceholderConfigTable,
    PlaceholderImageTable,
    SlideTable,
    SongTable,
)
from ..domain import SlideType


# ---------------------------------------------------------------------------
# Songs
# ---------------------------------------------------------------------------
def list_songs(session: Session, limit: int = 1000):
    return session.query(SongTable).order_by(SongTable.title).limit(limit).all()


def get_song(session: Session, song_id: int):
    return session.get(SongTable, song_id)


def create_song(
    session: Session,
    title: str,
    author: str = "",
    tags: list[str] | None = None,
    lyricist: str = "",
    performer: str = "",
    key: str = "",
    tempo: str = "",
    notes: str = "",
    link: str = "",
):
    row = SongTable(
        title=title or "",
        author=author or "",
        tags=",".join(tags or []),
        lyricist=lyricist or "",
        performer=performer or "",
        key=key or "",
        tempo=tempo or "",
        notes=notes or "",
        link=link or "",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def update_song(
    session: Session,
    song_id: int,
    title: str,
    author: str,
    tags: list[str],
    lyricist: str | None = None,
    performer: str | None = None,
    key: str | None = None,
    tempo: str | None = None,
    notes: str | None = None,
    link: str | None = None,
):
    row = session.get(SongTable, song_id)
    if row is None:
        return None
    row.title = title or row.title
    row.author = author or ""
    row.tags = ",".join(t.strip() for t in tags if t.strip())
    for attr, val in (
        ("lyricist", lyricist),
        ("performer", performer),
        ("key", key),
        ("tempo", tempo),
        ("notes", notes),
        ("link", link),
    ):
        if val is not None:
            setattr(row, attr, val)
    session.commit()
    return row


def delete_song(session: Session, song_id: int):
    row = session.get(SongTable, song_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Slides
# ---------------------------------------------------------------------------
def add_slide(session, song_id, text="", stype="other", order=None):
    s = get_song(session, song_id)
    if s is None:
        raise KeyError("song not found")
    if order is None:
        order = max((sl.order for sl in s.slides), default=-1) + 1
    sl = SlideTable(song_id=song_id, text=text or "", type=SlideType.coerce(stype).value, order=order)
    s.slides.append(sl)
    session.commit()
    session.refresh(sl)
    return sl


def update_slide(session, slide_id, text=None, stype=None, order=None):
    sl = session.get(SlideTable, slide_id)
    if sl is None:
        return None
    if text is not None:
        sl.text = text
    if stype:
        sl.type = SlideType.coerce(stype).value
    if order is not None:
        sl.order = order
    session.commit()
    return sl


def delete_slide(session, slide_id):
    sl = session.get(SlideTable, slide_id)
    if sl is None:
        return False
    session.delete(sl)
    session.commit()
    return True


def reorder_slides(session, song_id, slide_ids):
    s = get_song(session, song_id)
    if s is None:
        return False
    order_map = {sid: i for i, sid in enumerate(slide_ids)}
    for sl in s.slides:
        if sl.id in order_map:
            sl.order = order_map[sl.id]
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Events   (a playlist of songs each with its own order)
# ---------------------------------------------------------------------------
def list_events(session):
    return sorted(session.query(EventTable).all(), key=lambda e: e.name)


def get_event(session, event_id):
    return session.get(EventTable, event_id)


def create_event(session, name, date="", description="", custom_placeholder=None):
    row = EventTable(
        name=name or "", date=date or "", description=description or "", custom_placeholder=custom_placeholder
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def update_event(session, event_id, name=None, date=None, description=None, custom_placeholder=None):
    row = session.get(EventTable, event_id)
    if row is None:
        return None
    if name is not None:
        row.name = name
    if date is not None:
        row.date = date
    if description is not None:
        row.description = description
    # V3 U8: a non-None argument sets the per-list placeholder override.  Use
    # set_list_placeholder() to clear it (None would read as "not provided").
    if custom_placeholder is not None:
        row.custom_placeholder = custom_placeholder
    session.commit()
    return row


def delete_event(session, event_id):
    row = session.get(EventTable, event_id)
    if row is None:
        return False
    # Remove the image owned by this playlist. Keep it only if another
    # playlist still references the same image.
    image_id = row.custom_placeholder
    if image_id is not None:
        cfg = session.get(PlaceholderConfigTable, 1)
        other = (
            session.query(EventTable)
            .filter(
                EventTable.id != event_id,
                EventTable.custom_placeholder == image_id,
            )
            .first()
        )
        if not other:
            image = session.get(PlaceholderImageTable, image_id)
            if image is not None:
                session.delete(image)
            if cfg is not None and cfg.global_default_image_id == image_id:
                cfg.global_default_image_id = None
    session.delete(row)
    session.commit()
    return True


def add_song_to_event(session, event_id, song_id, title_override=""):
    ev = session.get(EventTable, event_id)
    if ev is None:
        raise KeyError("event not found")
    maxorder = max((e.order for e in ev.songs), default=-1)
    link = EventSongTable(event_id=event_id, song_id=song_id, order=maxorder + 1, title_override=title_override or "")
    ev.songs.append(link)
    session.commit()
    session.refresh(link)
    return link


def remove_song_from_event(session, event_id, order):
    ev = session.get(EventTable, event_id)
    if ev is None:
        return False
    for link in sorted(ev.songs, key=lambda e: e.order):
        if link.order == order:
            session.delete(link)
            session.commit()
            return True
    return False


def remove_song_from_event_by_id(session, event_id, song_id):
    """Delete the (event, song) link by song id. Returns False when the event
    has no link to that song (the HTTP layer maps this to a 404).

    V4: this targets *any* occurrence of song_id in the event, which is the
    wrong operation when the same song appears more than once. Use
    remove_song_from_event_by_link for operator "remove this row"; this stays
    only for the legacy by-id path when the playlist has no duplicates."""
    ev = session.get(EventTable, event_id)
    if ev is None:
        return False
    for link in ev.songs:
        if link.song_id == song_id:
            session.delete(link)
            session.commit()
            return True
    return False


def remove_song_from_event_by_link(session, event_id, link_id):
    """Delete exactly one occurrence of a song in an event, keyed by the
    EventSong primary key (a stable per-occurrence id surfaced by
    list_event_songs).  This is the operator's "remove this row" when the same
    song appears more than once: keying on song_id would be ambiguous.
    Returns False when the event has no link with that id."""
    ev = session.get(EventTable, event_id)
    if ev is None:
        return False
    for link in ev.songs:
        if link.id == link_id:
            session.delete(link)
            session.commit()
            return True
    return False


def reorder_event_songs(session, event_id, orders: list[dict]) -> bool:
    """orders = [{order: <new_order>, song_id: <id>}] in new sequence.

    V4: an item may also carry `link_id` (the per-occurrence position key
    surfaced by list_event_songs).  When present the reorder keys on it so
    duplicate songs in the same playlist no longer collapse onto one slot;
    when absent (a legacy payload) the original song_id behaviour holds."""
    ev = session.get(EventTable, event_id)
    if ev is None:
        return False
    existing_by_link = {e.id: e for e in ev.songs}
    existing_by_song = {e.song_id: e for e in ev.songs}
    for i, o in enumerate(orders):
        link_key = o.get("link_id")
        sid = o.get("song_id")
        link = None
        if link_key is not None:
            link = existing_by_link.get(link_key)
        elif sid is not None:
            link = existing_by_song.get(sid)
        if link is None and sid is not None:
            link = EventSongTable(event_id=event_id, song_id=sid, order=i, title_override=o.get("title_override", ""))
            ev.songs.append(link)
        if link is not None:
            link.order = i
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Display profiles
# ---------------------------------------------------------------------------
def list_profiles(session):
    return sorted(session.query(DisplayProfileTable).all(), key=lambda p: p.name or "")


def get_profile(session, profile_id):
    return session.get(DisplayProfileTable, profile_id)


def create_profile(
    session,
    name,
    aspect="16:9",
    resolution="1920x1080",
    font="Georgia, serif",
    font_size=64,
    margin=40,
    line_height=1.35,
    alignment="center",
    width="100%",
):
    row = DisplayProfileTable(
        name=name,
        aspect=aspect,
        resolution=resolution,
        font=font,
        font_size=font_size,
        margin=margin,
        line_height=line_height,
        alignment=alignment,
        width=width,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def update_profile(session, profile_id, **kwargs):
    row = session.get(DisplayProfileTable, profile_id)
    if row is None:
        return None
    for k, v in kwargs.items():
        if hasattr(row, k):
            setattr(row, k, v)
    session.commit()
    return row


# ---------------------------------------------------------------------------
# Lookups used by printing / render
# ---------------------------------------------------------------------------
def get_song_by_id(session, song_id):
    return session.get(SongTable, song_id)


def list_slides(session, song_id):
    s = get_song_by_id(session, song_id)
    if s is None:
        return []
    return sorted(s.slides, key=lambda x: x.order)


def list_event_songs(session, event_id):
    """Return event songs ordered, each as a dict with song + override link."""
    ev = get_event(session, event_id)
    if ev is None:
        raise KeyError("event not found")
    out = []
    for link in sorted(ev.songs, key=lambda e: e.order):
        song = get_song_by_id(session, link.song_id)
        if song is None:
            continue
        out.append(
            {
                "link_id": link.id,
                "link_order": link.order,
                "song_id": song.id,
                "title": link.title_override or song.title,
                "author": song.author,
                "lyricist": song.lyricist or "",
                "performer": song.performer or "",
                "key": song.key or "",
                "tempo": song.tempo or "",
                "notes": song.notes or "",
                "link": song.link or "",
                "slide_count": len(song.slides),
                "slide_preview": (song.slides[0].text[:80] if song.slides else ""),
                "max_lines": max((len(sl.text.splitlines()) for sl in song.slides), default=0),
            }
        )
    return out


# ---------------------------------------------------------------------------
# G5.1 (V2): slide-length warning.  `max_slide_warning_chars` in config already
# existed but was never used.  check_song() returns the slides of a song that
# exceed the threshold, so the editor/control panel can warn the operator that
# text won't fit on the display.  Pure read, so it stays public like its
# sibling song/slide endpoints.
# ---------------------------------------------------------------------------
def check_song(session: Session, song_id: int, max_chars: int | None = None) -> dict:
    """Return a warning report for a song's slides.

    ``max_chars`` overrides the configured warning threshold; when ``None`` the
    value comes from ``Settings.max_slide_warning_chars``.
    """
    from ..core.config import get_settings

    s = get_song_by_id(session, song_id)
    if s is None:
        raise KeyError("song not found: %r" % song_id)
    limit = get_settings().max_slide_warning_chars if max_chars is None else max_chars
    out = []
    for sl in list_slides(session, song_id):
        text = sl.text or ""
        length = len(text)
        out.append(
            {
                "slide_id": sl.id,
                "order": sl.order,
                "type": sl.type,
                "length": length,
                "too_long": length > limit,
            }
        )
    too_long = [e for e in out if e["too_long"]]
    return {
        "song_id": song_id,
        "threshold": limit,
        "count": len(out),
        "too_long_count": len(too_long),
        "too_long": too_long,
        "ok": len(too_long) == 0,
    }


# ====================================================================
# Placeholders / cover images    (V3 U7 - global default placeholder)
#
# U7 introduces the *global* default placeholder. U8 will add a per-list
# override and the resolution rule `list.custom_placeholder ?:
# global.default`.  Images live as BLOBs in `placeholder_images`; the
# singleton `placeholder_config` row id=1 holds the global default pointer.
# Changing the global default never deletes the previous image's bytes, so
# it stays selectable later (spec 7.3).
# ====================================================================
PLACEHOLDER_MAX_BYTES = 8 * 1024 * 1024  # 8 MB cap on "wgraj wlasny"
PLACEHOLDER_MIMES = (
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/gif",
    "image/webp",
)


# ---- image signature (magic-number) check — U9 "poprawność zapisu" ----
# Validates that the *bytes* are structurally a real image of the declared
# MIME type.  We don't have Pillow, so this is a pure-stdlib check of the
# file's leading bytes.  Without this, a file labelled "image/png" but
# containing arbitrary text would be stored, corrupting the display.
#
# Signatures: standard magic bytes for PNG, JPEG, GIF, WEBP.
_IMAGE_SIG: dict = {
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
    "image/jpg": b"\xff\xd8\xff",
    "image/gif": b"GIF8",  # shared prefix of GIF87a/GIF89a (both accepted
    # by the per-format check below)
    "image/webp": b"RIFF",
}


def _image_signature_ok(mime: str, data: bytes) -> bool:
    """Return True when *data* starts with the magic signature that matches
    *mime*.  This validates that the BLOB is at least structurally consistent
    with its declared MIME type — i.e. we're storing a *real* image, not an
    arbitrary file that was merely labelled as one.  Returns True for mimes
    not in ``_IMAGE_SIG`` (the allow-list check in ``add_placeholder_image``
    has already verified the mime is known)."""
    if not data:
        return False
    sig = _IMAGE_SIG.get(mime)
    if sig is None:
        return True  # unknown mime: let the caller's allowlist be the gate
    if not data.startswith(sig):
        return False
    # Extra checks for formats with variant magic bytes
    if mime == "image/gif":
        return data[:6] in (b"GIF87a", b"GIF89a")
    if mime == "image/webp":
        return len(data) >= 12 and data[8:12] == b"WEBP"
    return True


def add_placeholder_image(s: Session, name: str, mime: str, data: bytes) -> dict:
    """Store a new placeholder image, return its public id.

     `name` is a human label; `data` is the raw image bytes.  Nothing is
    ever deleted here, so existing placeholders survive a "set as default".

     V3 U9 adds an integrity check: the raw bytes must start with the magic
     signature of the declared MIME type, so a file mislabelled as an image
     (or an actual corruption during transfer) is rejected with a 400 rather
     than silently corrupting the stored BLOB.
    """
    name = (name or "Obraz").strip()[:128] or "Obraz"
    mime = (mime or "").lower()
    data = data or b""
    if mime not in PLACEHOLDER_MIMES:
        raise ValueError("unsupported image type: %r" % mime)
    if len(data) > PLACEHOLDER_MAX_BYTES:
        raise ValueError("image too large (>%d bytes)" % PLACEHOLDER_MAX_BYTES)
    if not _image_signature_ok(mime, data):
        raise ValueError("invalid image data: bytes don't match %s" % mime)
    img = PlaceholderImageTable(name=name, mime=mime, data=data, size=len(data))
    s.add(img)
    # Invalidate any stale thumbnail for this (new) id, if present.
    try:
        from .thumbnails import delete_thumbnail

        delete_thumbnail(img.id)
    except Exception:
        pass
    s.commit()
    s.refresh(img)
    return {
        "id": img.id,
        "name": img.name,
        "mime": img.mime,
        "size": img.size,
        "updated_at": img.updated_at.isoformat() if img.updated_at else None,
    }


def list_placeholder_images(s: Session) -> list:
    """All available placeholder images, newest first; marks the global."""
    default_id = get_placeholder_config(s).get("global_default_image_id")
    imgs = s.query(PlaceholderImageTable).order_by(PlaceholderImageTable.id.desc()).all()
    return [
        {
            "id": im.id,
            "name": im.name,
            "mime": im.mime,
            "size": im.size,
            "is_default": im.id == default_id,
            "updated_at": im.updated_at.isoformat() if im.updated_at else None,
        }
        for im in imgs
    ]


def get_placeholder_image_bytes(s: Session, image_id: int):
    """Return raw bytes + metadata for one image, or None if missing."""
    img = s.get(PlaceholderImageTable, image_id)
    if img is None:
        return None
    return {
        "id": img.id,
        "name": img.name,
        "mime": img.mime,
        "size": img.size,
        "data": img.data or b"",
        "updated_at": img.updated_at.isoformat() if img.updated_at else None,
    }


def delete_placeholder_image(s: Session, image_id: int) -> bool:
    """Delete an image; refuses to delete the current global default.

    Also removes the derived thumbnail from the disk cache (best effort)
    so a deleted image never leaves a stale /api/placeholders/thumb/{id}.
    """
    if get_placeholder_config(s).get("global_default_image_id") == image_id:
        raise ValueError("cannot delete the global default placeholder")
    img = s.get(PlaceholderImageTable, image_id)
    if img is None:
        return False
    s.delete(img)
    s.commit()
    try:
        from .thumbnails import delete_thumbnail

        delete_thumbnail(image_id)
    except Exception:
        pass  # a missing cache file must never break a delete
    return True


def get_placeholder_config(s: Session) -> dict:
    """Singleton config row (created on first read): global default + background.

    Returns both `global_default_image_id` (zaślepka) and `background_image_id`
    (obrazek pod tekstem), plus `stub_color` and `updated_at`.
    """
    row = s.get(PlaceholderConfigTable, 1)
    if row is None:
        row = PlaceholderConfigTable(id=1, global_default_image_id=None, background_image_id=None)
        s.add(row)
        s.commit()
    return {
        "global_default_image_id": row.global_default_image_id,
        "background_image_id": row.background_image_id,
        "stub_color": getattr(row, "stub_color", None),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def set_global_default_placeholder(s: Session, image_id: int | None) -> dict:
    """Point the global default at an image id (or None to clear it).

    Non-null ids must resolve to an existing image.  The chosen image's
    bytes are untouched, so the *previous* default stays selectable.
    """
    row = s.get(PlaceholderConfigTable, 1)
    if row is None:
        row = PlaceholderConfigTable(id=1, global_default_image_id=None)
        s.add(row)
    if image_id is not None:
        img = s.get(PlaceholderImageTable, image_id)
        if img is None:
            raise ValueError("no such placeholder image: %r" % image_id)
    row.global_default_image_id = image_id
    s.add(row)
    s.commit()
    return {
        "global_default_image_id": row.global_default_image_id,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def set_background_image(s: Session, image_id: int | None) -> dict:
    """Point the background pointer at an image id (or None to clear it).

    Non-null ids must resolve to an existing image.  The chosen image's
    bytes are untouched, so the *previous* background stays selectable.
    """
    row = s.get(PlaceholderConfigTable, 1)
    if row is None:
        row = PlaceholderConfigTable(id=1, global_default_image_id=None, background_image_id=None)
        s.add(row)
    if image_id is not None:
        img = s.get(PlaceholderImageTable, image_id)
        if img is None:
            raise ValueError("no such placeholder image: %r" % image_id)
    row.background_image_id = image_id
    s.add(row)
    s.commit()
    return {
        "background_image_id": row.background_image_id,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def set_stub_color(s: Session, color: str) -> str:
    """Set a solid-color stub (hex string like '#1e3a5f').

    Clears any previous color stub.  The value is validated and stored
    in the config table; it is returned on every state GET.
    """
    color = (color or "").strip()
    if color and not color.startswith("#"):
        color = "#" + color
    if color and not (len(color) == 7 and all(c in "0123456789abcdefABCDEF" for c in color[1:])):
        raise ValueError("invalid hex color: %r" % color)
    row = s.get(PlaceholderConfigTable, 1)
    if row is None:
        row = PlaceholderConfigTable(id=1, global_default_image_id=None)
        s.add(row)
    row.stub_color = color if color else None
    s.add(row)
    s.commit()
    s.refresh(row)
    return row.stub_color or ""


def resolve_global_default_placeholder(s: Session, image: dict) -> dict | None:
    """Pick a placeholder to display: an explicit `image`, else the global.

    Mirrors the U8 per-list rule `custom ?: global`, evaluated at display
    time.  Returns the image dict (with `data` + `mime`) or None when
    neither is available.
    """
    image_id = image.get("id") if image else None
    if not image_id:
        image_id = get_placeholder_config(s).get("global_default_image_id")
    if not image_id:
        return None
    img = s.get(PlaceholderImageTable, image_id)
    if img is None:
        return None
    return {
        "id": img.id,
        "name": img.name,
        "mime": img.mime,
        "size": img.size,
        "data": img.data or b"",
        "updated_at": img.updated_at.isoformat() if img.updated_at else None,
    }


def resolve_background_image(s: Session) -> dict | None:
    """Return the background image dict (with `data` + `mime`) or None.

    Looks up `placeholder_config.background_image_id` and resolves the image
    from the `placeholder_images` table.  Returns None when no background
    image is configured.
    """
    image_id = get_placeholder_config(s).get("background_image_id")
    if not image_id:
        return None
    img = s.get(PlaceholderImageTable, image_id)
    if img is None:
        return None
    return {
        "id": img.id,
        "name": img.name,
        "mime": img.mime,
        "size": img.size,
        "data": img.data or b"",
        "updated_at": img.updated_at.isoformat() if img.updated_at else None,
    }


# --- V3 U8: per-list (per-event) placeholder override ------------------------
# `list.custom_placeholder ?: global.default`, evaluated at display time.
def get_list_placeholder_id(s: Session, event_id: int) -> int | None:
    """Return the event's per-list placeholder image id, or None (uses global)."""
    ev = s.get(EventTable, event_id)
    return ev.custom_placeholder if ev is not None else None


def set_list_placeholder(s: Session, event_id: int, image_id: int | None) -> dict:
    """Point an event's per-list placeholder at an image id (None clears it).

    A non-null id must resolve to an existing image.  Clearing to None makes
    the event fall back to the global default.
    """
    ev = s.get(EventTable, event_id)
    if ev is None:
        raise ValueError("no such event: %r" % event_id)
    if image_id is not None:
        img = s.get(PlaceholderImageTable, image_id)
        if img is None:
            raise ValueError("no such placeholder image: %r" % image_id)
        ev.custom_placeholder = image_id
    else:
        ev.custom_placeholder = None
    s.commit()
    s.refresh(ev)
    return {"event_id": event_id, "custom_placeholder": ev.custom_placeholder}


def resolve_event_placeholder(s: Session, event_id: int) -> dict | None:
    """Resolve the placeholder to display for an event: this list's custom
    override, else the global default.  Returns the image dict (with `data` +
    `mime`) or None when neither is set.  If a color stub is set, returns
    a dict with `'color'` instead of image data.
    """
    image_id = get_list_placeholder_id(s, event_id)
    if image_id is None:
        image_id = get_placeholder_config(s).get("global_default_image_id")
    if not image_id:
        cfg = get_placeholder_config(s)
        color = cfg.get("stub_color")
        if color:
            return {"color": color, "name": "Zaślepka", "id": 0, "is_stub_color": True}
        return None
    img = s.get(PlaceholderImageTable, image_id)
    if img is None:
        return None
    return {
        "id": img.id,
        "name": img.name,
        "mime": img.mime,
        "size": img.size,
        "data": img.data or b"",
    }


def blocks_text(slides) -> str:
    """Render slides as a tagged block list (same format the editor uses).

    Each slide: optional ``[zwrotka|refren|most|inna]`` tag line, then the
    slide text.  Blocks are separated by a ``---`` line.  Verses get a tag,
    choruses get ``[refren]``, bridges ``[most]``; ``other`` and any unknown
    type render with no tag (the editor treats an untagged block as „inna”).
    Round-trips with the editor's block parser, so copy/paste between the
    control panel and the editor preserves multi-line slides and types.
    """
    tag_for = {"verse": "[zwrotka]", "chorus": "[refren]", "bridge": "[most]"}
    blocks = []
    for sl in slides:
        tag = tag_for.get(sl.type, "")
        body = sl.text or ""
        blocks.append((tag + "\n" if tag else "") + body)
    return "\n\n---\n\n".join(blocks)
