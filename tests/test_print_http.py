"""DoD #16 — event print list over the HTTP API.

Full REST flow through the live server: log in, create a song with slides,
create an event, hang the song on it, then GET /api/events/{id}/print and
verify the paper-oriented text.  Also covers 404 for an unknown event.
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


def test_print_list_reflects_event_and_slides(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    code, _, _ = _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)
    assert code == 200, code

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {}), raw

    # 1. song + two slides
    code, song, _ = call("POST", "/api/songs", {"title": "Kolosy", "author": "test"})
    assert code == 200 and song.get("id"), (code, song)
    assert call("POST", "/api/songs/%d/slides" % song["id"],
                  {"text": "zwrotka", "type": "verse"})[0] == 200
    assert call("POST", "/api/songs/%d/slides" % song["id"],
                  {"text": "refren", "type": "chorus"})[0] == 200

    # 2. event, hang the song on it
    code, ev, _ = call("POST", "/api/events",
                         {"name": "Eucharystia", "date": "2026-09-17"})
    assert code == 200 and ev.get("id"), (code, ev)
    code, _, _ = call("POST", "/api/events/%d/songs" % ev["id"],
                       {"song_id": song["id"]})
    assert code == 200, code

     # 3. print list — plain text, fetched raw (not JSON-decoded)
    code, _, text = _http("GET", base + "/api/events/%d/print" % ev["id"], jar=jar)
    assert code == 200, code
    assert "EUCHARYSTIA" in text, text            # header, title-cased by printer
    assert "Data: 2026-09-17" in text, text
    assert "Kolosy" in text, text
    assert "zwrotka" in text, text                # a slide body rendered
    assert "refren" in text, text
    assert "Verse:" in text, text                 # verse marker
    assert "Chor:" in text, text                  # chorus marker

     # 4. unknown event -> 404
    code, _, _ = _http("GET", base + "/api/events/99999/print", jar=jar)
    assert code == 404, code
