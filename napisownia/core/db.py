"""SQLite persistence via SQLAlchemy 2.0 ORM.

Adapts the pure domain dataclasses (napisownia.domain) to a SQL schema. The
domain stays free of persistence concerns so it can be reused by future clients
(Garmin/Bluetooth) without touching this module.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, relationship, sessionmaker


class Base(DeclarativeBase):
    pass


def _now():
    return datetime.now(timezone.utc)


class SongTable(Base):
    __tablename__ = "songs"
    id: Mapped[int] = Column(Integer, primary_key=True)
    title: Mapped[str] = Column(String(255), nullable=False, default="")
    author: Mapped[str] = Column(String(255), default="")
    tags: Mapped[str] = Column(Text, default="")
    # V3: extended song metadata columns requested by the user:
    #  - lyricist   (autor tekstu / tekst)
    #  - performer  (wykonawca)
    #  - key        (tonacja, e.g. "C", "Gm", "Am")
    #  - tempo      (tempo, BPM as a free text so "≈80" / "largo" also work)
    #  - notes      (uwagi — free-form text field)
    # Every column has a literal default so the additive forward-migration
    # (_migrate_missing_columns) can ALTER pre-existing SQLite files: existing
    # rows get filled with the rendered literal ('') instead of NULL.
    lyricist: Mapped[str] = Column(String(255), default="")
    performer: Mapped[str] = Column(String(255), default="")
    key: Mapped[str] = Column(String(64), default="")
    tempo: Mapped[str] = Column(String(64), default="")
    notes: Mapped[str] = Column(Text, default="")
    # V4: `link` — the MOST important field (spec §7).  Free text: a URL, a
    # YouTube/Spotify/own-page link, or a short note about the song.  First in
    # the editor, prominent in the info panel.  Literal default so the additive
    # forward-migration ALTERs it onto pre-V4 SQLite files.
    link: Mapped[str] = Column(String(512), default="")
    created_at: Mapped[datetime] = Column(DateTime, default=_now)
    modified_at: Mapped[datetime] = Column(DateTime, default=_now, onupdate=_now)
    slides: Mapped[list["SlideTable"]] = relationship(
        "SlideTable",
        cascade="all, delete-orphan",
        order_by="SlideTable.order",
        back_populates="song_db",
    )


class SlideTable(Base):
    __tablename__ = "slides"
    id: Mapped[int] = Column(Integer, primary_key=True)
    song_id: Mapped[int] = Column(ForeignKey("songs.id", ondelete="CASCADE"), index=True)
    order: Mapped[int] = Column(Integer, default=0)
    type: Mapped[str] = Column(String(32), default="other")
    text: Mapped[str] = Column(Text, default="")
    song_db: Mapped[SongTable] = relationship(back_populates="slides")


class EventTable(Base):
    __tablename__ = "events"
    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(255), nullable=False, default="")
    date: Mapped[str] = Column(String(120), default="")
    description: Mapped[str] = Column(Text, default="")
    # V3 U8: per-list (per-event) placeholder override.  When set, the display
    # uses this image for this event instead of the global default (U7).  None
    # means "fall through to the global default" (the `custom ? global` rule).
    # Added after `events` existed, so the forward-migration
    # (_migrate_missing_columns) ALTERs it onto older SQLite files.
    custom_placeholder: Mapped[int | None] = Column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = Column(DateTime, default=_now)
    modified_at: Mapped[datetime] = Column(DateTime, default=_now, onupdate=_now)
    songs: Mapped[list["EventSongTable"]] = relationship(
        "EventSongTable",
        cascade="all, delete-orphan",
        order_by="EventSongTable.order",
        back_populates="event_db",
    )


class EventSongTable(Base):
    __tablename__ = "event_songs"
    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    song_id: Mapped[int] = Column(Integer, index=True)
    order: Mapped[int] = Column(Integer, default=0)
    title_override: Mapped[str] = Column(String(255), default="")
    event_db: Mapped[EventTable] = relationship(back_populates="songs")


class DisplayProfileTable(Base):
    __tablename__ = "display_profiles"
    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(120), nullable=False, default="")
    aspect: Mapped[str] = Column(String(16), default="16:9")
    resolution: Mapped[str] = Column(String(32), default="1920x1080")
    font: Mapped[str] = Column(String(120), default="Georgia, 'Times New Roman', serif")
    font_size: Mapped[int] = Column(Integer, default=90)
    margin: Mapped[int] = Column(Integer, default=40)
    line_height: Mapped[float] = Column(Float, default=1.1)
    alignment: Mapped[str] = Column(String(16), default="center")
    width: Mapped[str] = Column(String(16), default="100%")
    # U12: per-element spacing — margin/padding for body, #stage, #slide.
    # Each is a free CSS value (px / vh / vw / % / shorthands).  The literal
    # defaults mirror the baked-in CSS, so a migrated "Domyślny" profile
    # renders identically to the pre-U12 built-in look.
    body_margin: Mapped[str] = Column(String(32), default="0")
    body_padding: Mapped[str] = Column(String(32), default="0")
    stage_margin: Mapped[str] = Column(String(32), default="0")
    stage_padding: Mapped[str] = Column(String(32), default="5vh 6vw")
    slide_margin: Mapped[str] = Column(String(32), default="0")
    slide_padding: Mapped[str] = Column(String(32), default="0")
    # Pad X/Y (px): sliders in Ustawienia tekstu (lewo/prawo, góra/dół #slide).
    slide_padding_x: Mapped[int] = Column(Integer, default=0)
    slide_padding_y: Mapped[int] = Column(Integer, default=0)
    # U12c: colors + whitespace. Defaults mirror the baked-in /display CSS
    # (#slide white on #000 body, white-space:pre-wrap) so a migrated
    # "Domyślny" profile renders identically.
    font_color: Mapped[str] = Column(String(32), default="#fff")
    bg_color: Mapped[str] = Column(String(32), default="#000")
    whitespace: Mapped[int] = Column(Integer, default=1)
    # U17: auto-shrink — when ON, /display fits the slide text to the viewport
    # (shrinks the font until it fits; OFF = fixed profile size).  Default OFF
    # (0) so existing slides render exactly as before.
    autoshrink: Mapped[int] = Column(Integer, default=0)
    # U17b: shrink threshold — a slide only shrinks when it has MORE than this
    # many visual lines.  Slides at/below the threshold keep the fixed profile
    # size (no shrinking).  Default 5.
    shrink_threshold: Mapped[int] = Column(Integer, default=5)


class PresentationStateTable(Base):
    """Single row (id=1): last-known presentation state, persisted on shutdown."""

    __tablename__ = "presentation_state"
    id: Mapped[int] = Column(Integer, primary_key=True, default=1)
    event_id: Mapped[int | None] = Column(Integer, nullable=True)
    song_id: Mapped[int | None] = Column(Integer, nullable=True)
    slide_index: Mapped[int] = Column(Integer, default=0)
    # G3 pending (wybór wymagający potwierdzenia) — NULL = nothing pending.
    pending_song_id: Mapped[int | None] = Column(Integer, nullable=True)
    pending_event_id: Mapped[int | None] = Column(Integer, nullable=True)
    cover_enabled: Mapped[int] = Column(Integer, default=0)
    active_profile_id: Mapped[int | None] = Column(Integer, nullable=True)
    # QR mode: when set, /display shows the QR code instead of the cover —
    # it has priority over cover (see PresentationService._should_cover).
    qr_enabled: Mapped[int] = Column(Integer, default=0)
    # Tło (background): when set, /display paints the placeholder image BEHIND
    # the slide text (cover_enabled paints it OVER).  Independent flag, so a
    # new DB column is migrated in by _migrate_missing_columns.
    background_enabled: Mapped[int] = Column(Integer, default=0)
    # V4 ad-hoc (swój tekst): free-form text typed by the operator, shown
    # VERBATIM on /display while custom_text_on is set — a stand-in for the
    # active slide's text (cover/QR keep priority).  Literal defaults keep
    # the additive forward-migration (_migrate_missing_columns) working.
    custom_text: Mapped[str] = Column(Text, default="")
    custom_text_on: Mapped[int] = Column(Integer, default=0)


# --------------------------------------------------------------------
# Placeholders / cover images    (V3 U7 -- global default placeholder)
#
# A placeholder (zaślepka) is an image the operator can display on the
# projector.  V3 U7 adds the *global* default; U8 adds a per-list
# override with resolution `list.custom_placeholder ?: global.default`.
#
# Images are stored as SQLite BLOBs (no filesystem/static layer).  The
# default pointer lives in a singleton config row, so changing the global
# default NEVER deletes the previous image's bytes -- it stays available
# to select back or as a per-list override (don't delete the old one
# before the new one is saved; spec 7.3).
# --------------------------------------------------------------------
class PlaceholderImageTable(Base):
    """A single available placeholder image (bytes stored as a BLOB)."""

    __tablename__ = "placeholder_images"
    id: Mapped[int] = Column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = Column(String(128), nullable=False, default="")
    mime: Mapped[str] = Column(String(64), nullable=False, default="")
    data: Mapped[bytes | None] = Column(LargeBinary, nullable=True)
    size: Mapped[int] = Column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = Column(DateTime, default=_now)
    updated_at: Mapped[datetime] = Column(DateTime, default=_now, onupdate=_now)


class PlaceholderConfigTable(Base):
    """Singleton row (id=1): cover + background image pointers."""

    __tablename__ = "placeholder_config"
    id: Mapped[int] = Column(Integer, primary_key=True, autoincrement=True)
    # which PlaceholderImage is the global default (zaślepka); None = none yet
    global_default_image_id: Mapped[int | None] = Column(Integer, nullable=True)
    # which PlaceholderImage is used as background under text; None = none yet
    background_image_id: Mapped[int | None] = Column(Integer, nullable=True)
    # Solid-color stub (hex, e.g. "#1e3a5f"); None = no color stub set
    stub_color: Mapped[str | None] = Column(String(7), nullable=True)
    created_at: Mapped[datetime] = Column(DateTime, default=_now, onupdate=_now)
    updated_at: Mapped[datetime] = Column(DateTime, default=_now, onupdate=_now)


def make_engine(db_path: str):
    if db_path != ":memory:":
        d = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(d, exist_ok=True)
    url = "sqlite:///" + db_path
    return create_engine(url, future=True, connect_args={"check_same_thread": False})


def _column_dialect_default(column):
    """Turn a Python-side Column default into a SQL literal SQLite accepts.

    A Column default is evaluated in Python per-row, but adding a column
    directly to an existing table needs a SQL DEFAULT so pre-existing rows
    get filled.  We render the common literal types; anything unhandled
    falls back to NULL so the migration never aborts.
    """
    default = getattr(column, "default", None)
    if default is None:
        return None
    val = getattr(default, "arg", None)
    if callable(val):
        return None  # deferred callable — leave NULL (column is nullable)
    dt = column.type
    if isinstance(dt, Boolean):
        return "1" if val else "0"
    if isinstance(val, bool):
        return "1" if val else "0"
    if isinstance(val, (int, float, str)):
        return f"'{val}'" if isinstance(val, str) else str(val)
    return None


def _migrate_missing_columns(engine):
    """Best-effort forward-migration for pre-existing SQLite files.

    create_all() only builds tables that do not yet exist; it never adds
    columns to an existing one.  Pre-G3 databases (before pending_song_id /
    pending_event_id were wired into PresentationStateTable) therefore fail
    the very first SELECT.  This routine reconciles every mapped table with
    the live schema: for each mapped column absent from the table it emits a
    single ``ALTER TABLE ADD COLUMN`` (idempotent and additive).  DDL on an
    existing table must not fail the app.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    added = []
    try:
        with engine.connect() as conn:
            for table in Base.metadata.tables.values():
                if table.name not in existing_tables:
                    continue
                table_cols = {c["name"]: c for c in inspector.get_columns(table.name)}
                for col in table.columns:
                    if col.name in table_cols:
                        continue
                    dt = col.type
                    if isinstance(dt, Boolean) or col.primary_key:
                        continue  # PK / boolean columns are risky to add
                    sql = "ALTER TABLE %s ADD COLUMN %s %s" % (
                        table.name,
                        col.name,
                        col.type.compile(engine.dialect),
                    )
                    dflt = _column_dialect_default(col)
                    if dflt is not None:
                        sql += " DEFAULT " + dflt
                    conn.execute(text(sql))
                    added.append((table.name, col.name))
            if added:
                conn.commit()
    except Exception:
        # DDL on a user DB must never crash startup; log and move on.
        import logging

        logging.warning(
            "init_db: failed to reconcile missing columns: %s",
            getattr(__import__("sys", fromlist=["exc_info"]).exc_info()[1], "__str__", lambda: "unknown"),
        )
        return
    return added


