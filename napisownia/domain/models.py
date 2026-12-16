"""Domain layer for Napisownia.

Pure Python dataclasses + business rules. No I/O, no ORM, no FastAPI.
This layer is the single source of truth for *what* the system means and the
rules that govern it (e.g. selecting a song resets the slide index to 0).
Persistence (SQLite/SQLAlchemy) lives in `napisownia.core` and adapts to these
types, so the domain can be tested and reused by future clients
(Garmin/Bluetooth) without any coupling.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Optional


class SlideType(str, enum.Enum):
    """Type of a block / slide. Values mirror the Polish UI labels."""

    VERSE = "verse"  # ZWROTKA
    CHORUS = "chorus"  # REFREN
    BRIDGE = "bridge"  # BRIDGE
    OTHER = "other"  # inna / nagłówek
    QRCODE = "qrcode"  # prezentacja QR na /display

    @classmethod
    def coerce(cls, value):
        """Accepts the enum, its value, or a Polish label; defaults to OTHER."""
        if isinstance(value, cls):
            return value
        text = str(value).strip().lower()
        aliases = {
            "verse": cls.VERSE,
            "zwrotka": cls.VERSE,
            "chorus": cls.CHORUS,
            "refren": cls.CHORUS,
            "bridge": cls.BRIDGE,
            "most": cls.BRIDGE,
            "other": cls.OTHER,
            "inna": cls.OTHER,
            "tytul": cls.OTHER,
            "qrcode": cls.QRCODE,
            "qr": cls.QRCODE,
        }
        return aliases.get(text, cls.OTHER)


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Slide:
    """One block of a song == one projected slide."""

    text: str = ""
    type: SlideType = SlideType.OTHER
    order: int = 0
    id: Optional[int] = None

    def __post_init__(self):
        self.type = SlideType.coerce(self.type)


@dataclass
class Song:
    """A song is an ordered list of slides."""

    title: str = ""
    author: str = ""
    tags: list = field(default_factory=list)
    slides: list = field(default_factory=list)  # list[Slide], ordered
    id: Optional[int] = None
    created_at: datetime = field(default_factory=_now)
    modified_at: datetime = field(default_factory=_now)

    def __post_init__(self):
        self.slides.sort(key=lambda s: s.order)
        # keep 0-based order consistent after load
        for i, s in enumerate(self.slides):
            s.order = i

    # --- business behaviour -------------------------------------------------
    def add_slide(self, text: str = "", slide_type=SlideType.OTHER) -> Slide:
        s = Slide(text=text, type=slide_type, order=len(self.slides))
        self.slides.append(s)
        self.slides.sort(key=lambda s: s.order)
        self.modified_at = _now()
        return s

    def slide_at(self, index: int) -> "Optional[Slide]":
        if 0 <= index < len(self.slides):
            return self.slides[index]
        return None

    @property
    def slide_count(self) -> int:
        return len(self.slides)

    def next_index(self, current: int) -> int:
        """Clamp to last slide (does not auto-advance to the next song)."""
        return min(current + 1, len(self.slides) - 1) if self.slides else 0

    def prev_index(self, current: int) -> int:
        return max(current - 1, 0) if self.slides else 0


@dataclass
class EventSong:
    """A reference from an Event to a Song with its own ordering."""

    song_id: int
    order: int
    id: Optional[int] = None
    title_override: str = ""  # optional per-event title, empty => use song's


@dataclass
class AppEvent:
    """A scheduled event / list with its own ordering, independent of the lib."""

    name: str = ""
    date: str = ""  # free text, e.g. "Niedziela 16.09"
    description: str = ""
    songs: list = field(default_factory=list)  # list[EventSong], ordered
    id: Optional[int] = None
    created_at: datetime = field(default_factory=_now)
    modified_at: datetime = field(default_factory=_now)

    def __post_init__(self):
        self.songs.sort(key=lambda e: e.order)
        for i, e in enumerate(self.songs):
            e.order = i

    @property
    def numbered_list(self):
        """(1-based number, title) pairs, for printing. Number is event position."""
        out = []
        for e in self.songs:
            out.append((e.order + 1, e.title_override or None))
        return out

    def add_song(self, song_id: int, title_override: str = "") -> EventSong:
        es = EventSong(song_id=song_id, order=len(self.songs), title_override=title_override)
        self.songs.append(es)
        self.songs.sort(key=lambda e: e.order)
        for i, e in enumerate(self.songs):
            e.order = i
        self.modified_at = _now()
        return es

    def remove_song(self, song_id: int) -> bool:
        before = len(self.songs)
        self.songs = [e for e in self.songs if e.song_id != song_id]
        for i, e in enumerate(self.songs):
            e.order = i
        self.modified_at = _now()
        return len(self.songs) < before

    def move(self, order: int, direction: int) -> int:
        """Move the song currently at `order` by +/-1. Returns new order."""
        if not self.songs or order < 0 or order >= len(self.songs):
            return order
        target = order + direction
        if target < 0 or target >= len(self.songs):
            return order
        items = self.songs
        items[order], items[target] = items[target], items[order]
        for i, e in enumerate(items):
            e.order = i
        self.modified_at = _now()
        return target


@dataclass
class DisplayProfile:
    """Rendering settings for the main (HDMI) screen. Switchable per monitor."""

    name: str = ""
    aspect: str = "16:9"
    resolution: str = "1920x1080"
    font: str = "Georgia, 'Times New Roman', serif"
    font_size: int = 90
    margin: int = 40
    line_height: float = 1.1
    alignment: str = "center"  # left / center / right / justify
    width: str = "100%"
    # U12: per-element spacing (free CSS values); defaults mirror the
    # baked-in /display CSS so a "Domyślny" profile looks unchanged.
    body_margin: str = "0"
    body_padding: str = "0"
    stage_margin: str = "0"
    stage_padding: str = "5vh 6vw"
    slide_margin: str = "0"
    slide_padding: str = "0"
    # Pad X/Y (px) — sliders for the slide's left/right and top/bottom
    # padding, rendered as `padding: {Y}px {X}px` on #slide.
    slide_padding_x: int = 0
    slide_padding_y: int = 0
    # U12c: colors + whitespace (mirror the baked-in /display CSS defaults).
    font_color: str = "#fff"
    bg_color: str = "#000"
    whitespace: bool = True
    # U17: auto-shrink (fit-to-viewport). Default False = fixed profile size.
    autoshrink: bool = False
    # U17b: shrink threshold (visual lines). Default 5.
    shrink_threshold: int = 5
    id: Optional[int] = None

    def as_css(self) -> dict:
        return {
            "font-family": self.font,
            "font-size": f"{self.font_size}px",
            "margin": f"{self.margin}px",
            "line-height": str(self.line_height),
            "text-align": self.alignment,
            "max-width": self.width,
            "color": self.font_color,
            "background": self.bg_color,
            "white-space": "pre-wrap" if self.whitespace else "normal",
        }


@dataclass
class PresentationState:
    """The single shared source of truth for all clients."""

    event_id: Optional[int] = None
    song_id: Optional[int] = None
    slide_index: int = 0
    cover_enabled: bool = False
    qr_enabled: bool = False
    # Tło (background): paints the placeholder image BEHIND the slide text.
    # Independent of cover_enabled (which paints the image OVER the text).
    background_enabled: bool = False
    active_profile_id: Optional[int] = None
    # G3: the "wybrano piosenkę — wymaga potwierdzenia" state. A pending song
    # is chosen but NOT started: every client sees it, nobody's frame changes
    # until confirm_pending(). See spec §6 / DoD #7.
    pending_song_id: Optional[int] = None
    pending_event_id: Optional[int] = None
    # V4 ad-hoc (swój tekst): free-form text the operator types (textarea in
    # the operator panel) and can toggle ON to paint it VERBATIM on /display
    # instead of the active slide's text.  OFF = the song slide returns.
    # Empty text + ON = a blank (no text) screen — no fallback to the song.
    # Layer priority unchanged: cover (zaślepka) and the QR win over it.
    custom_text: str = ""
    custom_text_on: bool = False

    # --- transitions (the spec's "last command wins") ----------------------
    def next_slide(self, song: "Optional[Song]") -> "PresentationState":

        idx = song.next_index(self.slide_index) if song else self.slide_index
        return replace(self, slide_index=idx)

    def prev_slide(self, song: "Optional[Song]") -> "PresentationState":

        idx = song.prev_index(self.slide_index) if song else self.slide_index
        return replace(self, slide_index=idx)

    def first_slide(self) -> "PresentationState":
        return replace(self, slide_index=0)

    def last_slide(self, song: "Optional[Song]") -> "PresentationState":
        idx = (song.slide_count - 1) if song and song.slides else 0
        return replace(self, slide_index=max(idx, 0))

    def select_song(self, song: "Song") -> "PresentationState":
        "Selecting a new song ALWAYS resets the slide index to 0."
        return replace(self, song_id=song.id, slide_index=0)

    # --- G3: confirmation workflow (wybierz → potwierdź) ------------------
    def set_pending(self, song_id, event_id: "Optional[int]" = None):
        "Choose a song WITHOUT starting it: stash it as pending."
        ev = event_id if event_id is not None else self.event_id
        return replace(self, pending_song_id=song_id, pending_event_id=ev)

    def clear_pending(self):
        "Discard the pending selection (Esc / cancel). No frame changes."
        return replace(self, pending_song_id=None, pending_event_id=None)

    def confirm_pending(self) -> "PresentationState":
        "The pending song becomes the active one, starting at slide 0."
        ev = self.pending_event_id or self.event_id
        return replace(
            self,
            song_id=self.pending_song_id,
            event_id=ev,
            slide_index=0,
            pending_song_id=None,
            pending_event_id=None,
        )

    def set_cover(self, enabled: bool) -> "PresentationState":
        """Cover hides text but does NOT change song/slide."""
        return replace(self, cover_enabled=enabled, qr_enabled=False)

    def toggle_cover(self) -> "PresentationState":
        """Toggling the cover also clears the QR (last action wins)."""
        return replace(self, cover_enabled=not self.cover_enabled, qr_enabled=False)

    def set_qr(self, enabled: bool) -> "PresentationState":
        """QR has the highest priority on /display; turning it on clears the cover."""
        return replace(self, qr_enabled=enabled, cover_enabled=False if enabled else self.cover_enabled)

    def toggle_qr(self) -> "PresentationState":
        return self.set_qr(not self.qr_enabled)

    def set_background(self, enabled: bool) -> "PresentationState":
        """Background paints the placeholder image BEHIND the slide text.
        It does NOT change the cover, the QR, the song, or the slide."""
        return replace(self, background_enabled=enabled)

    def toggle_background(self) -> "PresentationState":
        return self.set_background(not self.background_enabled)

    # --- V4 ad-hoc (swój tekst) ---------------------------------------------
    def set_custom_text(self, text: str) -> "PresentationState":
        """Store the operator's ad-hoc text.  Does NOT change the on/off flag.

        The flag stays as-is (last command wins for the *toggle*, but typing a
        new text is a separate edit action, not a layer toggle)."""
        return replace(self, custom_text=text)

    def set_custom_text_on(self, enabled: bool) -> "PresentationState":
        """Toggle the ad-hoc text layer ON/OFF without touching the stored text.

        Independent of cover/QR (they keep their own priority) and of the
        song/slide (which stay put behind the ad-hoc text)."""
        return replace(self, custom_text_on=enabled)

    def toggle_custom_text(self) -> "PresentationState":
        """Flip the ad-hoc text layer.  Turning it ON requires a non-blank
        text — an empty/whitespace-only text can never become active (a blank
        slide must never hit the projector).  Turning it OFF is always allowed.
        Real text (including spaces/newlines) is preserved verbatim, never trimmed."""
        if not self.custom_text_on:
            if not self.custom_text.strip():
                return self  # no text to show → stay OFF
            return self.set_custom_text_on(True)
        return self.set_custom_text_on(False)
