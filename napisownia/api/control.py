"""CONTROL API router: login, song/event CRUD, presentation actions.

Mounted under /api.  Write endpoints require a valid CONTROL session cookie
(require_control dependency).  GET endpoints are public so the control panel
can fetch initial data before login.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile, status

from ..core.config import get_settings
from ..core.db import SlideTable
from ..domain import SlideType
from ..services import catalog as ct
from ..services import printing as pr
from ..services.presentation import PresentationService
from .auth import COOKIE, is_control_logged_in, issue_token, login_ok, require_control
from .schemas import (
    CustomTextIn,
    EventIdIn,
    EventIn,
    EventSongIn,
    EventSongReorderIn,
    EventUpdate,
    LoginIn,
    ProfileFieldsIn,
    ProfileIn,
    SelectIn,
    SetListPlaceholder,
    SetPlaceholderDefault,
    SlideIn,
    SlideReorderIn,
    SlideUpdate,
    SongIn,
    SongTextIn,
    StepEventSongIn,
    StubColorIn,
)

router = APIRouter(prefix="/api", tags=["control"])

NA_ROOT_URL_ = get_settings().root

NA_ROOT_JS = (
    f"const NA_ROOT_URL = {json.dumps(NA_ROOT_URL_)};\n"
    "// Root-relative URLs below start from NA_ROOT_URL, so they also work\n"
    "// under a base path (NAPISOWNIA_BASE_PREFIX); at the host root it is ''.\n"
)


def _svc(request: Request) -> PresentationService:
    return request.app.state.service


def _sm(request: Request):
    return request.app.state.sessionmaker


# --- AUTH -----------------------------------------------------------------


@router.post("/auth/login")
def api_login(body: LoginIn, response: Response, request: Request) -> dict:
    if not login_ok(body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="wrong password")
    token = issue_token()
    response.set_cookie(
        key=COOKIE, value=token, max_age=get_settings().session_ttl_seconds, httponly=True, samesite="lax", path="/"
    )
    # Cross-origin sync clients can't read the HttpOnly cookie, so the
    # token is returned in the body too (use it as an Authorization Bearer
    # header from the /import-* endpoints).
    return {"ok": True, "token": token}


@router.post("/auth/logout")
def api_logout(response: Response, request: Request) -> dict:
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def api_me(request: Request) -> dict:
    """Public — tells the frontend whether the session cookie is valid."""
    return {"logged_in": is_control_logged_in(request)}


# --- STATE + PROFILES (public read) --------------------------------------


@router.get("/state")
def api_state(request: Request) -> dict:
    return _svc(request).render_payload(mode="control")


@router.get("/profiles")
def api_profiles(request: Request) -> list:
    sm = _sm(request)
    with sm() as s:
        return [
            {
                "id": p.id,
                "name": p.name,
                "font_size": p.font_size,
                "font": p.font,
                "alignment": p.alignment,
                "aspect": p.aspect,
            }
            for p in ct.list_profiles(s)
        ]


@router.put("/profiles/active", dependencies=[Depends(require_control)])
def api_update_active_profile(body: ProfileFieldsIn, request: Request) -> dict:
    """Edit the ACTIVE profile's typography in place (gated).

    /control is the default profile itself — no profile-choosing UI.  The
    editable fields (font, font_size, line_height, width, alignment) are written
    to the currently active profile (created as a default if none exists) and the
    state is re-applied, so a broadcast reaches /display, which re-renders from
    the same active profile.  Only the fields the operator sent are applied."""
    svc = _svc(request)
    sm = _sm(request)
    with sm() as s:
        st = svc.get_state()
        pid = st.active_profile_id
        if pid is None:
            # No active profile yet: create the default one and activate it.
            prow = ct.create_profile(s, name="Domyślny")
            svc.set_profile(prow.id)
            pid = prow.id
        else:
            prow = ct.get_profile(s, pid)
            if prow is None:  # dangling id → fall back to a default
                prow = ct.create_profile(s, name="Domyślny")
                svc.set_profile(prow.id)
                pid = prow.id
        fields = body.model_dump(exclude_none=True)
        if fields:
            ct.update_profile(s, pid, **fields)
        prow = ct.get_profile(s, pid)
    # Re-apply the (now profile-updated) state so /display re-renders.
    svc.apply(svc.get_state())
    return {
        "ok": True,
        "profile": {
            "id": pid,
            "name": prow.name,
            "font": prow.font,
            "font_size": prow.font_size,
            "line_height": prow.line_height,
            "width": prow.width,
            "alignment": prow.alignment,
        },
    }


# --- SONG CRUD (gated) -----------------------------------------------------


@router.get("/songs")
def api_list_songs(request: Request) -> list:
    sm = _sm(request)
    with sm() as s:
        return [
            {"id": r.id, "title": r.title, "author": r.author, "slide_count": len(r.slides)} for r in ct.list_songs(s)
        ]


@router.post("/songs", dependencies=[Depends(require_control)])
def api_create_song(body: SongIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.create_song(
            s,
            body.title,
            body.author,
            body.tags,
            lyricist=body.lyricist,
            performer=body.performer,
            key=body.key,
            tempo=body.tempo,
            notes=body.notes,
            link=body.link,
        )
        return {
            "id": row.id,
            "title": row.title,
            "author": row.author,
            "lyricist": row.lyricist or "",
            "performer": row.performer or "",
            "key": row.key or "",
            "tempo": row.tempo or "",
            "notes": row.notes or "",
            "link": row.link or "",
        }


@router.put("/songs/{song_id}")
def api_update_song(song_id: int, body: SongIn, request: Request, _: None = Depends(require_control)) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.update_song(
            s,
            song_id,
            body.title,
            body.author,
            body.tags,
            lyricist=body.lyricist,
            performer=body.performer,
            key=body.key,
            tempo=body.tempo,
            notes=body.notes,
            link=body.link,
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found")
        return {
            "id": row.id,
            "title": row.title,
            "author": row.author,
            "lyricist": row.lyricist or "",
            "performer": row.performer or "",
            "key": row.key or "",
            "tempo": row.tempo or "",
            "notes": row.notes or "",
            "link": row.link or "",
        }


@router.delete("/songs/{song_id}")
def api_delete_song(song_id: int, request: Request, _: None = Depends(require_control)) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.delete_song(s, song_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found")
        return {"ok": True}


# U6: GET full song (incl. slides text) for the editor screen.
@router.get("/songs/{song_id}/full")
def api_get_song_full(song_id: int, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.get_song(s, song_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found")
        slides = sorted(row.slides, key=lambda x: x.order)
        return {
            "id": row.id,
            "title": row.title,
            "author": row.author or "",
            "lyricist": row.lyricist or "",
            "performer": row.performer or "",
            "key": row.key or "",
            "tempo": row.tempo or "",
            "notes": row.notes or "",
            "link": row.link or "",
            "slides": [{"id": sl.id, "text": sl.text, "type": sl.type, "order": sl.order} for sl in slides],
            # joined text for quick copy/paste — same block/tag format the
            # editor uses, so copy → paste into the editor round-trips.
            "text": ct.blocks_text(slides),
        }


# U6: PUT song text — bulk replace all slides plus update title/author.
@router.put("/songs/{song_id}/text", dependencies=[Depends(require_control)])
def api_update_song_text(song_id: int, body: SongTextIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.get_song(s, song_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found")
        # update title/author/link if provided
        if body.title is not None:
            row.title = body.title
        if body.author is not None:
            row.author = body.author or ""
        if body.link is not None:
            row.link = body.link or ""
        if body.key is not None:
            row.key = body.key or ""
        if body.tempo is not None:
            row.tempo = body.tempo or ""
        if body.notes is not None:
            row.notes = body.notes or ""
        existing_slides = sorted(row.slides, key=lambda sl: sl.order)
        slide_count = len(existing_slides)
        existing_types = [sl.type for sl in existing_slides]
        s.commit()
        s.refresh(row)
        # clear existing slides
        for sl in list(row.slides):
            s.delete(sl)
        s.commit()
        s.refresh(row)
        # The editor explicitly preserves the existing slide count. The
        # general bulk API still supports replacing a song with new slides.
        incoming = list(body.slides)
        if body.preserve_slide_count:
            incoming = incoming[:slide_count]
            if len(incoming) < slide_count:
                incoming.extend({"text": "", "type": existing_types[i]} for i in range(len(incoming), slide_count))
        for i, slide in enumerate(incoming):
            sl_text = str(slide.get("text", "") if isinstance(slide, dict) else slide)
            stype = slide.get("type", "other") if isinstance(slide, dict) else "other"
            stype = SlideType.coerce(stype).value
            new_sl = SlideTable(song_id=row.id, text=sl_text, type=stype, order=i)
            row.slides.append(new_sl)
        s.commit()
        s.refresh(row)
        return {
            "id": row.id,
            "title": row.title,
            "slides": len(row.slides),
        }


# --- SLIDES (gated) --------------------------------------------------------


@router.post("/songs/{song_id}/slides")
def api_add_slide(song_id: int, body: SlideIn, request: Request, _: None = Depends(require_control)) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            sl = ct.add_slide(s, song_id, body.text, body.type, body.order)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found") from None
        return {"id": sl.id, "text": sl.text, "order": sl.order}


# Krok 9 (§4 edytor piosenek): update / delete / reorder of a single slide.
# catalog.update_slide / delete_slide / reorder_slides już istniały,
# ale NIGDY nie były podłączone do HTTP.


@router.put("/songs/{song_id}/slides/{slide_id}", dependencies=[Depends(require_control)])
def api_update_slide(song_id: int, slide_id: int, body: SlideUpdate, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        sl = ct.update_slide(s, slide_id, body.text, body.type)
        if sl is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "slide not found")
        # cross-check the slide really belongs to this song
        if sl.song_id != song_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "slide not in song")
        return {"id": sl.id, "text": sl.text, "type": sl.type, "order": sl.order}


@router.delete("/songs/{song_id}/slides/{slide_id}", dependencies=[Depends(require_control)])
def api_delete_slide(song_id: int, slide_id: int, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        sl = s.get(SlideTable, slide_id)
        # resolve 404 before the catalogue op so an unknown id reads as missing
        if sl is None or sl.song_id != song_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "slide not found")
        ok = ct.delete_slide(s, slide_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "slide not found")
        return {"ok": True}


@router.put("/songs/{song_id}/slides", dependencies=[Depends(require_control)])
def api_reorder_slides(song_id: int, body: SlideReorderIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.reorder_slides(s, song_id, body.orders)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found")
        return {"ok": True, "song_id": song_id, "count": len(body.orders)}


# G5.1 (V2): slide-length warning.  Spec §6/§9: warn the operator when a
# slide's text exceeds `max_slide_warning_chars` so it fits on the display.
# Public read, like the other song/slide endpoints.
@router.get("/songs/{song_id}/check")
def api_check_song(song_id: int, request: Request, max_chars: int | None = None) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            return ct.check_song(s, song_id, max_chars)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found") from None


# --- PRESENTATION ACTIONS (gated) -----------------------------------------


@router.post("/state/next")
def api_next(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).next()
    return _svc(request).render_payload(mode="control")


@router.post("/state/prev")
def api_prev(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).prev()
    return _svc(request).render_payload(mode="control")


@router.post("/state/cover")
def api_cover(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).toggle_cover()
    return _svc(request).render_payload(mode="control")


@router.post("/state/qr")
def api_qr(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).toggle_qr()
    return _svc(request).render_payload(mode="control")


@router.post("/state/background")
def api_background(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).toggle_background()
    return _svc(request).render_payload(mode="control")


# V4: toggle the ad-hoc custom text on/off.  Mirrors /state/background (a
# dedicated toggle that flips `custom_text_on` without touching the stored
# text).  The #status button calls this; the #custom textarea autosave calls
# /state/custom-text with {text}.
@router.post("/state/custom", dependencies=[Depends(require_control)])
def api_custom_toggle(request: Request) -> dict:
    _svc(request).toggle_custom_text()
    return _svc(request).render_payload(mode="control")


# --- V4 ad-hoc (swój tekst) --------------------------------------------------
# The operator types free-form text (dashboard-right, multi-line) and toggles
# it ON in #status: /display paints only that text instead of the active slide.
# OFF returns to the song.  Both `text` and `on` are optional; a missing field
# is left as-is.  Cover (zaślepka) and the QR keep priority over it.
@router.post("/state/custom-text", dependencies=[Depends(require_control)])
def api_custom_text(body: CustomTextIn, request: Request) -> dict:
    svc = _svc(request)
    if body.text is not None:
        svc.set_custom_text(body.text)
    if body.on is not None:
        svc.set_custom_text_on(body.on)
    return svc.render_payload(mode="control")


# G4 (V2): spec §8/§10 keyboard `Home`/`End` = jump to first / last slide.
# Domain first_slide()/last_slide(song) + service.first()/last() already exist;
# only the HTTP wiring was missing.  Gated like the sibling actions.


@router.post("/state/first")
def api_first(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).first()
    return _svc(request).render_payload(mode="control")


@router.post("/state/last")
def api_last(request: Request, _: None = Depends(require_control)) -> dict:
    _svc(request).last()
    return _svc(request).render_payload(mode="control")


# G6.2 (V2): the operator picks which event is active.  The service's
# set_event() already exists; only the HTTP wiring was missing.  Gated like
# the sibling actions; a non-existent event id maps to 404 (set_event raises
# KeyError, exactly like select_song for songs).
@router.post("/state/event", dependencies=[Depends(require_control)])
def api_set_event(body: EventIdIn, request: Request) -> dict:
    svc = _svc(request)
    try:
        svc.set_event(body.event_id)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found") from None
    return svc.render_payload(mode="control")


@router.post("/state/select", dependencies=[Depends(require_control)])
def api_select(body: SelectIn, request: Request) -> dict:
    svc = _svc(request)
    try:
        svc.select_song(body.song_id, body.event_id)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found") from None
    return svc.render_payload(mode="control")


# --- G3 (V2): confirmation workflow — „wybierz” → „potwierdź” (Enter) ---
# A song *proposed* (select-pending) is stashed WITHOUT starting it, so every
# client sees a „pending” selection while nobody's frame changes. Only
# /state/confirm turns it active (from slide 0); /state/cancel (Esc) drops it.
# All three are control-gated like /state/select.  See spec §6 / DoD #7/#9.


@router.post("/state/pending", dependencies=[Depends(require_control)])
def api_propose_song(body: SelectIn, request: Request) -> dict:
    svc = _svc(request)
    try:
        svc.propose_song(body.song_id, body.event_id)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "song not found") from None
    return svc.render_payload(mode="control")


@router.post("/state/confirm", dependencies=[Depends(require_control)])
def api_confirm_selection(request: Request) -> dict:
    svc = _svc(request)
    # Idempotent no-op when nothing is pending (returns current payload).
    svc.confirm_selection()
    return svc.render_payload(mode="control")


@router.post("/state/cancel", dependencies=[Depends(require_control)])
def api_cancel_selection(request: Request) -> dict:
    svc = _svc(request)
    svc.cancel_selection()
    return svc.render_payload(mode="control")


# --- U11: browse songs within the active list (left/right + ✓ confirm) ------
# A compact screen for live events has no room to list every song, so the
# operator scrolls through the active event's songs with ◀/▶ (these step the
# *pending* pick, not the live slide navigation).  The ✓ "Wybierz" button
# confirms that pick onto the live display.  Same control-gated REST pattern
# as /state/confirm and /state/cancel.


@router.post("/state/step", dependencies=[Depends(require_control)])
def api_step_event_song(body: StepEventSongIn, request: Request) -> dict:
    svc = _svc(request)
    try:
        svc.step_event_song(body.direction or 1)
    except KeyError:
        # pending event has no songs, or the event itself is unknown
        pass
    return svc.render_payload(mode="control")


@router.get("/state/pending-browse")
def api_pending_browse(request: Request) -> dict:
    """GET snapshot: current pending pick and its neighbours in the active list.

    Returned to the operator UI so ◀/▶ navigate *within the event list* (not
    across live slides).  The payload shape mirrors catalog.list_event_songs
     entries for each neighbour (song_id, title, slide_count, slide_preview).
    """
    svc = _svc(request)
    # get_pending_browse always returns a dict (never None); it already carries
    # event_name, count, index, and fully-populated prev/next/current song rows.
    browse = svc.get_pending_browse()
    return {"pending": browse}


# --- PROFILE (active, gated) ----------------------------------------------


@router.post("/state/profile", dependencies=[Depends(require_control)])
def api_set_profile(body: dict, request: Request) -> dict:
    pid = body.get("profile_id")
    if pid is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "profile_id required")
    _svc(request).set_profile(pid)
    return _svc(request).render_payload(mode="control")


# --- EVENTS CRUD (gated) ---------------------------------------------------


@router.get("/events")
def api_list_events(request: Request) -> list:
    sm = _sm(request)
    with sm() as s:
        return [
            {"id": e.id, "name": e.name, "date": e.date, "custom_placeholder": e.custom_placeholder}
            for e in ct.list_events(s)
        ]


@router.post("/events", dependencies=[Depends(require_control)])
def api_create_event(body: EventIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.create_event(s, body.name, body.date, body.description)
        return {"id": row.id, "name": row.name}


@router.post("/events/{event_id}/songs", dependencies=[Depends(require_control)])
def api_add_song_to_event(event_id: int, body: EventSongIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            link = ct.add_song_to_event(s, event_id, body.song_id, body.title_override)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found") from None
        return {"link_id": link.id, "link_order": link.order, "song_id": link.song_id}


@router.put("/events/{event_id}/songs", dependencies=[Depends(require_control)])
def api_reorder_event_songs(event_id: int, body: EventSongReorderIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.reorder_event_songs(s, event_id, body.orders)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
        return {"ok": True}


# V3 U8: per-list (per-event) placeholder override
# PUT /api/events/{event_id}/placeholder — set or clear custom_placeholder
# body: {"image_id": null | int}  null clears, int sets
@router.put("/events/{event_id}/placeholder", dependencies=[Depends(require_control)])
def api_set_event_placeholder(event_id: int, body: SetListPlaceholder, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            return ct.set_list_placeholder(s, event_id, body.image_id)
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "event not found or bad image_id") from None


# G2 (V2): edit/delete an event itself + remove a song from an event.
# catalog.update_event / delete_event / remove_song_from_event_by_id already
# exist (remove-by-id was added here, 2026-09-17 — the old
# remove_song_from_event took an *order*, G2 needs removal by *song_id*).
# Event delete cascades to its links via the ORM delete-orphan relationship.


# G6.1 (V2): the operator panel needs the current event's song queue.
# catalog.list_event_songs already returned an ordered [link+songs] view; only
# the HTTP wiring was missing.  Like the other list reads (GET /events,
# GET /songs) this is a public read — the mutating endpoints stay gated.
@router.get("/events/{event_id}/songs")
def api_list_event_songs(event_id: int, request: Request) -> list:
    sm = _sm(request)
    with sm() as s:
        try:
            return ct.list_event_songs(s, event_id)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found") from None


@router.put("/events/{event_id}", dependencies=[Depends(require_control)])
def api_update_event(event_id: int, body: EventUpdate, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        kwargs = {k: v for k, v in body.model_dump().items() if v is not None}
        row = ct.update_event(s, event_id, **kwargs)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
        return {"id": row.id, "name": row.name, "date": row.date, "description": row.description}


@router.delete("/events/{event_id}", dependencies=[Depends(require_control)])
def api_delete_event(event_id: int, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.delete_event(s, event_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
        return {"ok": True}


@router.delete("/events/{event_id}/songs/{song_id}", dependencies=[Depends(require_control)])
def api_remove_song_from_event(event_id: int, song_id: int, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.remove_song_from_event_by_id(s, event_id, song_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "song not in event")
        return {"ok": True, "event_id": event_id, "song_id": song_id}


# V4: position-keyed removal — deletes exactly one occurrence (EventSong.id), so
# an operator can remove a specific row even when the same song appears twice in
# the playlist.  The legacy by-song_id deletion stays for single-copy callers.
@router.delete("/events/{event_id}/songs/pos/{link_id}", dependencies=[Depends(require_control)])
def api_remove_song_from_event_by_link(event_id: int, link_id: int, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        ok = ct.remove_song_from_event_by_link(s, event_id, link_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "row not in event")
        return {"ok": True, "event_id": event_id, "link_id": link_id}


# --- PLACEHOLDERS / COVER IMAGES (V3 U7) ---------------------------------
# A placeholder is an image the operator can display on the projector (instead
# of, or before, song lyrics).  U7 stores the GLOBAL default; U8 (P1) adds a
# per-list override with resolution `list.custom_placeholder ?: global.default`.
# Images are stored as SQLite BLOBs (catalog.add_placeholder_image).  Uploads
# are validated to real image MIME types and kept -- never deleted -- so the
# global default can be re-pointed without losing the old bytes
#   POST    /api/placeholders          gated, multipart file -> new image
#   GET     /api/placeholders          public read -> [{id,name,mime,size,is_default}]
#   PUT     /api/placeholders/default  gated, {image_id|null} -> set/clear global default
#   GET     /api/placeholders/image/{id}  public read -> raw image bytes
#   GET     /api/placeholders/thumb/{id}  public read -> small cached JPEG thumbnail
#   DELETE  /api/placeholders/{id}    gated; refuses to remove the global default

import io

from fastapi.responses import StreamingResponse as _StreamResponse


@router.get("/placeholders")
def api_list_placeholders(request: Request) -> list:
    sm = _sm(request)
    with sm() as s:
        return ct.list_placeholder_images(s)


@router.get("/placeholders/image/{image_id}")
def api_get_placeholder(image_id: int, request: Request):
    sm = _sm(request)
    with sm() as s:
        info = ct.get_placeholder_image_bytes(s, image_id)
        if info is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "placeholder not found")
        return _StreamResponse(io.BytesIO(info["data"]), media_type=info["mime"])


@router.get("/placeholders/thumb/{image_id}")
def api_thumb_placeholder(image_id: int, request: Request):
    """Small JPEG thumbnail for the /control ZASLEPKA panel.

    The first call renders from the DB and caches the result on disk (next
    to the DB, in a thumbnails/ dir); every later call serves the cached
    file. When no thumbnail is possible (stub color, non-image, or no
    Pillow) the original bytes come back unchanged, so the existing preview
    always works.
    """
    sm = _sm(request)
    with sm() as s:
        info = ct.get_placeholder_image_bytes(s, image_id)
        if info is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "placeholder not found")
        from ..services.thumbnails import ensure

        hit = ensure(image_id, info["data"], info["mime"], info.get("updated_at"))
        if hit is None:
            return _StreamResponse(io.BytesIO(info["data"]), media_type=info["mime"])
        return _StreamResponse(hit["path"].open("rb"), media_type=hit["mime"])


@router.post("/placeholders", dependencies=[Depends(require_control)])
async def api_create_placeholder(request: Request, file: UploadFile = None, name: str | None = None) -> dict:
    data = await file.read() if file is not None else b""
    fname = file.filename if file is not None else "placeholder"
    mime = file.content_type if file is not None else ""
    sm = _sm(request)
    with sm() as s:
        try:
            info = ct.add_placeholder_image(s, name or fname, mime, data)
            # Assign uploads to the currently selected playlist, not globally.
            svc = getattr(request.app.state, "service", None)
            state = svc.get_state() if svc is not None else None
            event_id = state.event_id if state is not None else None
            if event_id is not None:
                ct.set_list_placeholder(s, event_id, info["id"])
            else:
                ct.set_global_default_placeholder(s, info["id"])
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        # Emit full snapshot so /display pages pick up the change via WebSocket.
        hub = getattr(request.app.state, "hub", None)
        svc = getattr(request.app.state, "service", None)
        if hub is not None and svc is not None:
            hub.emit("state_changed", svc.render_payload(mode="control"))
        return info


@router.put("/placeholders/default", dependencies=[Depends(require_control)])
def api_set_default_placeholder(body: SetPlaceholderDefault, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            info = ct.set_global_default_placeholder(s, body.image_id)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        # Emit full snapshot so /display pages pick up the change via WebSocket.
        hub = getattr(request.app.state, "hub", None)
        svc = getattr(request.app.state, "service", None)
        if hub is not None and svc is not None:
            hub.emit("state_changed", svc.render_payload(mode="control"))
        return info


@router.delete("/placeholders/{image_id}")
def api_delete_placeholder(image_id: int, request: Request, _: None = Depends(require_control)) -> dict:
    sm = _sm(request)
    with sm() as s:
        try:
            info = {"ok": True, "deleted": ct.delete_placeholder_image(s, image_id)}
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        if not info["deleted"]:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "placeholder not found")
        # Emit full snapshot so /display pages pick up the change via WebSocket.
        hub = getattr(request.app.state, "hub", None)
        svc = getattr(request.app.state, "service", None)
        if hub is not None and svc is not None:
            hub.emit("state_changed", svc.render_payload(mode="control"))
        return info


@router.post("/placeholders/stub-color", dependencies=[Depends(require_control)])
def api_set_stub_color(body: StubColorIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        color = ct.set_stub_color(s, body.color)
        return {"ok": True, "color": color}


@router.put("/placeholders/background", dependencies=[Depends(require_control)])
def api_set_background_image(body: SetPlaceholderDefault, request: Request) -> dict:
    """Point the global background image at an image id (or None to clear).

    The background image is displayed *under* the text on the projector when
    `background_enabled` is true.  Separate from the global default (cover).
    """
    sm = _sm(request)
    with sm() as s:
        try:
            info = ct.set_background_image(s, body.image_id)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        # Emit full snapshot so /display pages pick up the change via WebSocket.
        hub = getattr(request.app.state, "hub", None)
        svc = getattr(request.app.state, "service", None)
        if hub is not None and svc is not None:
            hub.emit("state_changed", svc.render_payload(mode="control"))
        return info


# --- EVENT PRINT LIST (public read) ---------------------------------------
# DoD #16: generate a paper-oriented print list for an event.  Like the other
# GET endpoints this is a public read (mutating endpoints stay gated).


# G5.2 (V2): `?format=html` returns a print-ready HTML document (open in the
# browser for window.print() / copy / export); default `text` keeps DoD #16.
@router.get("/events/{event_id}/print", response_class=Response)
def api_print_event(event_id: int, request: Request, format: str = "text", song_id: int | None = None) -> Response:
    sm = _sm(request)
    fmt = (format or "text").lower()
    with sm() as s:
        try:
            if fmt == "html":
                html_doc = pr.event_print_html(s, event_id, song_id=song_id)
                return Response(content=html_doc, media_type="text/html; charset=utf-8")
            return Response(
                content=pr.event_print_text(s, event_id, song_id=song_id), media_type="text/plain; charset=utf-8"
            )
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found") from None


# --- DISPLAY PROFILES CRUD (gated) ----------------------------------------


@router.post("/profiles", dependencies=[Depends(require_control)])
def api_create_profile(body: ProfileIn, request: Request) -> dict:
    sm = _sm(request)
    with sm() as s:
        row = ct.create_profile(s, **body.model_dump())
        return {"id": row.id, "name": row.name}
