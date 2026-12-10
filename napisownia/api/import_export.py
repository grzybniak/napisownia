"""Import / Export API: songs, playlists, placeholders.

Three self-contained resource families, each with a GET export and a POST
import:

  * songs        the full song library (metadata + slides)
  * playlists    the event lists (metadata + the songs in them)
  * placeholders the custom cover images (base64) + the global default +
                 the stub colour

Export endpoints are public (read-only). Import endpoints require a valid
CONTROL session (``require_control``).

Import never deletes.  A resource whose **title / name** matches an existing
one is **fully overwritten** (metadata + slides / song list / image bytes);
anything new is added.  Nothing that is absent from the import file is removed.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status

from ..core.config import get_settings
from ..core.db import (
    EventSongTable,
    EventTable,
    PlaceholderImageTable,
    SlideTable,
    SongTable,
)
from ..domain import SlideType
from ..services import catalog as ct
from .auth import require_control

router = APIRouter(prefix="/api", tags=["import-export"])

NA_ROOT_URL_ = get_settings().root

NA_ROOT_JS = (
    f"const NA_ROOT_URL = {json.dumps(NA_ROOT_URL_)};\n"
    "// Root-relative URLs below start from NA_ROOT_URL, so they also work\n"
    "// under a base path (NAPISOWNIA_BASE_PREFIX); at the host root it is ''.\n"
)


VERSION = 1


def _sm(request: Request):
    return request.app.state.sessionmaker


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm(v) -> str:
    return (v or "").strip()


# ===========================================================================
# SONGS
# ===========================================================================
def _song_dict(r: SongTable) -> dict:
    slides = sorted(r.slides, key=lambda x: x.order)
    return {
        "title": r.title or "",
        "author": r.author or "",
        "lyricist": r.lyricist or "",
        "performer": r.performer or "",
        "key": r.key or "",
        "tempo": r.tempo or "",
        "notes": r.notes or "",
        "link": r.link or "",
        "tags": [t.strip() for t in (r.tags or "").split(",") if t.strip()],
        "slides": [{"text": sl.text or "", "type": sl.type, "order": sl.order}
                   for sl in slides],
    }


def _apply_song_fields(row: SongTable, item: dict) -> None:
    row.title = _norm(item.get("title"))
    row.author = _norm(item.get("author"))
    row.lyricist = _norm(item.get("lyricist"))
    row.performer = _norm(item.get("performer"))
    row.key = _norm(item.get("key"))
    row.tempo = _norm(item.get("tempo"))
    row.notes = _norm(item.get("notes"))
    row.link = _norm(item.get("link"))
    tags = item.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    row.tags = ",".join(t.strip() for t in tags if t and t.strip())


def _replace_slides(session, song_id: int, slides: list) -> int:
    """Replace a song's slides wholesale (delete-orphan cascade would also
    work, but an explicit delete keeps the order deterministic)."""
    row = session.get(SongTable, song_id)
    if row is None:
        return 0
    for sl in list(row.slides):
        session.delete(sl)
    session.flush()
    n = 0
    for sld in slides:
        if not isinstance(sld, dict):
            continue
        session.add(SlideTable(
            song_id=song_id,
            text=_norm(sld.get("text")),
            type=SlideType.coerce(sld.get("type", "other")).value,
            order=int(sld.get("order", n) or 0),
        ))
        n += 1
    return n


@router.get("/export/songs")
def export_songs(request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        rows = s.query(SongTable).order_by(SongTable.title).all()
        songs = [_song_dict(r) for r in rows]
    return {"version": VERSION, "kind": "songs", "exported_at": _now_iso(),
            "count": len(songs), "songs": songs}


@router.post("/import/songs", dependencies=[Depends(require_control)])
def import_songs(request: Request, payload: dict = Body(...)) -> dict:
    data = payload if isinstance(payload, dict) else {}
    incoming = data.get("songs")
    if not isinstance(incoming, list):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "expected {'songs': [...]}")
    sm = _sm(request)
    added = updated = skipped = 0
    with sm() as s:
        existing = {(r.title or "").strip().lower(): r
                    for r in s.query(SongTable).all()}
        for item in incoming:
            if not isinstance(item, dict):
                skipped += 1
                continue
            title = _norm(item.get("title"))
            if not title:
                skipped += 1
                continue
            key = title.lower()
            slides = item.get("slides") or []
            row = existing.get(key)
            if row is not None:
                _apply_song_fields(row, item)
                _replace_slides(s, row.id, slides)
                updated += 1
            else:
                row = SongTable(title=title)
                _apply_song_fields(row, item)
                s.add(row)
                s.flush()
                _replace_slides(s, row.id, slides)
                existing[key] = row
                added += 1
        s.commit()
    return {"kind": "songs", "added": added, "updated": updated,
            "skipped": skipped, "total": len(incoming)}


# ===========================================================================
# PLAYLISTS  (events + their songs)
# ===========================================================================
def _event_dict(e: EventTable, s) -> dict:
    cp_name = None
    if e.custom_placeholder is not None:
        img = s.get(PlaceholderImageTable, e.custom_placeholder)
        cp_name = img.name if img is not None else None
    return {
        "name": e.name or "",
        "date": e.date or "",
        "description": e.description or "",
        "custom_placeholder_name": cp_name,
        "songs": [
            {"title": (lk.title_override or song.title) if song else "",
             "title_override": lk.title_override or "",
             "order": lk.order}
            for lk in sorted(e.songs, key=lambda x: x.order)
            for song in [ct.get_song_by_id(s, lk.song_id)]
        ],
    }


@router.get("/export/playlists")
def export_playlists(request: Request, name: str | None = None) -> dict:
    sm = _sm(request)
    with sm() as s:
        rows = list(s.query(EventTable).all())
        if name is not None and _norm(name):
            # Exact match, case-insensitive (names are unique-ish in practice);
            # an unknown name exports zero events, not an error — the UI only
            # offers names that exist, so this is defensive.
            rows = [e for e in rows
                    if (e.name or "").strip().lower() == _norm(name).lower()]
        events = [_event_dict(e, s)
                  for e in sorted(rows, key=lambda x: x.name)]
    return {"version": VERSION, "kind": "playlists", "exported_at": _now_iso(),
            "count": len(events), "events": events}


@router.get("/playlists/options")
def playlist_options(request: Request) -> dict:
    """Names of all playlists (for the export selector on /import-export)."""
    sm = _sm(request)
    with sm() as s:
        names = sorted((e.name or "") for e in s.query(EventTable).all()
                       if (e.name or "").strip())
    return {"names": names}


def _resolve_placeholder_id(s, name: str | None) -> int | None:
    """Map a placeholder *name* to an existing image id, or None."""
    if not name:
        return None
    img = s.query(PlaceholderImageTable).filter(
        PlaceholderImageTable.name == name).first()
    return img.id if img is not None else None


def _replace_event_songs(s, event_id: int, items: list) -> tuple:
    """Replace an event's song links, resolving each by song *title* against
    the current library.  Returns (linked, missing_titles)."""
    ev = s.get(EventTable, event_id)
    if ev is None:
        return 0, []
    by_title = {_norm(r.title).lower(): r
                for r in s.query(SongTable).all()}
    for lk in list(ev.songs):
        s.delete(lk)
    s.flush()
    linked, missing = 0, []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        t = _norm(it.get("title"))
        if not t:
            continue
        song = by_title.get(t.lower())
        if song is None:
            missing.append(t)
            continue
        s.add(EventSongTable(event_id=event_id, song_id=song.id, order=i,
                             title_override=_norm(it.get("title_override"))))
        linked += 1
    return linked, missing


@router.post("/import/playlists", dependencies=[Depends(require_control)])
def import_playlists(request: Request, payload: dict = Body(...)) -> dict:
    data = payload if isinstance(payload, dict) else {}
    incoming = data.get("playlists")
    if incoming is None:
        incoming = data.get("events")
    if not isinstance(incoming, list):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "expected {'playlists': [...]}")
    sm = _sm(request)
    added = updated = 0
    total_linked = 0
    missing: list[str] = []
    with sm() as s:
        existing = {(e.name or "").strip().lower(): e
                    for e in s.query(EventTable).all()}
        for item in incoming:
            if not isinstance(item, dict):
                continue
            name = _norm(item.get("name"))
            if not name:
                continue
            key = name.lower()
            songs = item.get("songs") or []
            cp_name = _norm(item.get("custom_placeholder_name")) or None
            cp_id = _resolve_placeholder_id(s, cp_name) if cp_name else None
            ev = existing.get(key)
            if ev is not None:
                ev.name = name
                if item.get("date") is not None:
                    ev.date = _norm(item.get("date"))
                if item.get("description") is not None:
                    ev.description = _norm(item.get("description"))
                if cp_name:
                    ev.custom_placeholder = cp_id
                linked, miss = _replace_event_songs(s, ev.id, songs)
                updated += 1
            else:
                ev = EventTable(name=name,
                                date=_norm(item.get("date")),
                                description=_norm(item.get("description")))
                if cp_name:
                    ev.custom_placeholder = cp_id
                s.add(ev)
                s.flush()
                linked, miss = _replace_event_songs(s, ev.id, songs)
                existing[key] = ev
                added += 1
            total_linked += linked
            missing.extend(miss)
        s.commit()
    return {"kind": "playlists", "added": added, "updated": updated,
            "songs_linked": total_linked,
            "missing_songs": sorted(set(missing)),
            "total": len(incoming)}


# ===========================================================================
# PLACEHOLDERS  (custom images + global default + stub colour)
# ===========================================================================
@router.get("/export/placeholders")
def export_placeholders(request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        cfg = ct.get_placeholder_config(s)
        default_id = cfg.get("global_default_image_id")
        stub = cfg.get("stub_color")
        default_name = None
        if default_id is not None:
            img = s.get(PlaceholderImageTable, default_id)
            default_name = img.name if img is not None else None
        images = []
        for im in s.query(PlaceholderImageTable).order_by(
                PlaceholderImageTable.id).all():
            images.append({
                "name": im.name, "mime": im.mime, "size": im.size,
                "data_b64": base64.b64encode(im.data or b"").decode("ascii"),
            })
    return {"version": VERSION, "kind": "placeholders",
            "exported_at": _now_iso(),
            "global_default_name": default_name, "stub_color": stub,
            "count": len(images), "images": images}


def _upsert_image(s, item: dict) -> str:
    """Upsert one placeholder image by name.

    Returns 'added' / 'updated' on success, or 'skipped' when the base64
    payload is malformed — a single bad row must not abort the whole import
    (b64decode raises on invalid input; we catch it and move on).
    """
    name = _norm(item.get("name")) or "Obraz"
    mime = _norm(item.get("mime")).lower()
    b64 = item.get("data_b64")
    if isinstance(b64, str):
        try:
            data = base64.b64decode(b64)
        except Exception:
            return "skipped"
    else:
        data = b""
    img = s.query(PlaceholderImageTable).filter(
        PlaceholderImageTable.name == name).first()
    if img is not None:
        img.mime = mime
        img.data = data
        img.size = len(data)
        return "updated"
    s.add(PlaceholderImageTable(name=name, mime=mime, data=data,
                                size=len(data)))
    return "added"


@router.post("/import/placeholders",
             dependencies=[Depends(require_control)])
def import_placeholders(request: Request, payload: dict = Body(...)) -> dict:
    data = payload if isinstance(payload, dict) else {}
    images = data.get("images")
    if not isinstance(images, list):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "expected {'images': [...]}")
    sm = _sm(request)
    added = updated = skipped = 0
    with sm() as s:
        for item in images:
            if not isinstance(item, dict):
                continue
            if not _norm(item.get("name")):
                continue
            res = _upsert_image(s, item)
            added += res == "added"
            updated += res == "updated"
            skipped += res == "skipped"
        # stub colour (free-form, None = leave unchanged)
        if isinstance(data.get("stub_color"), str) and data["stub_color"]:
            ct.set_stub_color(s, data["stub_color"])
        # global default: resolved by name AFTER the upserts
        gname = _norm(data.get("global_default_name")) or None
        if gname:
            img = s.query(PlaceholderImageTable).filter(
                PlaceholderImageTable.name == gname).first()
            if img is not None:
                ct.set_global_default_placeholder(s, img.id)
        # ALWAYS commit: an import without global_default_name (or stub_color)
        # must still persist the image upserts — committing only inside the
        # gname branch silently rolled back every image write.
        s.commit()
    return {"kind": "placeholders", "added": added, "updated": updated,
            "skipped": skipped,
            "global_default": _norm(data.get("global_default_name")) or None,
            "stub_color": data.get("stub_color"), "total": len(images)}


# ===========================================================================
# SYNC  (4.b) — full-library read snapshot: paste each section into its
# corresponding /import/* endpoint without transformation.
# ===========================================================================
@router.get("/sync")
def sync_snapshot(request: Request) -> dict:
    """Full-library sync snapshot (4.b) — read-only (no token, like export).

    The response nests the three export payloads — each reusing the exact
    same shape the import endpoints consume — so a remote copy pulls this
    after login and pastes each section into ``/import/songs``,
    ``/import/playlists`` and ``/import/placeholders`` as-is.  The
    upsert-by-title / by-name semantics keep the two copies convergent.
    """
    sm = _sm(request)
    with sm() as s:
        songs = [_song_dict(r) for r in s.query(SongTable).all()]
        events = [_event_dict(e, s)
                  for e in s.query(EventTable).order_by(EventTable.name).all()]
        cfg = ct.get_placeholder_config(s)
        default_id = cfg.get("global_default_image_id")
        default_name = None
        if default_id is not None:
            img = s.get(PlaceholderImageTable, default_id)
            default_name = img.name if img is not None else None
        images = [{
            "name": im.name, "mime": im.mime, "size": im.size,
            "data_b64": base64.b64encode(im.data or b"").decode("ascii"),
        } for im in s.query(PlaceholderImageTable)
                 .order_by(PlaceholderImageTable.id).all()]
    return {
        "version": VERSION,
        "kind": "sync",
        "exported_at": _now_iso(),
        "songs": songs,
        "playlists": {
            "events": events,
            "global_default_name": default_name,
            "stub_color": cfg.get("stub_color"),
        },
        "placeholders": {"images": images},
        "counts": {"songs": len(songs), "playlists": len(events),
                   "images": len(images)},
    }
