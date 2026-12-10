from __future__ import annotations

"""G1.3: full song CRUD over HTTP + slide cascade.

The PUT/DELETE /api/songs/{id} routes already existed (control.py) but had no
test.  This exercises the whole stack — login cookie -> create -> update ->
delete -> 404 after — and asserts that deleting a song cascades to its slides.
"""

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


def test_song_crud_lifecycle_and_slide_cascade(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    # 1) login so the gated writes are allowed
    code, _ = call("POST", "/api/auth/login", {"password": "admin"})
    assert code == 200, code

    # 2) create a song
    code, song = call("POST", "/api/songs",
                      {"title": "Start", "author": "X", "tags": ["a", "b"]})
    assert code == 200 and song.get("id"), (code, song)
    song_id = song["id"]

    # 3) add two slides so we can prove the cascade later
    code, _ = call("POST", "/api/songs/%d/slides" % song_id,
                   {"text": "zwrotka", "type": "verse"})
    assert code == 200, code
    code, _ = call("POST", "/api/songs/%d/slides" % song_id,
                   {"text": "refren", "type": "chorus"})
    assert code == 200, code
    code, slists = call("GET", "/api/songs")
    target = [r for r in slists if r["id"] == song_id]
    assert target and target[0]["slide_count"] == 2, slists

    # 4) update the song (title/author/tags) -> reflected in the listing
    code, upd = call("PUT", "/api/songs/%d" % song_id,
                     {"title": "Poedycja", "author": "Y", "tags": ["c"]})
    assert code == 200 and upd.get("title") == "Poedycja", (code, upd)
    code, slists = call("GET", "/api/songs")
    target = [r for r in slists if r["id"] == song_id]
    assert target, slists
    assert target[0]["slide_count"] == 2, target  # update must not touch slides

    # 5) delete the song -> ok, then 404 and gone from the listing
    code, body = call("DELETE", "/api/songs/%d" % song_id)
    assert code == 200 and body.get("ok") is True, (code, body)
    code, _ = call("PUT", "/api/songs/%d" % song_id, {"title": "z"})
    assert code == 404, f"update of deleted song returned {code}"
    code, _ = call("DELETE", "/api/songs/%d" % song_id)
    assert code == 404, f"delete of deleted song returned {code}"
    code, slists = call("GET", "/api/songs")
    assert all(r["id"] != song_id for r in slists), slists

    # 6) slides cascaded away with the song (verified at the DB level through
    #    the same sessionmaker the app uses — no raw SQL outside the ORM)
    from napisownia.core.db import SlideTable
    with app.state.sessionmaker() as s:
        remaining = s.query(SlideTable).filter_by(song_id=song_id).all()
    assert remaining == [], "slides were not cascaded when the song was deleted"
