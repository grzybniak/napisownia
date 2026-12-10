"""G5.2 (V2) - print/preview mode on `GET /api/events/{id}/print` (sec 9).

Default `text` format (DoD #16) stays untouched.  G5.2 adds `?format=html`
(a print-ready HTML doc with @page / @media print CSS) and a `#printwrap`
widget on /control that opens it in a new tab (Podglad / Drukuj / Skopiuj).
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
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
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


def _call(port, jar, path, payload=None):
    code, _hdr, raw = _http("POST", "http://127.0.0.1:%d%s" % (port, path), payload, jar)
    return code, (json.loads(raw) if raw else {})


def _build_event(port, jar, title="Test", author="A", slides=None, name="X", date="2026-09-18"):
    if slides is None:
        slides = [("tekst", "verse")]
    _, song = _call(port, jar, "/api/songs", {"title": title, "author": author})
    assert song.get("id"), (title, song)
    for text, stype in slides:
        _call(port, jar, "/api/songs/%d/slides" % song["id"], {"text": text, "type": stype})
    _, ev = _call(port, jar, "/api/events", {"name": name, "date": date})
    assert ev.get("id"), (name, ev)
    _call(port, jar, "/api/events/%d/songs" % ev["id"], {"song_id": song["id"]})
    return ev["id"]


def test_print_html_format(live_server):
    _, port = live_server
    jar = http.cookiejar.CookieJar()
    _call(port, jar, "/api/auth/login", {"password": "admin"})
    ev = _build_event(
        port,
        jar,
        title="Chwala Bogu",
        author="Janusz",
        slides=[("Baw chwalony", "verse"), ("Alleluja", "chorus")],
        name="Nabozenstwo",
    )
    code, hdr, body = _http("GET", "http://127.0.0.1:%d/api/events/%d/print?format=html" % (port, ev), jar=jar)
    assert code == 200, code
    assert "text/html" in hdr.get("content-type", ""), hdr
    assert "<!doctype html" in body, body
    assert "@media print" in body, body
    assert "@page" in body, body
    assert "Chwala Bogu" in body, body
    assert "Baw chwalony" in body, body
    assert "Refren" in body, body
    assert "&lt;" not in body, "unexpected HTML escaping"


def test_print_default_text_unaffected(live_server):
    _, port = live_server
    jar = http.cookiejar.CookieJar()
    _call(port, jar, "/api/auth/login", {"password": "admin"})
    ev = _build_event(port, jar, slides=[("tekst", "verse")], name="X")
    code, hdr, body = _http("GET", "http://127.0.0.1:%d/api/events/%d/print" % (port, ev), jar=jar)
    assert code == 200, code
    assert "text/plain" in hdr.get("content-type", ""), hdr
    assert "X" in body.upper(), body
    assert "tekst" in body, body
    assert "<html" not in body, body
    assert "<!doctype" not in body, body


def test_print_html_unknown_event_404(live_server):
    _, port = live_server
    code, _, _ = _http("GET", "http://127.0.0.1:%d/api/events/99999/print?format=html" % port)
    assert code == 404, code
