"""Krok 4 E2E: the /display view + its WebSocket propagation.

Guards the exact thing Krok 4 promises: a slide change made through the
presentation service must reach a LIVE /ws/display client without the client
refreshing, and the /display HTML must apply the active profile's CSS.

Transport is real: a live uvicorn server on a real port, a real websockets
client, and the in-process service as the control path (the control REST
mutations land in Krok 6/7; here the service IS the control path, so no
fabricated "it works" claim — the assertion is a message that actually
travels the socket).
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn
from websockets.sync.client import connect as ws_connect

# --- helpers ---------------------------------------------------------------

def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_msg(ws, timeout: float = 5.0) -> dict:
    "Receive the next WS frame within timeout (sync websockets client)."
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ws.recv(timeout=max(0.02, deadline - time.time()))
        return json.loads(raw)
    raise AssertionError("no WS message within %ss" % timeout)


def run_uvicorn(app, host, port):
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning")
    uvicorn.Server(cfg).run()


@pytest.fixture()
def live_server(tmp_path):
    """Start a real uvicorn server on a real port; yield (app, port)."""
    import napisownia.app as appmod
    from napisownia.core.config import Settings

    db = os.fspath(tmp_path / "e2e.db")
    # Pass explicit Settings so this build never reuses the module-global
    # config cache (get_settings() memoizes the first db_path seen, which would
    # leak presentation state from a previous test into this "fresh" DB).
    app = appmod.build_app(Settings(db_path=db))
    app._e2e_port = free_port()

    t = threading.Thread(
        target=run_uvicorn, args=(app, "127.0.0.1", app._e2e_port), daemon=True)
    t.start()

    deadline = time.time() + 10  # wait for the listen socket to accept
    while time.time() < deadline:
        try:
            c = socket.create_connection(("127.0.0.1", app._e2e_port), timeout=0.25)
            c.close()
            break
        except OSError:
            time.sleep(0.05)
    else:
        raise AssertionError("uvicorn did not start listening")

    try:
        yield app, app._e2e_port
    finally:
        t.join(timeout=5)


# --- 1) display view HTML applies the active profile's CSS -----------------

def test_display_html_applies_profile_css(live_server):
    "The /display HTML wires the payload's profile into the page's CSS."
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/display", timeout=5).read().decode()
    assert "applyProfile" in html, "display view must apply profile CSS"
    assert "profile" in html, "display view must reference the payload's profile"
    assert "cover_enabled" in html, "display view must handle cover (last-wins)"


def test_display_applyprofile_guards_absent_title(live_server):
    """A present active profile must NOT crash draw() on the absent #title.

    Regression: /display has no #title element (removed in Krok 4), but
    applyProfile() referenced `title.style` unguarded.  The first time an
    operator saved a text setting from /control, the backend created a
    default profile; the next slide-change broadcast carried a non-null
    profile, so applyProfile hit `title.style.fontFamily` on null, the
    TypeError aborted draw() *before* the slide text was painted, and the
    silent ws try/catch swallowed it — the projector went blank.  The
    reference must be null-guarded.
    """
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/display", timeout=5).read().decode()
    assert 'id="title"' not in html, "#title must not be present in /display"
    # every line that touches title.style must null-guard it
    bad = [ln for ln in html.splitlines()
           if "title.style" in ln and "if(title)" not in ln]
    assert not bad, "unguarded title.style reference(s): %r" % bad


def test_display_cover_blanks_title_and_meta(live_server):
    """G6.5 / Space=żaślepe: the cover must hide the slide text and meta line.

    The #title element has been removed from /display (line 57).  The test
    now asserts that #title is absent and that #slide + #meta still blank
    when cov (cover) is on.
    """
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/display", timeout=5).read().decode()
    # #title has been removed from /display HTML
    assert 'id="title"' not in html, "#title must not be present in /display"
    assert "$('meta').textContent=(cov||qr)?''" in html, \
        "cover must blank the meta line (song · slide/n), not just the slide"
    assert "$('slide').textContent=(cov||qr)?''" in html


def test_cover_toggle_reaches_display_ws_with_flag(live_server):
    """The cover transition reaches a live /ws/display client as cover_enabled.

    A no-image cover is driven through svc.toggle_cover(); the broadcast must
    carry cover_enabled so the projector can blank slide + title + meta in lock-step.
    """
    app, port = live_server
    uri = f"ws://127.0.0.1:{port}/ws/display"

    from napisownia.core.db import SlideTable, SongTable
    sm = app.state.sessionmaker
    with sm() as s:
        song = SongTable(title="Telefon", author="t")
        song.slides = [SlideTable(text="zwrotka", type="verse", order=0)]
        s.add(song)
        s.commit()
        song_id = song.id

    svc = app.state.service
    svc.select_song(song_id)
    with ws_connect(uri, open_timeout=5) as ws:
        # First frame is the snapshot; it must already carry the cover flag so
        # a late-joining projector knows its current cover state.
        snap = wait_msg(ws, timeout=5)
        assert snap["type"] == "state_snapshot", snap["type"]
        assert "cover_enabled" in snap["payload"], snap
         # turn the cover on -> a cover_changed frame flips the flag to True
        svc.toggle_cover()
        cov = wait_msg(ws, timeout=5)
        assert cov["type"] == "cover_changed", cov["type"]
        assert cov["payload"].get("cover_enabled") is True, cov["payload"]
         # back off -> same granular event, flag cleared (the projector can
         # repaint title + meta + slide back on).
        svc.toggle_cover()
        off = wait_msg(ws, timeout=5)
        assert off["type"] == "cover_changed", off["type"]
        assert off["payload"].get("cover_enabled") is False, off["payload"]


def test_state_change_propagates_to_display_ws(live_server):
    "A service transition reaches a live display client over the socket."
    app, port = live_server
    uri = f"ws://127.0.0.1:{port}/ws/display"

    from napisownia.core.db import SlideTable, SongTable
    sm = app.state.sessionmaker
    with sm() as s:
        song = SongTable(title="Kolosy", author="test")
        song.slides = [
            SlideTable(text="zwrotka", type="verse", order=0),
            SlideTable(text="refren", type="chorus", order=1),
        ]
        s.add(song)
        s.commit()
        song_id = song.id

    svc = app.state.service
    # Use the connect() context manager: it connects on enter and closes
    # deterministically on exit, avoiding the 17.x "must be used as a context
    # manager / no close frame" teardown race.
    with ws_connect(uri, open_timeout=5) as ws:
        first = wait_msg(ws)
        assert first["type"] == "state_snapshot", first["type"]
        assert first["payload"].get("current_slide") is None

        svc.select_song(song_id)     # control path: pick the song
        mid = wait_msg(ws)
        assert mid["type"] == "song_changed", mid["type"]
        assert mid["payload"]["current_slide"]["text"] == "zwrotka"
        assert mid["payload"]["slide_index"] == 0

        svc.next()     # advance one slide
        nxt = wait_msg(ws)
        assert nxt["type"] == "slide_changed", nxt["type"]
        assert nxt["payload"]["current_slide"]["text"] == "refren"
        assert nxt["payload"]["slide_index"] == 1


# --- Krok 5: /reader phone view with ITS OWN independent text settings -------

def _reader_html(app: "object", port: int) -> str:
    return urllib.request.urlopen(
        f"http://127.0.0.1:{port}/reader", timeout=5).read().decode()


def test_reader_html_has_own_settings_not_display_profile(live_server):
    """The reader styles text from ITS OWN persisted settings, never the projector's.

    DoD point 13: the Reader has independent text settings that must not affect
    anyone's DISPLAY. So the reader HTML:
      - persists its own settings to localStorage (per-device, independent),
      - applies them via applyReaderSettings(),
      - subscribes to /ws/reader (its own route, same source of truth),
      - and does NOT apply the projector's profile (applyProfile is display-only).
    """
    app, port = live_server
    html = _reader_html(app, port)
    assert "localStorage" in html, "reader must persist its own settings per device"
    assert "applyReaderSettings" in html, "reader must apply its OWN settings"
    assert "/ws/reader" in html, "reader must subscribe to its own ws route"
    # Independence guarantee: the reader must NOT borrow the projector's style.
    assert "applyProfile" not in html, "reader must not use DISPLAY's profile"


def test_state_change_propagates_to_reader_ws(live_server):
    """A control-side transition reaches a live /ws/reader client too.

    DoD point 13 / spec READER: an operator change updates every active reader.
    Same E2E shape as the display test, over the reader's own socket.
    """
    app, port = live_server
    uri = f"ws://127.0.0.1:{port}/ws/reader"

    from napisownia.core.db import SlideTable, SongTable
    sm = app.state.sessionmaker
    with sm() as s:
        song = SongTable(title="Telefon", author="test")
        song.slides = [
            SlideTable(text="zwrotka", type="verse", order=0),
            SlideTable(text="refren", type="chorus", order=1),
            ]
        s.add(song)
        s.commit()
        song_id = song.id

    svc = app.state.service
    with ws_connect(uri, open_timeout=5) as ws:
        first = wait_msg(ws)
        assert first["type"] == "state_snapshot", first["type"]
        assert first["payload"].get("current_slide") is None

        svc.select_song(song_id)
        mid = wait_msg(ws)
        assert mid["type"] == "song_changed", mid["type"]
        assert mid["payload"]["current_slide"]["text"] == "zwrotka"

        svc.next()
        nxt = wait_msg(ws)
        assert nxt["type"] == "slide_changed", nxt["type"]
        assert nxt["payload"]["current_slide"]["text"] == "refren"
        assert nxt["payload"]["slide_index"] == 1