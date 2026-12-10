from __future__ import annotations

"""G2.4: CRUD of events over HTTP + cascade + 404s.

Exercises the new G2 routes against a live server:
  PUT /api/events/{id}              -> edit name/date/description (partial)
  DELETE /api/events/{id}           -> delete event AND its song-links (cascade)
  DELETE /api/events/{id}/songs/{song_id} -> remove one link, 404 when absent

All writes are gated: a wrong/absent cookie must yield 401, a present event with
the edit applied must be visible through the public GET /api/events.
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


def test_events_crud_lifecycle_and_cascade(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port

    # --- gated writes require the login cookie -----------------------------
    jar_denied = http.cookiejar.CookieJar()   # no login -> 401
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None, use_jar=True):
        j = jar if use_jar else jar_denied
        code, _hdr, raw = _http(method, base + path, payload, j)
        # most endpoints return JSON, but GET /events/{id}/print is plain
        # text — use call_raw() for that one.
        try:
            return code, (json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            return code, {}

    def call_raw(method, path, payload=None, use_jar=True):
         # plain-text endpoints (the print list): return the body untouched
        j = jar if use_jar else jar_denied
        code, _hdr, raw = _http(method, base + path, payload, j)
        return code, raw

    # 0) writes without login must be rejected
    code, _ = call("DELETE", "/api/events/999", use_jar=False)
    assert code == 401, f"ungated delete returned {code}"
    code, _ = call("PUT", "/api/events/999", {"name": "x"}, use_jar=False)
    assert code == 401, f"ungated update returned {code}"

    # 1) login
    code, _ = call("POST", "/api/auth/login", {"password": "admin"})
    assert code == 200, code

    # 2) make two songs
    code, song = call("POST", "/api/songs", {"title": "A", "author": "1"})
    assert code == 200, code
    a_id = song["id"]
    code, song = call("POST", "/api/songs", {"title": "B", "author": "2"})
    assert code == 200, code
    b_id = song["id"]

    # 3) make an event
    code, ev = call("POST", "/api/events",
                     {"name": "Msza", "date": "16.09", "description": ""})
    assert code == 200 and ev.get("id"), (code, ev)
    event_id = ev["id"]

    # 4) add two songs to the event
    for sid in (a_id, b_id):
        code, resp = call("POST", "/api/events/%d/songs" % event_id,
                           {"song_id": sid})
        assert code == 200, (code, resp)

    # 5) G2.1 — partial update: rename + date only, description untouched
    code, upd = call("PUT", "/api/events/%d" % event_id,
                       {"name": "Msza II", "date": "01.10"})
    assert code == 200
    assert upd.get("name") == "Msza II", upd
    assert upd.get("date") == "01.10", upd
    # reflected through the public listing
    code, listing = call("GET", "/api/events")
    target = [r for r in listing if r["id"] == event_id]
    assert target and target[0]["name"] == "Msza II", listing

    # update of a non-existent event -> 404
    code, _ = call("PUT", "/api/events/99999", {"name": "z"})
    assert code == 404, f"update of missing event returned {code}"

    # 6) G2.3 — remove song A from the event (B stays)
    code, resp = call("DELETE",
                       "/api/events/%d/songs/%d" % (event_id, a_id))
    assert code == 200 and resp.get("ok") is True, (code, resp)
    # removing a song that isn't in the event -> 404
    code, _ = call("DELETE",
                     "/api/events/%d/songs/%d" % (event_id, a_id))
    assert code == 404, f"second removal returned {code}"
    # the print/list view must now show only B
    code, body = call_raw("GET", "/api/events/%d/print" % event_id)
    assert code == 200, code
     # only B remains in the event's numbered list (A removed).  Note: the
     # upper-cased event title ("MSZA II") contains the letter 'A', so we must
     # inspect the numbered rows, not substring-scan the whole body.
    numbered = [ln for ln in body.splitlines()
                 if ln.strip()[:1].isdigit() and ". " in ln]
    assert len(numbered) == 1, numbered
    assert "B" in numbered[0] and "A" not in numbered[0], numbered

    # 7) G2.2 — delete the event; its links must cascade away
    code, resp = call("DELETE", "/api/events/%d" % event_id)
    assert code == 200 and resp.get("ok") is True, (code, resp)
    # gone from the listing
    code, listing = call("GET", "/api/events")
    assert all(r["id"] != event_id for r in listing), listing
    # delete of an already-deleted event -> 404
    code, _ = call("DELETE", "/api/events/%d" % event_id)
    assert code == 404, f"delete of missing event returned {code}"

    # 8) cascade verified at the ORM level: no event_songs rows remain
    from napisownia.core.db import EventSongTable
    with app.state.sessionmaker() as s:
        remaining = s.query(EventSongTable).filter_by(event_id=event_id).all()
    assert remaining == [], "event links were not cascaded on delete"
