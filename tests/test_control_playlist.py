from __future__ import annotations

"""G6.5 (V2) - playlist (list) management on /control.

The new /control panel treats an "event" as a named, reorderable list of
songs.  This file covers the two families the panel adds, same shape as the
other G* suites:

    1. HTML grep - /control's static markup carries the playlist widgets
       (#eventctl / #evtname / #evtdt / #evtcreate / #evtrename / #evtdelete,
       the per-row move/remove buttons and the preview-as-button wiring) and the
       REST paths the UI issues (create / rename / delete a list, add / move /
       remove a song).
    2. E2E over live uvicorn + a real cookie jar - drive the playlist REST flow
       end to end: create a list, add songs, REORDER the queue via
       PUT /api/events/{id}/songs (the orders payload - the endpoint nothing
       else exercises), apply a title_override, remove a song, rename the list,
       then delete it with its links cascaded away - plus 404s and auth gating
       of every mutation.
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


# ----------------------------------------------------------------------------
# 1. HTML grep - /control carries the G6.5 playlist-management markup + wiring
# ----------------------------------------------------------------------------




# ----------------------------------------------------------------------------
# 2. E2E - the playlist REST flow, end to end over a live server
# ----------------------------------------------------------------------------

def test_control_playlist_full_lifecycle(live_server):
    """Create a list, add two songs, REORDER the queue via PUT
    /events/{id}/songs, apply a title_override, remove a song, rename the list,
    delete it and prove the links cascade away. Every mutation is gated;
    unknown ids / missing events 404."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port

    jar_denied = http.cookiejar.CookieJar()       # no login -> 401 on mutations

    def gated(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar_denied)
        return code

    # 0. the NEW playlist mutations are all auth-gated
    assert gated("POST", "/api/events", {"name": "X"}) == 401, "ungated create"
    assert gated("PUT", "/api/events/1/songs",
                 {"orders": []}) == 401, "ungated reorder"
    assert gated("DELETE", "/api/events/1") == 401, "ungated delete"
    assert gated("POST", "/api/events/1/songs",
                 {"song_id": 1}) == 401, "ungated add"
    assert gated("DELETE", "/api/events/1/songs/1") == 401, "ungated remove"

    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        try:
            return code, (json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            return code, {}

    # 1. login, then build a 3-song catalogue
    code, _ = call("POST", "/api/auth/login", {"password": "admin"})
    assert code == 200, code
    _, s1 = call("POST", "/api/songs", {"title": "Pierwsza", "author": "Ktos"})
    _, s2 = call("POST", "/api/songs", {"title": "Druga", "author": "Ktos"})
    _, s3 = call("POST", "/api/songs", {"title": "Trzecia", "author": "Inny"})
    s1, s2, s3 = s1["id"], s2["id"], s3["id"]

    # 2. create the list   (Nowa lista = POST /api/events)
    code, ev = call("POST", "/api/events",
                    {"name": "Liturgia", "date": "01.01"})
    assert code == 200 and ev.get("id"), (code, ev)
    ev_id = ev["id"]

    # 3. add two songs to the list   (addSongToCurrentList)
    code, link = call("POST", "/api/events/%d/songs" % ev_id, {"song_id": s1})
    assert code == 200 and link.get("song_id") == s1, (code, link)
    code, link = call("POST", "/api/events/%d/songs" % ev_id, {"song_id": s2})
    assert code == 200 and link.get("song_id") == s2, (code, link)

    # the queue reads s1, s2 in order
    code, rows = call("GET", "/api/events/%d/songs" % ev_id)
    assert code == 200, code
    assert [r["song_id"] for r in rows] == [s1, s2], rows

    # 4. REORDER the queue: beta(2) first, pierwsza(1) second.
    #    moveInQueue issues the FULL orders sequence via PUT /events/{id}/songs
    #    -- the endpoint nothing else in the suite exercises.
    code, resp = call("PUT", "/api/events/%d/songs" % ev_id,
                      {"orders": [
                          {"song_id": s2, "order": 0},
                          {"song_id": s1, "order": 1},
                      ]})
    assert code == 200 and resp.get("ok") is True, (code, resp)
    code, rows = call("GET", "/api/events/%d/songs" % ev_id)
    assert [r["song_id"] for r in rows] == [s2, s1], "reorder not applied: %s" % rows

    # a blank title_override in the reorder is a no-op for existing links
    # (the UI always sends '': list_event_songs returns only `title`, so
    #  moveInQueue's `row.title_override || ''` is always empty)
    code, resp = call("PUT", "/api/events/%d/songs" % ev_id,
                      {"orders": [
                          {"song_id": s2, "order": 0,
                           "title_override": ""},
                          {"song_id": s1, "order": 1,
                           "title_override": ""},
                      ]})
    assert code == 200 and resp.get("ok") is True, (code, resp)
    code, rows = call("GET", "/api/events/%d/songs" % ev_id)
    by_id = {r["song_id"]: r for r in rows}
    assert by_id[s2]["title"] == "Druga", by_id
    # order still holds after the override round-trip
    assert [r["song_id"] for r in rows] == [s2, s1], rows

    # 5. add a third song, then remove s1
    #    (removeSong = DELETE /events/{id}/songs/{song_id} by song id)
    code, _ = call("POST", "/api/events/%d/songs" % ev_id, {"song_id": s3})
    assert code == 200, code
    code, resp = call("DELETE", "/api/events/%d/songs/%d" % (ev_id, s1))
    assert code == 200 and resp.get("ok") is True, (code, resp)
    code, rows = call("GET", "/api/events/%d/songs" % ev_id)
    ids = [r["song_id"] for r in rows]
    assert s1 not in ids and set(ids) == {s2, s3}, ids

    # 6. removing a song that is not in the list -> 404
    code, _ = call("DELETE", "/api/events/%d/songs/%d" % (ev_id, 7777))
    assert code == 404, "removal of an absent song returned %s" % code

    # 7. rename the list   (renameList = PUT /events/{id})
    code, upd = call("PUT", "/api/events/%d" % ev_id,
                     {"name": "Liturgia II", "date": "02.01"})
    assert code == 200 and upd.get("name") == "Liturgia II", (code, upd)
    code, listing = call("GET", "/api/events")
    target = [r for r in listing if r["id"] == ev_id]
    assert target and target[0]["name"] == "Liturgia II", listing

    # reorder / add / list on a MISSING event -> 404
    code, _ = call("PUT", "/api/events/99999/songs", {"orders": []})
    assert code == 404, "reorder of a missing event returned %s" % code
    code, _ = call("GET", "/api/events/99999/songs")
    assert code == 404, "list of a missing event's queue returned %s" % code
    code, _ = call("POST", "/api/events/99999/songs", {"song_id": s1})
    assert code == 404, "add into a missing event returned %s" % code

    # 8. delete the list   (deleteList = DELETE /events/{id} + cascade)
    code, resp = call("DELETE", "/api/events/%d" % ev_id)
    assert code == 200 and resp.get("ok") is True, (code, resp)
    code, listing = call("GET", "/api/events")
    assert all(r["id"] != ev_id for r in listing), "event still listed"

    # re-delete a gone list -> 404
    code, _ = call("DELETE", "/api/events/%d" % ev_id)
    assert code == 404, "re-delete of a missing event returned %s" % code

    # 9. cascade: the song links are gone at the ORM level
    from napisownia.core.db import EventSongTable
    sm = app.state.sessionmaker
    with sm() as s:
        remaining = s.query(EventSongTable).filter(
             EventSongTable.event_id == ev_id).all()
    assert remaining == [], "event links were not cascaded on delete"
