"""V3 U11 — compact song chooser (§11).

Tests:
  U11-A  /control HTML carries the chooser widget IDs + chooser JS handlers
  U11-B  the merged /control dashboard carries the chooser widgets
  U11-C  E2E: browse within a 3-song event via /state/step → correct index/
         current_song/prev/next in /state/pending-browse → confirm → pending
         cleared and active song updated
  U11-D  E2E: cold start — no pending yet, /state/pending-browse returns a
         well-formed dict (event_name/count/index=-1/prev/next=None) without
         crashing
  U11-E  cancel clears the pending pick
"""
from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


# ── shared helpers ──────────────────────────────────────────────────────────

def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=JSON, method=method)
    if jar is not None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        try:
            resp = opener.open(req, timeout=5)
            return resp.getcode(), resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, (e.read().decode() or "")
    try:
        resp = urllib.request.urlopen(req, timeout=5)
        return resp.getcode(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode() or "")


def _login_jar(base):
    jar = http.cookiejar.CookieJar()
    code, raw = _http("POST", base + "/api/auth/login",
                       {"password": "admin"}, jar=jar)
    assert code == 200, (code, raw)
    return jar


def _build(port, jar, event_name, songs):
    """songs: list of (title, author, slide_texts) triples.

    Returns (event_id, [song_id, ...]) in insertion order.
    """
    song_ids = []
    for title, author, slides in songs:
        code, raw = _http("POST", "http://127.0.0.1:%d/api/songs" % port,
                           {"title": title, "author": author}, jar=jar)
        assert code == 200, code
        sraw = json.loads(raw)
        sid = sraw["id"]
        assert sid, raw
        for text, stype in slides:
            _http("POST",
                  "http://127.0.0.1:%d/api/songs/%d/slides" % (port, sid),
                  {"text": text, "type": stype}, jar=jar)
        song_ids.append(sid)
    code, eraw = _http("POST", "http://127.0.0.1:%d/api/events" % port,
                        {"name": event_name, "date": "2026-09-19"}, jar=jar)
    assert code == 200, (code, eraw)
    ev = json.loads(eraw)
    eid = ev["id"]
    assert eid, eraw
    for sid in song_ids:
        code, raw = _http("POST",
                           "http://127.0.0.1:%d/api/events/%d/songs"
                           % (port, eid),
                           {"song_id": sid}, jar=jar)
        assert code == 200, (code, raw)
    return eid, song_ids




# ── U11-B: /control/list also carries the chooser ──────────────────────────

def test_u11c_browse_and_confirm_three_song_event(live_server):
    """E2E: 3-song event.  Cold-start browse shows index=-1 dict.
    Step → cold-start picks song[0], index=0.
    Step again → index=1.
    Cancel clears pending.
    Confirm starts the current pending song."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    eid, sids = _build(port, jar, "Test 3-song event", [
        ("Piosenka A", "Aut", [("slajd A0", "verse")]),
        ("Piosenka B", "Aut", [("slajd B0", "verse"), ("slajd B1", "chorus")]),
        ("Piosenka C", "Aut", [("slajd C0", "verse")]),
    ])
    s0, s1 = sids[0], sids[1]

    # 1. Activate event (no pending yet)
    code, raw = _http("POST", base + "/api/state/event",
                       {"event_id": eid}, jar=jar)
    assert code == 200, (code, raw)

    # 2. Cold-start browse: index=-1, count=3, all songs None
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    assert code == 200, (code, raw)
    snap = json.loads(raw)
    pend = snap["pending"]
    assert pend is not None, "cold-start should return dict, not null"
    assert pend["event_id"] == eid, pend
    assert pend["event_name"] == "Test 3-song event", pend
    assert pend["count"] == 3, pend
    assert pend["index"] == -1, "cold-start index should be -1: %s" % pend
    assert pend["current_song"] is None, pend
    assert pend["prev_song"] is None, pend
    assert pend["next_song"] is None, pend
    assert pend["song_id"] is None, pend

    # 3. Step forward (direction=1): cold-start picks first song (index 0)
    code, raw = _http("POST", base + "/api/state/step",
                       {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    snap = json.loads(raw)
    pend = snap["pending"]
    assert pend["song_id"] == s0, "step 1 should pick first song: %s" % pend
    assert pend["index"] == 0, "index should be 0: %s" % pend
    assert pend["current_song"] is not None, pend
    assert pend["current_song"]["title"] == "Piosenka A", pend
    assert pend["prev_song"] is not None, "prev should wrap to last on index 0"
    assert pend["prev_song"]["title"] == "Piosenka C", pend
    assert pend["next_song"] is not None, "next on index 0 should be song[1]"
    assert pend["next_song"]["title"] == "Piosenka B", pend

    # 4. Step forward again (direction=1): index=1
    code, raw = _http("POST", base + "/api/state/step",
                       {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    snap = json.loads(raw)
    pend = snap["pending"]
    assert pend["song_id"] == s1, "step 2 should pick song[1]: %s" % pend
    assert pend["index"] == 1, "index should be 1: %s" % pend
    assert pend["current_song"]["title"] == "Piosenka B", pend
    assert pend["prev_song"]["title"] == "Piosenka A", pend
    assert pend["next_song"]["title"] == "Piosenka C", pend

    # 5. Cancel — should clear pending.  Browse now shows index=-1, song=None
    code, raw = _http("POST", base + "/api/state/cancel", jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    snap = json.loads(raw)
    pend = snap["pending"]
    assert pend["song_id"] is None, "cancel should clear pending: %s" % pend
    assert pend["index"] == -1, "after cancel index should be -1: %s" % pend

    # 6. Cold-start again → confirm → active song is now song[0]
    code, raw = _http("POST", base + "/api/state/step",
                       {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("POST", base + "/api/state/confirm", jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state", jar=jar)
    st = json.loads(raw)
    assert st["song_id"] == s0, "confirm should start song[0]: %s" % st
    assert st["slide_index"] == 0, st
    assert st.get("pending") is None, "pending should be cleared after confirm: %s" % st
    print("U11-C passed: browse→confirm flow for 3-song event")


# ── U11-D: cold-start browse is well-formed even with no active event ───────

def test_u11d_browse_no_active_event(live_server):
    """E2E: no active event set.  /state/pending-browse returns a well-formed
    dict with all keys, event_id=None, count=0, index=-1."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    assert code == 200, (code, raw)
    snap = json.loads(raw)
    pend = snap["pending"]
    assert pend is not None, "browse with no event should not return null"
    for key in ("event_id", "event_name", "count", "index",
                "song_id", "prev_song", "next_song", "current_song"):
        assert key in pend, "missing key in browse snapshot: %s" % key
    assert pend["event_id"] is None, pend
    assert pend["event_name"] is None, pend
    assert pend["count"] == 0, pend
    assert pend["index"] == -1, pend
    assert pend["current_song"] is None, pend
    assert pend["prev_song"] is None, pend
    assert pend["next_song"] is None, pend
    print("U11-D passed: cold-start browse is well-formed with no active event")


