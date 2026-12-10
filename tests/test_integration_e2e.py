"""Krok 7 — integracyjny test E2E na realnym serwerze.

Pełny przepływ przez REST + WebSocket, na realnym uvicorn + realnym
ws-clientach, z izolowanym sqlite (fixture `live_server`/`Settings`):

  piosenka → 2 slajdy → wydarzenie → piosenka do wydarzenia
    → /api/state/select (cookie-auth) → /api/state/next
    → oba klienty (/ws/display I /ws/reader) pokazują TEN SAM slajd.

To jest dowód, że REST-mutacje prezentacji faktycznie dotrą do każdego
żywego widoku bez odświeżania — bez zmyślonego „działa".
"""
from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.request

from websockets.sync.client import connect as ws_connect

JSON = {"content-type": "application/json"}


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=JSON, method=method)
    op = (urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
          if jar is not None else urllib.request)
    try:
        resp = op.open(req, timeout=5)
        return resp.getcode(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode() or "")


def call_for(port):
    """Return a `call(method, path, payload)` bound to a logged-in cookie jar."""
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    code, _ = _http("POST", base + "/api/auth/login", {"password": "admin"}, jar)
    assert code == 200, "login failed: %s" % code

    def call(method, path, payload=None):
        code, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})
    return call


def wait_msg(ws, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ws.recv(timeout=max(0.02, deadline - time.time()))
        return json.loads(raw)
    raise AssertionError("no WS message within %ss" % timeout)


def test_full_flow_reaches_display_and_reader(live_server):
    _, port = live_server
    call = call_for(port)

    # 1) piosenka
    code, song = call("POST", "/api/songs", {"title": "Droga", "author": "test"})
    assert code == 200 and song.get("id"), (code, song)
    sid = song["id"]

    # 2) dwa slajdy (next() potrzebuje czegoś, na co przeskoczy)
    code, _ = call("POST", "/api/songs/%d/slides" % sid,
                      {"text": "zwrotka", "type": "verse"})
    assert code == 200, code
    code, _ = call("POST", "/api/songs/%d/slides" % sid,
                      {"text": "refren", "type": "chorus"})
    assert code == 200, code

    # 3) wydarzenie + piosenka do wydarzenia
    code, ev = call("POST", "/api/events", {"name": "Msza"})
    assert code == 200 and ev.get("id"), (code, ev)
    code, link = call("POST", "/api/events/%d/songs" % ev["id"],
                        {"song_id": sid})
    assert code == 200, (code, link)

    # 4) dwaj równolegli, publiczni klienci — każdy własny socket
    u_display = "ws://127.0.0.1:%d/ws/display" % port
    u_reader = "ws://127.0.0.1:%d/ws/reader" % port

    with ws_connect(u_display, open_timeout=5) as d, \
         ws_connect(u_reader, open_timeout=5) as r:
        # 4a) oba startują od pustego snapshotu (brak aktywnej piosenki)
        for _ws in (d, r):
            s = wait_msg(_ws)
            assert s["type"] == "state_snapshot", s["type"]
            assert s["payload"].get("current_slide") is None, s["payload"]
            assert s["payload"].get("event_id") is None, s["payload"]

        # 5) select przez REST: song + event → granularne `song_changed`
        code, st = call("POST", "/api/state/select",
                        {"song_id": sid, "event_id": ev["id"]})
        assert code == 200, code
        assert st["event_id"] == ev["id"], st

        for _ws in (d, r):
            m = wait_msg(_ws)
            assert m["type"] == "song_changed", m["type"]
            assert m["payload"]["event_id"] == ev["id"], m["payload"]
            assert m["payload"]["song_id"] == sid, m["payload"]
            assert m["payload"]["slide_index"] == 0, m["payload"]
            assert m["payload"]["current_slide"]["text"] == "zwrotka", \
                m["payload"]

        # 6) next przez REST → granularne `slide_changed` na obu widokach
        code, st2 = call("POST", "/api/state/next", {})
        assert code == 200, code
        assert st2["slide_index"] == 1, st2

        for _ws in (d, r):
            m = wait_msg(_ws)
            assert m["type"] == "slide_changed", m["type"]
            assert m["payload"]["slide_index"] == 1, m["payload"]
            assert m["payload"]["current_slide"]["text"] == "refren", \
                m["payload"]

        # 7) prev → z powrotem na zwrotkę (oba widoki)
        code, st3 = call("POST", "/api/state/prev", {})
        assert code == 200, code
        assert st3["slide_index"] == 0, st3

        for _ws in (d, r):
            m = wait_msg(_ws)
            assert m["type"] == "slide_changed", m["type"]
            assert m["payload"]["slide_index"] == 0, m["payload"]
            assert m["payload"]["current_slide"]["text"] == "zwrotka", \
                m["payload"]
