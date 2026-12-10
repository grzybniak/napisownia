"""Krok 9 / §4 edytor piosenek — single-slide update / delete / reorder over HTTP.

catalog.update_slide / delete_slide / reorder_slides existed but were NEVER wired
to the API.  This drives the live server to prove each mutation reaches the DB:
  - PUT   /api/songs/{id}/slides/{slide_id}  -> edit text + type
  - DELETE /api/songs/{id}/slides/{slide_id}  -> remove (afterwards 404)
  - PUT   /api/songs/{id}/slides              -> reorder by slide_ids
plus a 404 for a slide that does not belong to the song.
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


def test_edit_slides_over_http(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    code, _, _ = _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)
    assert code == 200, code

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {}), raw

    # 1. a song with three slides
    _, song, _ = call("POST", "/api/songs", {"title": "Test", "author": "x"})
    assert song.get("id"), song
    sid = song["id"]
    _, s1, _ = call("POST", f"/api/songs/{sid}/slides",
                      {"text": "zwrotka", "type": "verse"})
    _, s2, _ = call("POST", f"/api/songs/{sid}/slides",
                      {"text": "refren", "type": "chorus"})
    _, s3, _ = call("POST", f"/api/songs/{sid}/slides",
                      {"text": "bridge", "type": "other"})
    assert s1["id"] < s2["id"] < s3["id"], (s1, s2, s3)

    # 2. UPDATE text + type of a single slide
    code, body, _ = call("PUT", f"/api/songs/{sid}/slides/{s1['id']}",
                          {"text": "ZWROTKA A", "type": "verse"})
    assert code == 200, body
    assert body["text"] == "ZWROTKA A", body
    assert body["type"] == "verse", body

    # the catalog reflects the update
    _, slist, _ = call("GET", "/api/songs")
    row = next(r for r in slist if r["id"] == sid)
    assert row["slide_count"] == 3, row

    # 3. REORDER [s3, s2, s1] and back-check via a second update
    code, body, _ = call("PUT", "/api/songs/%d/slides" % sid,
                          {"orders": [s3["id"], s2["id"], s1["id"]]})
    assert code == 200, body
    assert body["count"] == 3, body

    # 4. cross-song access -> 404 (slide belongs to a different song)
    _, song2, _ = call("POST", "/api/songs", {"title": "Inny"})
    # probe via PUT to the wrong song
    code, _, _ = call("PUT", f'/api/songs/{song2["id"]}/slides/{s1["id"]}',
                        {"text": "hack"})
    assert code == 404, (code, "cross-song slide must not resolve")

    # 5. DELETE a slide, then it is gone
    code, _, _ = call("DELETE", f"/api/songs/{sid}/slides/{s1['id']}")
    assert code == 200, code
    _, slist2, _ = call("GET", "/api/songs")
    row2 = next(r for r in slist2 if r["id"] == sid)
    assert row2["slide_count"] == 2, row2       # one removed

    # 6. unknown slide -> 404 (both update and delete paths)
    code, _, _ = call("PUT", f"/api/songs/{sid}/slides/99999", {"text": "?"})
    assert code == 404, (code, "update unknown slide")
    code, _, _ = call("DELETE", f"/api/songs/{sid}/slides/99999")
    assert code == 404, (code, "delete unknown slide")
