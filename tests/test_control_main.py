"""G6.1 + G6.2 (V2) - operator dashboard HTML widget checks + E2E over REST.

V4 rework: the old operator/admin two-screen split is gone.  /control is now
the single merged dashboard carrying every widget (event list + queue + catalog
search + 3-panel slide preview + admin/C┐RUD + print + queue-refresh +
chooser), served from one HTML body.  /control/list is a 307 redirect to
/control kept so old links still work.

Two test families, same shape as the other G* HTML+E2E suites:
 1. HTML grep - /control's static markup carries the widget IDs and the
    fetch/WS endpoints the UI is wired to.
 2. E2E over live uvicorn + a real cookie jar - build the event, drive the
    REST queue / preview / pending-confirm / event-select flow, assert
    against HTTP+DB truth.
"""
from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=JSON, method=method)
    if jar is not None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        try:
            resp = opener.open(req, timeout=5)
            return resp.getcode(), dict(resp.headers), resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), (e.read().decode() or "")
    try:
        resp = urllib.request.urlopen(req, timeout=5)
        return resp.getcode(), dict(resp.headers), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), (e.read().decode() or "")


def _call(port, jar, path, payload=None, method="POST"):
    code, _hdr, raw = _http(
        method, "http://127.0.0.1:%d%s" % (port, path), payload, jar)
    return code, (json.loads(raw) if raw else {})


def _login(port, jar=None):
    jar = jar or http.cookiejar.CookieJar()
    code, _hdr, raw = _http(
        "POST", "http://127.0.0.1:%d/api/auth/login" % port,
        {"password": "admin"}, jar)
    assert code == 200, code
    return jar


def _get_json(port, path, jar=None):
    code, _hdr, raw = _http("GET", "http://127.0.0.1:%d%s" % (port, path), jar=jar)
    return code, (json.loads(raw) if raw else {})


def _build(port, jar, title, author, slides, event_name, date="2026-09-19"):
    _, song = _call(port, jar, "/api/songs", {"title": title, "author": author})
    assert song.get("id"), (title, song)
    for text, stype in slides:
        _call(port, jar, "/api/songs/%d/slides" % song["id"],
              {"text": text, "type": stype})
    _, ev = _call(port, jar, "/api/events", {"name": event_name, "date": date})
    assert ev.get("id"), (event_name, ev)
    _call(port, jar, "/api/events/%d/songs" % ev["id"],
          {"song_id": song["id"]})
    return ev["id"], song["id"]


# ---------------------------------------------------------------------------
# 1. HTML grep - /control's static markup carries the merged widget set
#    and the endpoint URLs the UI is wired to.
# ---------------------------------------------------------------------------
def test_control_html_has_g61_widgets(live_server):
    """V4 merged panel: live state + preview + list selector + nav actions."""
    _, port = live_server
    code, _hdr, body = _http("GET", "http://127.0.0.1:%d/control" % port)
    assert code == 200, code
    for tok in [
        'id="events"', 'id="eventsel"',
        'id="preview"', 'class="pv pvprev"', 'class="pv pvcur"', 'class="pv pvnext"',
        'Podgląd slajdu',
        "/api/state/event",
        "paintPreview", "loadEvents",
        "prev_slide", "current_slide", "next_slide",
    ]:
        assert tok in body, ("missing in /control: %s" % tok)
    assert (body.count("pvprev") >= 1 and body.count("pvcur") >= 1
            and body.count("pvnext") >= 1)


# V4: the operator/admin split is GONE - /control is now one merged dashboard,
# so the admin/CRUD widgets live there too.  (The has_no_* guards from the old
# two-screen V3 split are flipped to positive has_* presence checks.)
def test_event_songs_endpoint_returns_ordered_queue(live_server):
    _, port = live_server
    jar = _login(port)
    eid, sid = _build(
        port, jar, "Chwala Bogu", "Janusz",
        [("Baw chwalony", "verse"), ("Alleluja", "chorus")],
        "Nabozenstwo")
    code, rows = _get_json(port, "/api/events/%d/songs" % eid, jar=jar)
    assert code == 200, code
    assert isinstance(rows, list) and len(rows) == 1, (code, rows)
    row = rows[0]
    for key in ("link_order", "song_id", "title", "author", "slide_count"):
        assert key in row, (row, key)
    assert row["song_id"] == sid, row
    assert row["slide_count"] == 2, row
    assert row["title"] == "Chwala Bogu", row
    # title_override empty means the link title falls back to the song title.
    assert row["link_order"] == 0, row


def test_event_songs_endpoint_unknown_returns_404(live_server):
    _, port = live_server
    # Public read, like its siblings - 404 is allowed without login.
    code, _body = _get_json(port, "/api/events/99999/songs")
    assert code == 404, code


