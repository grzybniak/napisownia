from __future__ import annotations

"""V4 gap #1: a song that appears more than once in one playlist must be
operated on *per occurrence* (by position), not by song_id.  Before this fix
the reorder and the remove keyed on song_id, so:
  * a reorder rebuilt the sequence from song_id and collapsed a duplicate onto
    a single slot (only one link survived), and
  * a "remove this row" deleted whichever link happened to be first for that
    song_id — possibly the wrong copy.

These tests exercise the new position key (link_id == EventSong.id, surfaced
by GET /api/events/{id}/songs) end to end through the live HTTP layer."""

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


def test_duplicate_occurrence_keyed_by_link(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None, use_jar=True, raw=False):
        j = jar if use_jar else None
        code, _hdr, body = _http(method, base + path, payload, j)
        if raw:
            return code, body
        try:
            return code, (json.loads(body) if body else {})
        except json.JSONDecodeError:
            return code, {}

    # gated writes require the login cookie
    _, _ = call("POST", "/api/auth/login", {"password": "admin"}, use_jar=False)
    _, _ = call("POST", "/api/auth/login", {"password": "admin"})

    # one catalog song
    code, song = call("POST", "/api/songs", {"title": "Płonąca", "author": "x"})
    assert code == 200, code
    sid = song["id"]

    # the SAME song appears three times in one event (the bug condition)
    code, ev = call("POST", "/api/events", {"name": "Rozwinięcia"})
    assert code == 200 and ev.get("id"), (code, ev)
    eid = ev["id"]
    for _ in range(3):
        code, _ = call("POST", "/api/events/%d/songs" % eid, {"song_id": sid})
        assert code == 200, code

    # three distinct occurrences, each with its own link_id
    code, rows = call("GET", "/api/events/%d/songs" % eid)
    assert code == 200, code
    assert len(rows) == 3, rows
    link_ids = [r["link_id"] for r in rows]
    assert len(set(link_ids)) == 3, "link_id must be unique per occurrence"
    assert all(r["song_id"] == sid for r in rows), rows

    # --- reorder by link_id: swap occurrence 0 and 1 without collapsing.
    orders = []
    for k, r in enumerate(reversed(rows)):
        orders.append({"link_id": r["link_id"], "song_id": r["song_id"],
                        "order": k})
    code, _ = call("PUT", "/api/events/%d/songs" % eid, {"orders": orders})
    assert code == 200, code
    code, after = call("GET", "/api/events/%d/songs" % eid)
    assert len(after) == 3, "reorder collapsed a duplicate: %s" % after
     # the sequence flipped
    assert [r["link_id"] for r in after] == list(reversed(link_ids)), after

    # --- remove the FIRST remaining occurrence by position (pos endpoint)
    first = after[0]["link_id"]
    code, resp = call("DELETE",
         "/api/events/%d/songs/pos/%d" % (eid, first))
    assert code == 200 and resp.get("ok") is True, (code, resp)
    code, after2 = call("GET", "/api/events/%d/songs" % eid)
    assert len(after2) == 2, "removed wrong count: %s" % after2
    # the removed occurrence's link_id is gone, the others stay
    assert first not in [r["link_id"] for r in after2], after2
    assert set(r["link_id"] for r in after2) == \
        set(lid for lid in link_ids if lid != first), after2

    # a bogus position must 404 (not silently delete something else)
    code, _ = call("DELETE", "/api/events/%d/songs/pos/999999" % eid)
    assert code == 404, f"bogus position returned {code}"

    # the legacy by-song_id removal still works when only one copy remains
    # (here two remain, so this would delete the first matching copy — fine to
    # confirm the old path is unaffected, not its position semantics).
    remaining = after2[1] if len(after2) >= 2 else after2[0]
    code, resp = call("DELETE",
         "/api/events/%d/songs/%d" % (eid, remaining["song_id"]))
    assert code == 200, (code, resp)
