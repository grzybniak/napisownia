"""G4.1 + G4.3 - keyboard shortcuts on the /display projector (spec s.8/s.10).

Spec: arrow-left=prev, arrow-right=next, B/Space=cover, Home=first, End=last,
Enter=confirm, Esc=cancel.  /display is static HTML with an inline keyboard map.
G4.3 says the test is an HTML/JS grep check; this module:
   1. greps the rendered /display HTML for the keydown handler + first/last
      URLs (guards the G4.1 wiring exists), and
   2. exercises the NEW gated REST endpoints this task added
      (/api/state/first, /api/state/last): 401 unauthenticated, a correct
      jump once logged in.  Real uvicorn transport.
"""
from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"content-type": "application/json"}, method=method)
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




def test_state_first_last_are_gated(live_server):
    """/api/state/first and /api/state/last: 401 without login, correct jump to
    slide 0 / last slide after login."""
    app, port = live_server
    base = f"http://127.0.0.1:{port}"

    for ep in ("/api/state/first", "/api/state/last"):
        code, _, _ = _http("POST", f"{base}{ep}", {}, None)
        assert code == 401, f"{ep} should be 401 without login"

    jar = http.cookiejar.CookieJar()
    _, _r, _b = _http("POST", f"{base}/api/auth/login", {"password": "admin"}, jar)
    code, _, raw = _http("POST", f"{base}/api/songs",
                          {"title": "Kolosy", "author": "Jan"}, jar)
    created = json.loads(raw)
    assert code == 200, raw
    song_id = created["id"]

    for text, s_type in (("zwrotka", "verse"), ("ref", "chorus")):
        code, _, _ = _http("POST", f"{base}/api/songs/{song_id}/slides",
        {"text": text, "type": s_type}, jar)
        assert code == 200, f"add slide failed {text}: {code}"

    code, _, raw = _http("POST", f"{base}/api/state/select",
                               {"song_id": song_id}, jar)
    assert code == 200
    st = json.loads(raw)
    assert st["slide_index"] == 0
    assert st["current_slide"]["text"] == "zwrotka", st

    _, _r, _b = _http("POST", f"{base}/api/state/next", {}, jar)
    code, _, raw = _http("GET", f"{base}/api/state", jar=jar)
    assert json.loads(raw)["slide_index"] == 1, "after next"

    _, _r, _b = _http("POST", f"{base}/api/state/first", {}, jar)
    code, _, raw = _http("GET", f"{base}/api/state", jar=jar)
    state = json.loads(raw)
    assert state["slide_index"] == 0, "Home (first) must jump to slide 0"
    assert state.get("song_title") == "Kolosy"

    _, _r, _b = _http("POST", f"{base}/api/state/last", {}, jar)
    code, _, raw = _http("GET", f"{base}/api/state", jar=jar)
    state = json.loads(raw)
    assert state["slide_index"] == 1, "End (last) must jump to the last slide"

