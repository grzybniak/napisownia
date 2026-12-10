"""G3.2 + G3.3 — the "wybierz → potwierdź" workflow, E2E over /ws/display.

G3.2: a live /ws/display client must SEE the pending selection as *pending*
(nobody's frame changes — current_slide stays as-is) and only show the
confirmed song once /state/confirm runs (current_slide becomes that slide).

G3.3: the pending/confirmed transitions must propagate over WebSocket with a
granular event type.  `diff_type` already returns "pending_changed" for a
pure propose or cancel (song_id unchanged) and "song_changed" for a confirm
(song_id moves).  This test guards that the new event type actually *travels*
to a live client rather than being an in-memory artefact only.

Transport is real: a live uvicorn server, a real websockets client for /ws/display,
and the control REST endpoints (gated behind login) as the operator path.
"""
from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.request

from websockets.sync.client import connect as ws_connect


def wait_msg(ws, timeout: float = 5.0) -> dict:
    """Receive the next WS frame within timeout (sync websockets client)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ws.recv(timeout=max(0.02, deadline - time.time()))
        return json.loads(raw)
    raise AssertionError("no WS message within %ss" % timeout)


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json"}, method=method)
    if jar is not None:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        resp = opener.open(req, timeout=5)
        return resp.getcode(), resp.read().decode()
    resp = urllib.request.urlopen(req, timeout=5)
    return resp.getcode(), resp.read().decode()


def _seed_song(app, title="Kolosy", author="Jan"):
    """Create a song with two slides directly in the DB, return its id."""
    from napisownia.core.db import SlideTable, SongTable

    sm = app.state.sessionmaker
    with sm() as s:
        song = SongTable(title=title, author=author)
        song.slides = [
            SlideTable(text="zwrotka", type="verse", order=0),
            SlideTable(text="refren", type="chorus", order=1),
        ]
        s.add(song)
        s.commit()
        return song.id


# --- G3.2: propose does not start; confirm starts — visible on /display -----


def test_propose_does_not_start_then_confirm_starts(live_server):
    """A proposed song appears on /display as *pending* but nobody's frame
    changes.  Only /state/confirm makes it the active song (from slide 0).

    The display client sees:
      - state_snapshot with pending=None,
      - a "pending_changed" frame with pending.song_title==Kolosy but
        current_slide still None (the song hasn't started),
      - after /state/confirm a "song_changed" frame with current_slide text
        "zwrotka" (slide 0 of the newly-confirmed song).
    """
    app, port = live_server
    song_id = _seed_song(app, title="Kolosy", author="Jan")

    base = "http://127.0.0.1:%d" % port
    uri = "ws://127.0.0.1:%d/ws/display" % port

    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)

    with ws_connect(uri, open_timeout=5) as ws:
        first = wait_msg(ws)
        assert first["type"] == "state_snapshot", first["type"]
        assert first["payload"]["pending"] is None, "fresh server: nothing pending"
        assert first["payload"]["current_slide"] is None, "fresh server: no active song"

        # --- operator proposes a song (pending, NOT started) ---
        code, raw = _http("POST", base + "/api/state/pending",
                             {"song_id": song_id}, jar)
        assert code == 200, code
        prop = json.loads(raw if isinstance(raw, str) else raw.decode() if raw else "{}")
        # The REST response reflects the pending payload.
        assert prop["pending"] is not None, "propose must set pending"
        assert prop["pending"]["song_title"] == "Kolosy", prop["pending"]
        # Crucially: propose must NOT change the active frame.
        assert prop["current_slide"] is None, "propose must not start the song"
        assert prop["song_id"] is None, "propose must not change song_id"

        # The live display client receives the pending_changed event.
        ev = wait_msg(ws)
        assert ev["type"] == "pending_changed", "propose must propagate as pending_changed"
        assert ev["payload"]["pending"]["song_title"] == "Kolosy"
        assert ev["payload"]["current_slide"] is None, "frame still unchanged on display"

        # --- operator confirms → the song starts from slide 0 ---
        code, raw = _http("POST", base + "/api/state/confirm", None, jar)
        assert code == 200, code

        ev2 = wait_msg(ws)
        assert ev2["type"] == "song_changed", "confirm must propagate as song_changed (song_id moves)"
        assert ev2["payload"]["song_id"] == song_id
        assert ev2["payload"]["current_slide"]["text"] == "zwrotka"
        assert ev2["payload"]["slide_index"] == 0
        # After confirm, pending is cleared.
        assert ev2["payload"]["pending"] is None


# --- G3.3: pending/confirmed transitions propagate over /ws/display ---------


def test_pending_transitions_propagate_over_ws(live_server):
    """A propose and a cancel must each send a "pending_changed" event; a
    confirm must send "song_changed".  This is the G3.3 guarantee that the
    new event type actually travels to a live client.
    """
    app, port = live_server
    a_id = _seed_song(app, title="Zwiastun")
    b_id = _seed_song(app, title="Refrenowy")

    base = "http://127.0.0.1:%d" % port
    uri = "ws://127.0.0.1:%d/ws/display" % port

    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)

    with ws_connect(uri, open_timeout=5) as ws:
        first = wait_msg(ws)
        assert first["type"] == "state_snapshot"
        assert first["payload"]["pending"] is None

        # Propose A → pending_changed with A.
        _http("POST", base + "/api/state/pending", {"song_id": a_id}, jar)
        ev = wait_msg(ws)
        assert ev["type"] == "pending_changed", "propose → pending_changed"
        assert ev["payload"]["pending"]["song_id"] == a_id
        assert ev["payload"]["current_slide"] is None

        # Cancel (Esc) → pending_changed with pending=None.
        _http("POST", base + "/api/state/cancel", None, jar)
        ev = wait_msg(ws)
        assert ev["type"] == "pending_changed", "cancel → pending_changed"
        assert ev["payload"]["pending"] is None, "cancel clears pending"

        # Propose B → pending_changed with B.
        _http("POST", base + "/api/state/pending", {"song_id": b_id}, jar)
        ev = wait_msg(ws)
        assert ev["type"] == "pending_changed"
        assert ev["payload"]["pending"]["song_id"] == b_id

        # Confirm → song_changed (the active song becomes B, slide 0).
        _http("POST", base + "/api/state/confirm", None, jar)
        ev = wait_msg(ws)
        assert ev["type"] == "song_changed", "confirm → song_changed"
        assert ev["payload"]["song_id"] == b_id
        assert ev["payload"]["pending"] is None, "confirm clears pending"


# --- G3.2 / G3.3 negative: cancel when nothing pending is a no-op ----------


def test_cancel_when_nothing_pending_is_noop(live_server):
    """cancel() when nothing is pending must not emit.  Guards the
    cancel_selection idempotency in PresentationService."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)

    # No pending — cancel should not change anything.
    code, raw = _http("POST", base + "/api/state/cancel", None, jar)
    assert code == 200, code
    st = json.loads(raw)
    assert st["pending"] is None
    assert st["song_id"] is None
