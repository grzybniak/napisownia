from __future__ import annotations

import threading
from dataclasses import replace

# QR helpers imported lazily inside render_payload(mode="qr") to avoid a
# circular import: presentation → api/__init__ → control → presentation.
from ..core.db import PresentationStateTable, SongTable
from ..domain import PresentationState, Slide, SlideType, Song


def song_to_domain(row):
    return Song(
        id=row.id,
        title=row.title,
        author=row.author or "",
        tags=[t.strip() for t in (row.tags or "").split(",") if t.strip()],
        slides=[Slide(text=s.text, type=SlideType.coerce(s.type), order=s.order) for s in row.slides],
        created_at=row.created_at,
        modified_at=row.modified_at or row.created_at,
    )


class PresentationService:
    """Single shared source of truth for the active presentation.

    Owns one in-memory PresentationState plus a SQLite mirror.  Every control
    change goes through ``apply`` which emits a realtime diff via a caller-
    supplied ``emit`` callable, then persists.  Thread-safe via an RLock so the
    synchronous REST handlers and the async WebSocket consumers share cleanly.
    """

    def __init__(self, sessionmaker, emit=None, config=None):
        self.sessionmaker = sessionmaker
        self._state = PresentationState()
        self._emit = emit
        self._lock = threading.RLock()
        self._config = config
        self._load_from_db()

    # --- persistence --------------------------------------------------------
    def _load_from_db(self):
        with self.sessionmaker() as s:
            row = s.get(PresentationStateTable, 1)
            if row is not None:
                self._state = PresentationState(
                    event_id=row.event_id,
                    song_id=row.song_id,
                    slide_index=row.slide_index or 0,
                    cover_enabled=bool(row.cover_enabled),
                    qr_enabled=bool(getattr(row, "qr_enabled", False)),
                    background_enabled=bool(getattr(row, "background_enabled", False)),
                    active_profile_id=row.active_profile_id,
                    pending_song_id=getattr(row, "pending_song_id", None),
                    pending_event_id=getattr(row, "pending_event_id", None),
                    custom_text=getattr(row, "custom_text", "") or "",
                    custom_text_on=bool(getattr(row, "custom_text_on", False)),
                )

    def _persist(self):
        with self.sessionmaker() as s:
            st = self._state
            row = s.get(PresentationStateTable, 1)
            if row is None:
                row = PresentationStateTable(id=1)
                s.add(row)
            row.event_id = st.event_id
            row.song_id = st.song_id
            row.slide_index = st.slide_index
            row.cover_enabled = 1 if st.cover_enabled else 0
            row.qr_enabled = 1 if st.qr_enabled else 0
            row.background_enabled = 1 if st.background_enabled else 0
            row.active_profile_id = st.active_profile_id
            row.pending_song_id = st.pending_song_id
            row.pending_event_id = st.pending_event_id
            if hasattr(row, "custom_text"):
                row.custom_text = st.custom_text
            if hasattr(row, "custom_text_on"):
                row.custom_text_on = 1 if st.custom_text_on else 0
            s.commit()

    # --- helpers ------------------------------------------------------------
    def get_state(self) -> PresentationState:
        with self._lock:
            return self._state

    def get_song(self, song_id):
        if song_id is None:
            return None
        with self.sessionmaker() as s:
            row = s.get(SongTable, song_id)
            return song_to_domain(row) if row else None

    def get_event_id(self, event_id):
        """G6.2: does an event with this id exist? Returns the id or None."""
        if event_id is None:
            return None
        from ..core.db import EventTable

        with self.sessionmaker() as s:
            row = s.get(EventTable, event_id)
            return row.id if row else None

    def apply(self, new_state):
        with self._lock:
            old = self._state
            self._state = new_state
            self._persist()
            if self._emit is not None:
                try:
                    self._emit(old, new_state)
                except Exception:
                    pass
            return new_state

    # --- high level actions -------------------------------------------------
    def next(self):
        st = self.get_state()
        song = self.get_song(st.song_id)
        return self.apply(st.next_slide(song))

    def prev(self):
        st = self.get_state()
        song = self.get_song(st.song_id)
        return self.apply(st.prev_slide(song))

    def first(self):
        st = self.get_state()
        return self.apply(st.first_slide())

    def last(self):
        st = self.get_state()
        song = self.get_song(st.song_id)
        return self.apply(st.last_slide(song))

    def to_index(self, index):
        st = self.get_state()
        return self.apply(replace(st, slide_index=index))

    def select_song(self, song_id, event_id=None):
        song = self.get_song(song_id)
        if song is None:
            raise KeyError("song not found: %s" % song_id)
        st = self.get_state()
        new = st.select_song(song)
        if event_id is not None:
            new = replace(new, event_id=event_id, slide_index=0)
        return self.apply(new)

    def cover_on(self):
        return self.apply(self.get_state().set_cover(True))

    def cover_off(self):
        return self.apply(self.get_state().set_cover(False))

    def set_cover(self, enabled: bool):
        return self.apply(self.get_state().set_cover(enabled))

    def toggle_cover(self):
        return self.apply(self.get_state().toggle_cover())

    def qr_on(self):
        return self.apply(self.get_state().set_qr(True))

    def qr_off(self):
        return self.apply(self.get_state().set_qr(False))

    def toggle_qr(self):
        return self.apply(self.get_state().toggle_qr())

    def background_on(self):
        return self.apply(self.get_state().set_background(True))

    def background_off(self):
        return self.apply(self.get_state().set_background(False))

    def toggle_background(self):
        return self.apply(self.get_state().toggle_background())

    # --- V4 ad-hoc (swój tekst) ---------------------------------------------
    def set_custom_text(self, text: str):
        return self.apply(self.get_state().set_custom_text(text))

    def set_custom_text_on(self, enabled: bool):
        return self.apply(self.get_state().set_custom_text_on(bool(enabled)))

    def toggle_custom_text(self):
        return self.apply(self.get_state().toggle_custom_text())

    def _should_cover(self) -> bool:
        """A cover that also has the QR active does NOT hide text — the QR
        (highest priority) must stay visible; the cover only suppresses text
        when the QR is off. Feeds render_payload's `cover_enabled` so the
        /display screen shows the QR, not the cover."""
        st = self._state
        return bool(st.cover_enabled and not st.qr_enabled)

    def set_event(self, event_id):
        """G6.2: make `event_id` the active event.  Validates it exists so the
        HTTP layer maps a bad id to 404, like select_song does for songs."""
        if self.get_event_id(event_id) is None:
            raise KeyError("event not found: %s" % event_id)
        st = self.get_state()
        st.event_id = event_id
        return self.apply(st)

    def set_profile(self, profile_id):
        st = self.get_state()
        st.active_profile_id = profile_id
        return self.apply(st)

    def cancel_selection(self):
        st = self.get_state()
        if st.pending_song_id is None and st.pending_event_id is None:
            return st  # nothing pending — no change, no emit
        return self.apply(st.clear_pending())

    def confirm_selection(self):
        st = self.get_state()
        if st.pending_song_id is None:
            return st  # nothing pending — idempotent no-op
        return self.apply(st.confirm_pending())

    def propose_song(self, song_id, event_id=None):
        "G3: choose a song WITHOUT starting it — stash as pending."
        song = self.get_song(song_id)
        if song is None:
            raise KeyError("song not found: %s" % song_id)
        st = self.get_state()
        new = st.set_pending(song_id, event_id)
        # Avoid an emit when the pending selection didn't actually change.
        if new.pending_song_id == st.pending_song_id and new.pending_event_id == st.pending_event_id:
            return st
        return self.apply(new)

    # --- U11: browse songs within the ACTIVE list via left/right + confirm --
    # Small screens leave no room to list every song, so the chooser scrolls:
    # step_event_song moves the pending pick to the next/prev song *in the
    # currently active event's order* (a browse), and confirm_selection pushes
    # that same pending pick to the live display (the ✓ icon).  The pending
    # field already carries the "chosen but not yet shown" selection, so no new
    # persisted column is needed.  Returns the pending song_id now shown, or
    # None when the active list has no songs.

    def _event_song_ids(self, event_id):
        if event_id is None:
            return []
        from ..services import catalog as ct

        with self.sessionmaker() as s:
            try:
                return [x["song_id"] for x in ct.list_event_songs(s, event_id)]
            except KeyError:
                return []

    def step_event_song(self, direction):
        """Advance (direction>0) or fall back (<0) the pending pick through the
        active event's songs; wrapping within the list.  When no song is pending
        yet, start at the first/last song so ◀/▶ work from a cold state.  No-op
        (returns current pending id, no emit) when the active list is empty."""
        st = self.get_state()
        ids = self._event_song_ids(st.event_id)
        if not ids:
            return st.pending_song_id, st
        n = len(ids)
        # Anchor the cursor on the pending pick if there is one; otherwise fall
        # back to the *currently active* song so that after a /state/confirm
        # (which clears pending but leaves a song active) the next ◀/▶ continues
        # from that position instead of cold-starting back at song #0.  A truly
        # empty session (no pending, no active) still cold-starts at index 0.
        base_id = st.pending_song_id if st.pending_song_id is not None else st.song_id
        try:
            i = ids.index(base_id) if base_id in ids else -1
        except ValueError:
            i = -1
        # Cold start: begin at the first song when there is no anchor, then the
        # buttons scroll through the list wrapping at the ends.
        ni = 0 if i < 0 else (i + direction) % n
        sid = ids[ni]
        new = st.set_pending(sid, st.event_id)
        if new.pending_song_id == st.pending_song_id:
            return st.pending_song_id, st
        return sid, self.apply(new)

    def get_pending_browse(self):
        """U11 chooser snapshot of the ACTIVE list.

        Always returns a dict when an event is active -- even before any pick --
        so the live /control screen can show "list . N songs . pick with
        arrows" and scroll from a cold state.  Fields: event_name, count,
        event_id, song_id (pending pick id or None), index (pos or -1),
        prev_song / next_song (catalog rows or None), current_song (row or None).
        """
        st = self.get_state()
        ev_id = st.event_id
        if ev_id is None:
            return {
                "event_name": None,
                "event_id": None,
                "count": 0,
                "song_id": None,
                "index": -1,
                "prev_song": None,
                "next_song": None,
                "current_song": None,
            }
        from ..services import catalog as ct

        with self.sessionmaker() as s:
            try:
                ev = ct.get_event(s, ev_id)
                ev_name = ev.name if ev is not None else None
            except KeyError:
                ev_name = None
            try:
                rows = ct.list_event_songs(s, ev_id)
            except KeyError:
                rows = []
        by_id = {r["song_id"]: r for r in rows}
        ids = [r["song_id"] for r in rows]
        n = len(ids)
        # The cursor anchors on the pending pick; when nothing is pending yet it
        # falls back to the *currently active* song, so after a /state/confirm
        # (which clears pending but leaves a song active) the chooser shows the
        # live song at its position instead of jumping back to -1 / "pick with
        # arrows".  A genuinely empty session (no pending, no active) stays at
        # -1, the cold-start prompt.
        anchor = st.pending_song_id if st.pending_song_id is not None else st.song_id
        if anchor is not None and anchor in ids:
            cur = ids.index(anchor)
        else:
            cur = -1
        if cur < 0:
            prev = nxt = None
        else:
            prev = ids[(cur - 1) % n] if n else None
            nxt = ids[(cur + 1) % n] if n else None
        return {
            "event_name": ev_name,
            "event_id": ev_id,
            "count": n,
            "song_id": st.pending_song_id,
            "index": cur,
            "prev_song": by_id.get(prev) if prev is not None else None,
            "next_song": by_id.get(nxt) if nxt is not None else None,
            "current_song": by_id.get(anchor) if anchor is not None else None,
        }

    # --- rendering snapshot for a client ------------------------------------
    def _pending_payload(self, st, pending_song):
        "G3: describe the pending (confirmed-later) selection, or None."
        if st.pending_song_id is None and st.pending_event_id is None:
            return None
        return {
            "song_id": st.pending_song_id,
            "event_id": st.pending_event_id,
            "song_title": pending_song.title if pending_song else None,
            "song_author": pending_song.author if pending_song else None,
            "slide_count": pending_song.slide_count if pending_song else 0,
        }

    def render_payload(self, mode: str = "display") -> dict:
        """Build the payload a DISPLAY / READER client needs to paint a frame.

        mode="display" (default): includes data_uri (full-res base64) for the
        projector; thumb_url is None.
        mode="control": includes thumb_url (small JPEG URL) for the operator
        panel; data_uri is None (avoids ~3 MB in /state responses).
        """
        st = self.get_state()
        song = self.get_song(st.song_id)
        profile = None
        if st.active_profile_id is not None:
            with self.sessionmaker() as s:
                from ..core.db import DisplayProfileTable

                prow = s.get(DisplayProfileTable, st.active_profile_id)
                if prow is not None:
                    profile = {
                        "id": prow.id,
                        "name": prow.name,
                        "aspect": prow.aspect,
                        "font": prow.font,
                        "font_size": prow.font_size,
                        "margin": prow.margin,
                        "line_height": prow.line_height,
                        "alignment": prow.alignment,
                        "width": prow.width,
                        # U12: per-element spacing (mirror the baked-in CSS).
                        "body_margin": getattr(prow, "body_margin", "0"),
                        "body_padding": getattr(prow, "body_padding", "0"),
                        "stage_margin": getattr(prow, "stage_margin", "0"),
                        "stage_padding": getattr(prow, "stage_padding", "5vh 6vw"),
                        "slide_margin": getattr(prow, "slide_margin", "0"),
                        "slide_padding": getattr(prow, "slide_padding", "0"),
                        # U12c: colors + whitespace (mirror baked-in CSS).
                        "font_color": getattr(prow, "font_color", "#fff"),
                        "bg_color": getattr(prow, "bg_color", "#000"),
                        "whitespace": bool(getattr(prow, "whitespace", 1)),
                        # U17: auto-shrink (fit-to-viewport). Default False.
                        "autoshrink": bool(getattr(prow, "autoshrink", 0)),
                        # U17b: shrink threshold (visual lines). 0 = no threshold (always shrink).
                        "shrink_threshold": (lambda v: v if v is not None else 5)(
                            getattr(prow, "shrink_threshold", None)
                        ),
                        # Pad X/Y (px) — sliders (lewo/prawo, góra/dół #slide).
                        "slide_padding_x": int(getattr(prow, "slide_padding_x", 0) or 0),
                        "slide_padding_y": int(getattr(prow, "slide_padding_y", 0) or 0),
                    }
        current = prev_slide = next_slide = None
        if song and song.slides:

            def _slide_at(i):
                if 0 <= i < len(song.slides):
                    sl = song.slides[i]
                    return {"text": sl.text, "type": sl.type.value if isinstance(sl.type, SlideType) else str(sl.type)}
                return None

            current = _slide_at(st.slide_index)
            # G6.1: operator panel previews prev / current / next of the active
            # song.  prev/next are None at the ends (no phantom slide).
            prev_slide = _slide_at(st.slide_index - 1)
            next_slide = _slide_at(st.slide_index + 1)
        # V4 ad-hoc (swój tekst): when the toggle is ON the operator's typed
        # text REPLACES the active slide on the projector — one "slide", the
        # song navigation stays put behind it (frozen index/count: the
        # prev/next neighbours are not recomputed for the custom text).
        # Cover and the QR keep their priority and are drawn on top of it.
        # A blank (whitespace-only) ad-hoc text can never become the active
        # frame — the flag alone must not project an empty slide.
        if st.custom_text_on and st.custom_text.strip():
            current = {"text": st.custom_text, "type": "custom"}
            prev_slide = next_slide = None
        pending_song = self.get_song(st.pending_song_id) if st.pending_song_id is not None else None
        # Lazy imports break the presentation → api/__init__ → control cycle.
        from ..api.qrcode import make_qr_data_uri, make_wifi_qr_data_uri
        from ..core.config import get_settings

        cfg = get_settings()
        qr_payload = cfg.qrcode_url
        s_qr = cfg.reader_url or qr_payload
        wifi_ssid = cfg.wifi_ssid
        wifi_pw = cfg.wifi_password
        return {
            "event_id": st.event_id,
            "song_id": st.song_id,
            "slide_index": st.slide_index,
            "cover_enabled": self._should_cover(),
            "qr_enabled": st.qr_enabled,
            # Tło (background): paint the placeholder image BEHIND the slide
            # text.  Independent of cover_enabled (which paints it OVER).
            "background_enabled": st.background_enabled,
            "active_profile_id": st.active_profile_id,
            "song_title": song.title if song else None,
            "song_author": song.author if song else None,
            "slide_count": song.slide_count if song else 0,
            "current_slide": current,
            # V4 ad-hoc (swój tekst): the operator's typed text + its on/off
            # flag.  Clients paint the custom text instead of the slide while
            # the flag is set (cover/QR stay on top of it).
            "custom_text": st.custom_text,
            "custom_text_on": st.custom_text_on,
            # G6.1: prev/next neighbours for the operator's 3-panel preview.
            "prev_slide": prev_slide,
            "next_slide": next_slide,
            # G3: the "wybrano, czeka na potwierdzenie" selection (null when none).
            "pending": self._pending_payload(st, pending_song),
            "profile": profile,
            # V3 U7+U8: the placeholder for the active event (list override
            # ?: global default; None when neither is set).
            # Per-list overrides fall back to the global default.
            "placeholder": self._event_placeholder(st.event_id, mode),
            # Tło: background image rendered *under* the placeholder (when background_enabled).
            "background_image": self._background_image(st.event_id, mode),
            "event_title": self._config.title if self._config else None,
            # QR mode: the /display client paints the QR image when qr_enabled
            # (priority over cover). qr_data_uri is None when no QR payload is
            # configured (NAPISOWNIA_QRCODE_URL / NAPISOWNIA_QR_DATA).
            "qr_data_uri": make_qr_data_uri(qr_payload) if qr_payload else None,
            "qr_text": qr_payload or None,
            "reader_qr": make_qr_data_uri(s_qr) if s_qr else None,
            "reader_text": s_qr or None,
            "wifi_qr": make_wifi_qr_data_uri(wifi_ssid, wifi_pw),
            "wifi_text": wifi_ssid,
            "wifi_password": wifi_pw,
        }

    def _event_placeholder(self, event_id, mode: str = "display"):
        # V3 U7+U8: per-list override, else the global default (custom ?: global).
        try:
            from ..services import catalog as ct

            with self.sessionmaker() as s:
                info = ct.resolve_event_placeholder(s, event_id or 0)
            if info is None:
                return None
            # If this is a color stub (not an image), return it directly
            if info.get("is_stub_color"):
                return info
            # mode="display": /display (projektor) needs data_uri (full-res).
            # mode="control": /control (operator panel) uses thumb_url (small JPEG).
            thumb = None
            if mode != "control":
                import base64

                data = base64.b64encode(info["data"] or b"").decode("ascii")
                return {
                    "id": info["id"],
                    "name": info["name"],
                    "mime": info["mime"],
                    "size": info["size"],
                    "updated_at": info.get("updated_at"),
                    "data_uri": "data:%s;base64,%s" % (info["mime"], data),
                    "thumb_url": None,
                }
            # mode="control": try cached JPEG; fall back to data_uri when
            # thumbnail is unavailable (stub color, no Pillow).
            try:
                from .thumbnails import ensure

                hit = ensure(info["id"], info["data"], info["mime"], info.get("updated_at"))
                if hit is not None:
                    thumb = "/api/placeholders/thumb/%d" % info["id"]
            except Exception:
                pass
            import base64

            data = base64.b64encode(info["data"] or b"").decode("ascii")
            return {
                "id": info["id"],
                "name": info["name"],
                "mime": info["mime"],
                "size": info["size"],
                "updated_at": info.get("updated_at"),
                "data_uri": "data:%s;base64,%s" % (info["mime"], data) if thumb is None else None,
                "thumb_url": thumb,
            }
        except Exception:
            # a missing placeholder must never break slide rendering
            return None

    def _background_image(self, event_id, mode: str = "display"):
        """Return the background image (global setting, not per-list).

        mode="display" (default): data_uri (full-res base64) for the projector.
        mode="control": thumb_url (small JPEG) for the operator panel.
        """
        try:
            from ..services import catalog as ct

            with self.sessionmaker() as s:
                info = ct.resolve_background_image(s)
            if info is None:
                return None
            if mode != "control":
                import base64

                data = base64.b64encode(info["data"] or b"").decode("ascii")
                return {
                    "id": info["id"],
                    "name": info["name"],
                    "mime": info["mime"],
                    "size": info["size"],
                    "updated_at": info.get("updated_at"),
                    "data_uri": "data:%s;base64,%s" % (info["mime"], data),
                    "thumb_url": None,
                }
            thumb = None
            try:
                from .thumbnails import ensure

                hit = ensure(info["id"], info["data"], info["mime"], info.get("updated_at"))
                if hit is not None:
                    thumb = "/api/placeholders/thumb/%d" % info["id"]
            except Exception:
                pass
            import base64

            data = base64.b64encode(info["data"] or b"").decode("ascii")
            return {
                "id": info["id"],
                "name": info["name"],
                "mime": info["mime"],
                "size": info["size"],
                "updated_at": info.get("updated_at"),
                "data_uri": "data:%s;base64,%s" % (info["mime"], data) if thumb is None else None,
                "thumb_url": thumb,
            }
        except Exception:
            # a missing background must never break slide rendering
            return None
