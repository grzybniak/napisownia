"""G5.1 (V2) - slide-length warning over the /control panel + REST (§6/§9).

`Settings.max_slide_warning_chars` (default 220) already existed but was never
consumed.  This module makes it real:

 1. /control renders a small "check a song" form (#checkwrap / #checkbtn)
     wired to a public REST endpoint /api/songs/{id}/check;
 2. the endpoint reports, per slide, whether its text exceeds the threshold
     (ok + too_long flags + threshold), with a `max_chars` override;
 3. 404 for an unknown song.

Real transport: the `live_server` fixture boots an isolated uvicorn + sqlite.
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


def _call(port, jar, path, payload=None, method="POST"):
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


def _mk_song_with_slides(port, jar, title, slides):
    code, song = _call(port, jar, "/api/songs",
                        {"title": title, "author": "T"})
    assert code == 200, song
    for text, s_type in slides:
        code, _ = _call(port, jar, f"/api/songs/{song['id']}/slides",
                         {"text": text, "type": s_type})
        assert code == 200, (code, text)
    return song["id"]




def test_check_reports_oversized_slides(live_server):
    """A short-only song is ok; a song with a 300-char slide is flagged; the
    `max_chars` override narrows the set; unknown song -> 404.  Real uvicorn."""
    _, port = live_server
    jar = http.cookiejar.CookieJar()
    code, _ = _call(port, jar, "/api/auth/login", {"password": "admin"})
    assert code == 200

    # 1) short-only song -> ok=true, nothing too long
    sid_ok = _mk_song_with_slides(port, jar, "Krótka",
                                   [("Aaa", "verse"), ("Bbb", "chorus")])
    code, rep = _call(port, jar, f"/api/songs/{sid_ok}/check",
                       None, method="GET")
    assert code == 200, code
    assert rep["ok"] is True, rep
    assert rep["too_long_count"] == 0, rep
    assert rep["threshold"] == 220, rep        # Settings.max_slide_warning_chars
    assert rep["count"] == 2, rep

    # 2) one slide over 220 chars -> flagged
    long = "a" * 300
    sid_long = _mk_song_with_slides(port, jar, "Długa",
                                     [(long, "verse"), ("krótki", "chorus")])
    code, rep = _call(port, jar, f"/api/songs/{sid_long}/check",
                       None, method="GET")
    assert code == 200, code
    assert rep["ok"] is False, rep
    assert rep["too_long_count"] == 1, rep
    # exactly the oversized slide is flagged, with its length
    assert len(rep["too_long"]) == 1, rep
    bad = rep["too_long"][0]
    assert bad["length"] == 300, bad
    assert bad["too_long"] is True, bad

    # 3) override narrows the threshold: with 5 chars, the 300-char slide
    #    AND the 6-char 'krótki' slide are BOTH over 5
    code, rep2 = _call(port, jar,
                        f"/api/songs/{sid_long}/check?max_chars=5",
                        None, method="GET")
    assert code == 200, code
    assert rep2["threshold"] == 5, rep2
    assert rep2["too_long_count"] == 2, rep2

    # 4) unknown song -> 404
    code, rep3 = _call(port, jar, "/api/songs/99999/check",
                        None, method="GET")
    assert code == 404, code
