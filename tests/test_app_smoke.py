"""Smoke test for the FastAPI application wiring.

Guards the exact regressions that broke the app layer:
- display.py must exist (api/__init__.py imports it)
- app.py must build without import/syntax errors
- control / realtime / display routers must be mounted
- public REST snapshot endpoints must be reachable
No live server / no httpx needed: build the app and inspect the route table.
"""

from __future__ import annotations

import os

import pytest


def _all_paths(app) -> set:
    out: set[str] = set()
    stack = [app.router.routes]
    while stack:
        routes = stack.pop()
        for r in routes:
            p = getattr(r, "path", None)
            if p:
                out.add(p)
            # Starlette's lazy include stores the real routes on original_router
            sub = getattr(r, "original_router", None) or getattr(r, "routes", None)
            if sub:
                stack.append(sub.routes if hasattr(sub, "routes") else sub)
    return out


@pytest.fixture()
def app():
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    from napisownia.app import build_app

    return build_app()


def _p(prefix: str, p: str) -> str:
    """Prefix a route path; a root ("/") stays at the app root even when a
    prefix is configured."""
    return p if p == "/" else prefix.rstrip("/") + p


def test_app_builds(app):
    from napisownia.core.config import get_settings

    prefix = get_settings().base_prefix  # "" when no prefix configured
    paths = _all_paths(app)
    # views
    for p in ("/display", "/reader", "/control", "/import-export"):
        assert _p(prefix, p) in paths, f"missing view {_p(prefix, p)}"
    # websocket routes
    for p in ("/ws/display", "/ws/reader"):
        assert _p(prefix, p) in paths, f"missing ws {_p(prefix, p)}"
    # control REST
    for p in ("/api/auth/login", "/api/state"):
        assert _p(prefix, p) in paths, f"missing control {_p(prefix, p)}"
    # display REST
    assert _p(prefix, "/api/display/snapshot") in paths
    # state navigation endpoints (the /control panel's ACTION_URL keys)
    for p in (
        "/api/state/prev",
        "/api/state/next",
        "/api/state/first",
        "/api/state/last",
        "/api/state/cover",
        "/api/state/qr",
        "/api/state/background",
        "/api/state/confirm",
        "/api/state/cancel",
    ):
        assert _p(prefix, p) in paths, f"missing state action {_p(prefix, p)}"
    # the prefix is applied to the root; /health stays public & unprefixed
    assert (_p(prefix, "/") in paths) or ("/" in paths)
    assert "/health" in paths, "missing /health"


def test_control_panel_html_uses_prefixed_action_urls(app):
    """Regression: POST /api/state/next 404.

    When the app runs under a base path (NAPISOWNIA_BASE_PREFIX, or the
    QRCODE_URL path) the served /control HTML must reference the
    *prefixed* root-absolute URLs (e.g. /napisownia/api/state/next) —
    _apply_prefix rewrites the fetch/url= positions, and the browser
    hits the mounted route.  The unprefixed template strings would
    404 behind the proxy.
    """
    from fastapi.testclient import TestClient

    client = TestClient(app)
    r = client.get(_p(get_settings_prefix(app), "/control"))
    assert r.status_code == 200
    html = r.text
    prefix = get_settings_prefix(app)
    if prefix:
        for p in (
            "/api/state/prev",
            "/api/state/next",
            "/api/state/first",
            "/api/state/last",
            "/api/state/cover",
            "/api/state/qr",
            "/api/state/background",
            "/api/state/confirm",
            "/api/state/cancel",
        ):
            assert f'"{prefix}{p}"' in html, f"control HTML must reference prefixed {prefix}{p}"


def test_song_editor_html_uses_prefixed_return_urls(tmp_path, monkeypatch):
    """Regression: Powrót on /song/{id}/edit 404s under a base path.

    cancelEdit() assigns a *ternary* to window.location.href
    (``eventId ? '/control...' : '/control'``) — the string literals do not
    sit directly after ``=`` so the rewriter must also handle ternary
    branches, or the redirect drops the base prefix.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from napisownia.app import build_app
    from napisownia.core import config
    from napisownia.core.db import Base, SongTable

    # Reuse the conftest fixture's tmp DB so the seeded song is visible.
    db_path = str(tmp_path / "test.db")
    eng = create_engine("sqlite:///" + db_path, future=True)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(SongTable(id=1, title="Test"))
        s.commit()

    # The app reads get_settings() which uses env vars; override both the
    # DB path (conftest pins :memory:) and the base prefix (conftest pins "").
    monkeypatch.setenv("NAPISOWNIA_DB_PATH", db_path)
    monkeypatch.setenv("NAPISOWNIA_BASE_PREFIX", "/napisownia")
    monkeypatch.setattr(config, "_settings", None)

    app = build_app(None)
    client = TestClient(app)
    r = client.get(_p("/napisownia", "/song/1/edit"))
    assert r.status_code == 200
    html = r.text
    assert "'/napisownia/control'" in html, "song-editor Powrót redirect must be prefixed: /napisownia/control"
    assert "/napisownia/api/songs/" in html, "song-editor save must hit the prefixed API: /napisownia/api/songs/"


def test_apply_prefix_rewrites_ternary_string_literals():
    """Regression: Powrót on /song/{id}/edit 404s under a base path.

    cancelEdit() assigns a *ternary* to window.location.href
    (``eventId ? '/control...' : '/control'``) — the string literals do not
    sit directly after ``=`` so the rewriter must also handle ternary
    branches, or the redirect drops the base prefix.
    """
    from napisownia.api.display import _apply_prefix

    base = "/napisownia"
    page = (
        "  window.location.href = eventId\n"
        "    ? '/control?event_id=' + encodeURIComponent(eventId)\n"
        "    : '/control';\n"
    )
    out = _apply_prefix(page, base)
    assert "'/napisownia/control?event_id='" in out
    assert "'/napisownia/control';" in out
    # idempotent: a second pass must be a no-op
    assert _apply_prefix(out, base) == out


def test_apply_prefix_leaves_concatenated_url_parts_alone():
    """Path tails like fetch('/api/songs/' + id + '/text') are not full
    root-absolute URLs; only the leading part may be rewritten."""
    from napisownia.api.display import _apply_prefix

    page = 'fetch("/api/songs/" + SONG_ID + "/text", {'
    out = _apply_prefix(page, "/napisownia")
    assert 'fetch("/napisownia/api/songs/" + SONG_ID + "/text",' in out
    assert _apply_prefix(out, "/napisownia") == out


def get_settings_prefix(app) -> str:
    from napisownia.core.config import get_settings

    return get_settings().base_prefix


def test_display_module_imports():
    from napisownia.api import display, display_router

    assert display.router is display_router


def test_health_route_and_main_entrypoint():
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    paths = _all_paths(build_app_health())
    assert "/health" in paths, "missing /health"
    # launch entry points must be importable (run.py, console-script)
    from napisownia.main import main, run

    assert main is run  # pyproject console-script maps to napisownia.main:run


def build_app_health():
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    from napisownia.app import build_app

    return build_app()