DEFAULT_COVERS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "covers"
)


def _seed_default_placeholder(sessionmaker):
    """Seed the default placeholder image from the ``covers/`` directory.

    Reads the first PNG found in ``covers/`` (typically the meeting cover
    image) and stores it as a placeholder image, then designates it as the
    global default.  If the image is already seeded the call is a no-op.
    """
    import glob as glob_mod

    sm = sessionmaker()
    try:
        row = sm.get(PlaceholderConfigTable, 1)
        if row and row.global_default_image_id is not None:
            return  # already seeded
    except Exception:
        pass
    finally:
        sm.close()

    # Find the first PNG in covers/
    covers_dir = DEFAULT_COVERS_DIR
    if not os.path.isdir(covers_dir):
        return  # no covers directory — leave it empty
    png_files = sorted(glob_mod.glob(os.path.join(covers_dir, "*.png")))
    if not png_files:
        return  # no PNG found

    # Use the first (or only) PNG as the global default
    fp = png_files[0]
    raw = open(fp, "rb").read()
    if not raw:
        return

    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from napisownia.services import catalog as ct

    sm2 = sessionmaker()
    try:
        # Check if already seeded (by filename)
        existing = sm2.query(PlaceholderImageTable).filter(PlaceholderImageTable.name == os.path.basename(fp)).first()
        if existing:
            # Already seeded — just set as default if not yet
            cfg = sm2.get(PlaceholderConfigTable, 1)
            if cfg and cfg.global_default_image_id is None:
                cfg.global_default_image_id = existing.id
                sm2.commit()
            return

        info = ct.add_placeholder_image(sm2, os.path.basename(fp), "image/png", raw)
        ct.set_global_default_placeholder(sm2, info["id"])
    finally:
        sm2.close()


def init_db(db_path: str = "./data/napisownia.db") -> "sessionmaker":
    """Create schema (and migrate missing columns) and return a sessionmaker."""
    engine = make_engine(db_path)
    Base.metadata.create_all(engine)
    _migrate_missing_columns(engine)
    _seed_default_placeholder(make_sessionmaker(engine))
    return make_sessionmaker(engine)


def make_sessionmaker(engine):
    return sessionmaker(bind=engine, future=True, autoflush=False, expire_on_commit=False)
