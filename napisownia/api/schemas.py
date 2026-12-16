"""Pydantic request/response schemas."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


# Songs
class SongIn(BaseModel):
    title: str = ""
    author: str = ""
    tags: list[str] = Field(default_factory=list)
    # V3 extended song-metadata fields (all optional, default empty).
    lyricist: str = ""  # Autor tekstu
    performer: str = ""  # Wykonawca
    key: str = ""  # Tonacja
    tempo: str = ""  # Tempo
    notes: str = ""  # Uwagi (free-text)
    link: str = ""  # Link (URL / YouTube / Spotify / własna strona) — najważniejsze


class SlideIn(BaseModel):
    text: str = ""
    type: str = "other"
    order: Optional[int] = None


class SlideUpdate(BaseModel):
    text: Optional[str] = None
    type: Optional[str] = None


class SlideReorderIn(BaseModel):
    orders: list[int]  # new sequence of slide ids


class ReorderIn(BaseModel):
    order: list[int]  # list of song...[truncated]


# Events
class EventIn(BaseModel):
    name: str = ""
    date: str = ""
    description: str = ""


class EventUpdate(BaseModel):
    name: Optional[str] = None
    date: Optional[str] = None
    description: Optional[str] = None


class EventSongIn(BaseModel):
    song_id: int
    title_override: str = ""


class EventSongReorderIn(BaseModel):
    orders: list[dict]  # [{song_id, order, title_override?}]


# Control
class SelectIn(BaseModel):
    song_id: int
    event_id: Optional[int] = None


class StepEventSongIn(BaseModel):
    """U11: scroll the pending pick within the active event list.
    direction=+1 steps to the next song, -1 to the previous (wraps)."""

    direction: int = 1


class EventIdIn(BaseModel):
    """G6.2: choose which event is currently active (operator-side)."""

    event_id: int


class CustomTextIn(BaseModel):
    """V4 ad-hoc (swój tekst): set the operator's free-form text and/or its
    on/off toggle.  Both fields optional — omit a field to leave it as-is.
    text  = the ad-hoc text (multi-line, spaces preserved)
    on    = whether the ad-hoc text is currently painted on /display"""

    text: Optional[str] = None
    on: Optional[bool] = None


class ProfileIn(BaseModel):
    name: str
    aspect: str = "16:9"
    resolution: str = "1920x1080"
    font: str = "Georgia, serif"
    font_size: int = 64
    margin: int = 40
    line_height: float = 1.35
    alignment: str = "center"
    width: str = "100%"


class ProfileFieldsIn(BaseModel):
    """Editable text/typography fields of the ACTIVE profile.

    No ``name``/``default``: /control IS the default profile — it edits the
    typography in place (font, size, line-height, width, alignment) and
    broadcasts to /display, which re-renders from the same active profile.
    All fields optional: only the ones sent get applied."""

    font: Optional[str] = None
    font_size: Optional[int] = Field(default=None, ge=40, le=200)
    line_height: Optional[float] = Field(default=None, ge=0.8, le=3.0)
    width: Optional[str] = None
    alignment: Optional[str] = None
    # U12: per-element margin/padding (free CSS value strings).
    body_margin: Optional[str] = None
    body_padding: Optional[str] = None
    stage_margin: Optional[str] = None
    stage_padding: Optional[str] = None
    slide_margin: Optional[str] = None
    slide_padding: Optional[str] = None
    # Pad X/Y (px) — sliders for the slide's left/right and top/bottom padding.
    slide_padding_x: Optional[int] = Field(default=None, ge=0, le=400)
    slide_padding_y: Optional[int] = Field(default=None, ge=0, le=400)
    # U12c: colors + whitespace.
    font_color: Optional[str] = None
    bg_color: Optional[str] = None
    whitespace: Optional[bool] = None
    # U17: auto-shrink (fit-to-viewport). Default None = leave unchanged.
    autoshrink: Optional[bool] = None
    # U17b: shrink threshold (visual lines). 0 = no threshold (always shrink when autoshrink on).
    shrink_threshold: Optional[int] = Field(default=None, ge=0, le=200)


class SongTextIn(BaseModel):
    title: Optional[str] = None
    author: Optional[str] = None
    link: Optional[str] = None
    key: Optional[str] = None
    tempo: Optional[str] = None
    notes: Optional[str] = None
    preserve_slide_count: bool = False
    slides: list[dict] = []
    # each slide: {text: str, type: str, order: int}


class LoginIn(BaseModel):
    password: str


# Placeholders / cover images
class PlaceholderIn(BaseModel):
    """POST /api/placeholders — upload a new placeholder image (base64 JSON)."""

    name: str = ""
    image: str  # base64-encoded raw bytes


class SetPlaceholderDefault(BaseModel):
    """PUT /api/placeholders/default — designate which existing image is the
    global default.  Pass image_id=null to clear the global default."""

    image_id: Optional[int] = None


class SetListPlaceholder(BaseModel):
    image_id: Optional[int] = None


class StubColorIn(BaseModel):
    """POST /api/placeholders/stub-color — set a solid-color stub."""

    color: str  # hex string e.g. "#1e3a5f"
