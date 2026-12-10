"""FastAPI application factory for Napisownia.

Builds the SQLite schema, instantiates the shared PresentationState service
bridged to the async Hub, and mounts the REST / WebSocket / view routers.
Laptop = server + database + source of truth; clients join over local LAN.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .api import control_router, display_router, import_export_router, qrcode_router, realtime_router
from .api.realtime import configure, make_emit
from .core.config import Settings, get_settings
from .core.db import Base, _migrate_missing_columns, make_engine, make_sessionmaker
from .services.hub import Hub
from .services.presentation import PresentationService

_STATIC_DIR = Path(__file__).parent / "static"


def build_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a fully wired FastAPI app instance."""
    settings = settings or get_settings()

    # --- persistence: create schema, make a bound sessionmaker -------------
    engine = make_engine(settings.db_path)
    Base.metadata.create_all(engine)
    # Pre-existing SQLite files keep an OLD events/presentation schema; create_all
    # only builds *missing tables* and never adds *missing columns*, so reconcile
    # the live schema additively (custom_placeholder, pending_song_id, …). This
    # is what init_db does; build_app previously skipped it, so uploading a
    # placeholder on an old DB crashed with "no such column".
    _migrate_missing_columns(engine)
    sessionmaker = make_sessionmaker(engine)

    # --- shared runtime state ---------------------------------------------
    hub = Hub()
    svc = PresentationService(sessionmaker, emit=None, config=settings)
    configure(hub, svc)               # realtime routes capture hub + service
    svc._emit = make_emit()           # apply(old,new) -> hub fan-out

    # --- app + wiring ------------------------------------------------------
    app = FastAPI(title="Napisownia", version="0.1")
    app.state.service = svc
    app.state.hub = hub
    app.state.sessionmaker = sessionmaker
    app.state.settings = settings

    # Base path (NAPISOWNIA_BASE_PREFIX, or derived from the QRCODE_URL path)
    # so the whole app can run behind a proxy on a sub-path (e.g. /napisownia).
    prefix = settings.base_prefix

    app.include_router(control_router, prefix=prefix)       # /api/* (login, state, CRUD)
    app.include_router(import_export_router, prefix=prefix)  # /api/export/*, /api/import/*, /api/sync
    app.include_router(qrcode_router, prefix=prefix)       # /qrcode (QR codes page)
    app.include_router(realtime_router, prefix=prefix)     # /ws/display, /ws/reader
    app.include_router(display_router, prefix=prefix)      # /, /display, /reader, /control, snapshot

    # CORS: lets a second machine's sync UI (different host:port) call the
    # read-only export + login endpoints cross-origin.  Origins come from
    # NAPISOWNIA_CORS_ORIGINS (comma-separated, "*" = any).  Write endpoints
    # are reached with the Bearer token, never cross-origin, so allowing the
    # standard verbs here does not widen the mutation surface.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get(prefix + "/health")
    def health() -> dict:
        return {"status": "ok", "service": "napisownia"}

    # Browsers auto-request /favicon.ico for the tab icon; serve the SVG logo.
    _favicon = _STATIC_DIR / "favicon.svg"

    @app.get(prefix + "/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(_favicon, media_type="image/svg+xml")

    @app.get(prefix + "/favicon.svg")
    def favicon_svg() -> FileResponse:
        return FileResponse(_favicon, media_type="image/svg+xml")

    return app
