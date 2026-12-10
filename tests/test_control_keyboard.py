"""G4.2 / G6.3 - keyboard shortcuts on the /control operator panel (§8/§10/§6).

Like G4.1 but on the operator side: /control embeds the same keydown map as
/display (arrow-left=prev, arrow-right=next, B/Space=cover, Home=first,
End=last, Enter=confirm, Esc=cancel). Navigation is keyboard-only now — the
old #nav button bar was removed, so the keydown handler is the sole driver.
Every action routes to a CONTROL-gated REST endpoint,
so a key press only mutates shared presentation state after a successful login
(same-origin np_session cookie); a guest gets 401 silently. This module:
     1. greps the rendered /control HTML for the keydown handler, KEYMAP, and
        the first/last/confirm/cancel URLs (guards the wiring), and
     2. exercises those gated actions over real uvicorn: 401 without login, correct
        behaviour once logged in.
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


def _call(port, jar, path, payload=None, method="POST", login_first=False):
    base = f"http://127.0.0.1:{port}"
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(
        base + path, data=data,
        headers={"content-type": "application/json"}, method=method)
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        resp = opener.open(req, timeout=5)
        raw = resp.read().decode()
        return resp.getcode(), (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, (json.loads(raw) if raw else {})


def test_control_html_carries_keyboard_map(live_server):
    """The panel HTML carries the keydown handler, KEYMAP, and the gated action
    URLs. (The old #nav button bar was removed in favor of keyboard-only
    navigation, so there is no data-act bar to assert on.)"""
    _, port = live_server
    code, _, body = _http("GET", f"http://127.0.0.1:{port}/control")
    assert code == 200
    assert 'addEventListener("keydown"' in body
    assert "KEYMAP" in body
    # §8/§10 keys the task requires
    for key in ("ArrowLeft", "ArrowRight", "Home", "End", "b", "Enter", "Escape"):
        assert key in body, f"missing key {key!r} in KEYMAP"
    # the gated actions the bar + keys route to
    for url in ("/api/state/next", "/api/state/prev",
                "/api/state/first", "/api/state/last",
                "/api/state/confirm", "/api/state/cancel", "/api/state/cover"):
        assert url in body, f"missing gated URL {url}"
    # the nav container remains (now keyboard-only, no data-act button bar)
    assert 'id="nav"' in body


def test_control_actions_are_gated_then_work(live_server):
    """first/last/cover/confirm/cancel are 401 for a guest and correct once the
    operator is logged in (real uvicorn transport)."""
    _, port = live_server

    jar = http.cookiejar.CookieJar()

    # 1) gated: every control mutation 401s without the session cookie
    for ep in ("/api/state/first", "/api/state/last", "/api/state/cover",
               "/api/state/confirm", "/api/state/cancel"):
        code, _ = _call(port, jar, ep, None)
        assert code == 401, f"{ep} should be 401 without login, got {code}"

    # 2) login with the operator session cookie
    code, _ = _call(port, jar, "/api/auth/login", {"password": "admin"})
    assert code == 200

    # 3) build a 2-slide song
    code, song = _call(port, jar, "/api/songs", {"title": "Chwała", "author": "Z"})
    assert code == 200, song
    song_id = song["id"]
    for text, s_type in (("zwrotka", "verse"), ("refren", "chorus")):
        code, _ = _call(port, jar, f"/api/songs/{song_id}/slides",
                        {"text": text, "type": s_type})
        assert code == 200

    # start at slide 0 by selecting the song
    code, st = _call(port, jar, "/api/state/select", {"song_id": song_id})
    assert code == 200
    assert st["slide_index"] == 0
    assert st["current_slide"]["text"] == "zwrotka", st

    # End should be the last slide, Home the first — verify both jump helpers
    _, _ = _call(port, jar, "/api/state/next")           # -> slide 1
    code, st = _call(port, jar, "/api/state/first")       # Home
    assert code == 200
    assert st["slide_index"] == 0, st

    code, st = _call(port, jar, "/api/state/last")        # End -> last slide
    assert code == 200
    assert st["slide_index"] == 1, st  # two slides total

    # cover toggle + idempotent confirm/cancel don't raise on a logged-in session
    for ep in ("/api/state/cover", "/api/state/confirm", "/api/state/cancel"):
        code, _ = _call(port, jar, ep)
        assert code == 200, f"{ep} failed after login: {code}"