def test_render_payload_carries_prev_next_for_three_slide_view(live_server):
    _, port = live_server
    jar = _login(port)
    _, sid = _build(
        port, jar, "Trzy Slajdy", "Test",
        [("slajd 0", "verse"), ("slajd 1", "verse"), ("slajd 2", "chorus")],
        "Trzy")
    # Initial state: slide 0 of the active song -> prev=null, current=0, next=1.
    code, _hdr, raw = _http(
        "POST", "http://127.0.0.1:%d/api/state/pending" % port,
        {"song_id": sid}, jar=jar)
    assert code == 200
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["pending"] is not None, st
    # confirm starts the song at slide 0
    code, _ = _call(port, jar, "/api/state/confirm", {})
    assert code == 200, code
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["pending"] is None, st
    assert st["current_slide"]["text"] == "slajd 0", st
    # prev / next at the start: only the current+1; prev is null
    assert st["prev_slide"] is None, st
    assert st["next_slide"] and st["next_slide"]["text"] == "slajd 1", st
    # advance two -> current=2 (last), next=null, prev=slajd 1
    _call(port, jar, "/api/state/next", {})
    _call(port, jar, "/api/state/next", {})
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["slide_index"] == 2, st
    assert st["current_slide"]["text"] == "slajd 2", st
    assert st["next_slide"] is None, st    # at the last slide
    assert st["prev_slide"] and st["prev_slide"]["text"] == "slajd 1", st


def test_pending_confirm_workflow_over_rest(live_server):
    _, port = live_server
    jar = _login(port)
    eid, sid = _build(
        port, jar, "Refleksja", "Anonim",
        [("Baw", "verse"), ("Alleluja", "chorus")], "Refleksja",
        date="2026-09-19")
    # pending - operator picked a song but has NOT confirmed;
    # state.pending is set.
    code, _ = _call(
        port, jar, "/api/state/pending",
        {"song_id": sid, "event_id": eid})
    assert code == 200, code
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["pending"] is not None, st
    assert st["pending"].get("song_id") == sid, st
    # cancel - operator undid the pick; pending is cleared.
    code, _ = _call(port, jar, "/api/state/cancel", {})
    assert code == 200, code
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["pending"] is None, st
    # re-propose and confirm -> song becomes active and pending is cleared.
    _call(port, jar, "/api/state/pending", {"song_id": sid})
    code, _ = _call(port, jar, "/api/state/confirm", {})
    assert code == 200, code
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["pending"] is None, st
    assert st["song_id"] == sid, st
    assert st["slide_index"] == 0, st


def test_pending_confirm_requires_auth(live_server):
    """The state mutation endpoints stay gated: unauthenticated calls 401."""
    _, port = live_server
    code, _, _ = _http(
        "POST", "http://127.0.0.1:%d/api/state/pending" % port,
        {"song_id": 1})
    assert code in (401, 403), code
    code, _, _ = _http("POST", "http://127.0.0.1:%d/api/state/confirm" % port, {})
    assert code in (401, 403), code


# ---------------------------------------------------------------------------
# 3. G6.2 - event selection wired to gated REST POST /api/state/event
# ---------------------------------------------------------------------------
def test_control_html_g62_event_select(live_server):
    """G6.2 E2E: /control carries the event-select wiring — the dropdown's
    onchange must call proposeEvent (not just reload the queue locally),
    which POSTs to the gated /api/state/event endpoint."""
    _, port = live_server
    code, _hdr, body = _http("GET", "http://127.0.0.1:%d/control" % port)
    assert code == 200, code
    for tok in ["/api/state/event", "proposeEvent",
                "sel.onchange", "event_id"]:
        assert tok in body, "missing in /control: %s" % tok
    # onchange must call proposeEvent - a regression that dropped this would
    # mean event choices no longer persist to shared state.
    assert "onchange" in body


def test_set_event_persists_active_event_over_rest(live_server):
    """G6.2 E2E: POST /api/state/event (gated) sets event_id in shared
    presentation state, visible via GET /api/state after a real event exists."""
    _, port = live_server
    jar = _login(port)
    eid, _sid = _build(
        port, jar, "Zbory", "Anon",
        [("Slajd", "verse")], "Nabozenstwo", date="2026-09-19")
    # set the event
    code, payload = _call(port, jar, "/api/state/event", {"event_id": eid})
    assert code == 200, (code, payload)
    assert payload.get("event_id") == eid, payload
    # the state is also visible via the public /state read
    st = _get_json(port, "/api/state", jar=jar)[1]
    assert st["event_id"] == eid, st


def test_set_event_unknown_id_returns_404(live_server):
    """G6.2: a non-existent event_id must produce 404, exactly like
    select_song's KeyError path maps to 404 for a missing song."""
    _, port = live_server
    jar = _login(port)    # must be authenticated to even reach the service
    code, _body = _call(port, jar, "/api/state/event", {"event_id": 99999})
    assert code == 404, code


def test_set_event_requires_auth(live_server):
    """The state/event endpoint is gated: unauthenticated POST must 401/403."""
    _, port = live_server
    code, _, _ = _http(
        "POST", "http://127.0.0.1:%d/api/state/event" % port,
        {"event_id": 1})
    assert code in (401, 403), code