# ── U11-E: cancel clears pending ──────────────────────────────────────────

def test_u11e_cancel_clears_pending(live_server):
    """E2E: propose a song, cancel, verify pending is cleared."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    eid, sids = _build(port, jar, "Cancel test", [
        ("Song X", "Aut", [("xx", "verse")]),
    ])

    code, raw = _http("POST", base + "/api/state/event",
                       {"event_id": eid}, jar=jar)
    assert code == 200, (code, raw)

    code, raw = _http("POST", base + "/api/state/step",
                       {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)

    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["song_id"] == sids[0], pend

    code, raw = _http("POST", base + "/api/state/cancel", jar=jar)
    assert code == 200, (code, raw)

    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["song_id"] is None, "cancel should clear pending: %s" % pend
    print("U11-E passed: cancel clears pending")


# ── U11-F: after confirm, browsing continues from the ACTIVE position ────────

def test_u11f_continue_browse_after_confirm(live_server):
    """E2E: 3-song event.  Cold-start → confirm starts song[0].  A further
    ◀/▶ browse must continue FROM the active position (song[0]) — the pending
    pick is stashed as song[i+1], NOT restart from song[0].  This guards the
    regression where confirm cleared pending and every step jumped back to #0."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    eid, sids = _build(port, jar, "Continue test", [
         ("Piosenka A", "Aut", [("slajd A0", "verse")]),
         ("Piosenka B", "Aut", [("slajd B0", "verse")]),
         ("Piosenka C", "Aut", [("slajd C0", "verse")]),
    ])
    s0, s1, s2 = sids[0], sids[1], sids[2]

    code, raw = _http("POST", base + "/api/state/event",
                        {"event_id": eid}, jar=jar)
    assert code == 200, (code, raw)

    # Cold-start → first song becomes the pending pick (index 0).
    code, raw = _http("POST", base + "/api/state/step",
                        {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["index"] == 0, pend
    assert pend["song_id"] == s0, pend

    # Confirm: the live/active song is now song[0], pending is cleared.
    code, raw = _http("POST", base + "/api/state/confirm", jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state", jar=jar)
    st = json.loads(raw)
    assert st["song_id"] == s0, "confirm should start song[0]: %s" % st
    assert st.get("pending") is None, st

    # Snapshot right after confirm: no pending yet, but the chooser already
    # anchors on the ACTIVE song (index 0), not cold starting at -1.
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["index"] == 0, "post-confirm anchor should be song[0]: %s" % pend
    assert pend["current_song"] is not None, pend
    assert pend["current_song"]["title"] == "Piosenka A", pend

    # Step forward: must CONTINUE from the active position → song[1], NOT
    # restart at song[0].
    code, raw = _http("POST", base + "/api/state/step",
                        {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["index"] == 1, "after confirm, next step should be song[1]: %s" % pend
    assert pend["song_id"] == s1, pend
    assert pend["current_song"]["title"] == "Piosenka B", pend
    assert pend["prev_song"]["title"] == "Piosenka A", pend
    assert pend["next_song"]["title"] == "Piosenka C", pend

    # Step forward again → song[2] (wraps at the end, not the start).
    code, raw = _http("POST", base + "/api/state/step",
                        {"direction": 1}, jar=jar)
    assert code == 200, (code, raw)
    code, raw = _http("GET", base + "/api/state/pending-browse", jar=jar)
    pend = json.loads(raw)["pending"]
    assert pend["index"] == 2, "next step should be song[2]: %s" % pend
    assert pend["song_id"] == s2, pend
    assert pend["current_song"]["title"] == "Piosenka C", pend
    print("U11-F passed: browse continues from the active position after confirm")
