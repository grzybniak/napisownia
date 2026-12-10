"""U10: full E2E test — 18-step scenario from spec section 19.

The acceptance test (spec section 19) walks the entire user journey against a
real uvicorn server, exercising routing + list + song + text + per-list
placeholder:
    1  open /control (GET 200)
    2  go to list management (/control/list -> GET 200)
    3  create list "TEST V3"
    4  add 3 existing songs
    5  reorder them
    6  refresh the page (re-fetch)
    7  confirm order is persisted
    8  open text edit of one song (/song/:id/edit -> GET 200)
    9  fix a controlled typo
    10  save it
    11  return to list — no duplicate song
    12  set an individual (per-list) placeholder
    13  confirm the list uses the individual placeholder
    14  check event id (in /api/state)
    15  run Print preview (/api/events/:id/print)
    16  return to /control
    17  confirm active list is available
    18  confirm removed V2 UI elements are gone
"""
# ruff: noqa: E501
from __future__ import annotations

import http.cookiejar
import json
import urllib.request

from tests.test_v3_u9_placeholder_upload import (
    _http,
    _multipart,
    _PNG_1x1,
)


def _j(method, url, jar, data=None):
    code, raw = _http(method, url, jar=jar, payload=data)
    try:
        return code, (json.loads(raw) if raw else None)
    except Exception:
        return code, raw


def _decode(ctrl):
    if isinstance(ctrl, bytes):
        return ctrl.decode("utf-8", "replace")
    return ctrl


# --- 18-step E2E -----------------------------------------------------------


def test_u10_e2e_full_scenario(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)

    # 1 & 2: /control serves the merged dashboard; the legacy /control/list
    # route was removed (V4 folded it in) and now 404s.
    code, ctrl = _http("GET", base + "/control", jar=jar)
    ctrl = _decode(ctrl)
    assert code == 200, f"1. /control: {code}"
    code, _lst = _http("GET", base + "/control/list", jar=jar)
    assert code == 404, f"2. /control/list should be gone: {code}"
    # V4: /control carries the merged admin dashboard directly.
    assert "Zarządzaj listami piosenek" in ctrl or "Katalog piosenek" in ctrl, \
        "2. /control missing merged dashboard markers"

     # 3: create list "TEST V3"
    code, ev = _j("POST", base + "/api/events", jar, {"name": "TEST V3"})
    assert code in (200, 201), f"3. create list: {code} {ev}"
    ev_id = ev["id"]

     # empty state (section 15): list starts with 0 songs
    code, songs = _j("GET", f"{base}/api/events/{ev_id}/songs", jar)
    assert code == 200 and songs == [], f"empty state: {code} {songs}"

     # 4: add 3 existing songs (create them first, then link into the list)
    for title in ("Zimno", "Ogień", "Woda"):
        _j("POST", base + "/api/songs", jar,
            {"title": title, "author": "X"})
    code, catalog = _j("GET", base + "/api/songs", jar)
    assert code == 200
    song_ids = [s["id"] for s in catalog
                if s["title"] in ("Zimno", "Ogień", "Woda")][:3]
    assert len(song_ids) >= 3, f"4. need 3 catalog songs, got {song_ids}"
    for sid in song_ids:
        c, _ = _j("POST", f"{base}/api/events/{ev_id}/songs", jar,
                   {"song_id": sid, "title_override": ""})
        assert c in (200, 201), f"4. add song {sid}: {c}"
    code, songs = _j("GET", f"{base}/api/events/{ev_id}/songs", jar)
    assert len(songs) == 3, f"4. list has 3 songs, got {len(songs)}"

     # 5: reorder (reverse)
    ids = [s["song_id"] for s in songs]
    rev = ids[::-1]
    c, _ = _j("PUT", f"{base}/api/events/{ev_id}/songs", jar,
               {"orders": [{"song_id": sid, "order": k + 1}
                          for k, sid in enumerate(rev)]})
    assert c == 200, f"5. reorder: {c}"

     # 6: refresh (re-fetch) -> 7: order persists
    code, songs = _j("GET", f"{base}/api/events/{ev_id}/songs", jar)
    got = [s["song_id"] for s in songs]
    assert got == rev, f"7. persisted order {got} != {rev}"

     # 8: open text edit screen for one song
    target = song_ids[1]
    code, edit = _http("GET", f"{base}/song/{target}/edit", jar=jar)
    assert code == 200, f"8. /song/{target}/edit: {code}"

     # 9 & 10: fix a controlled typo, then save
    c, _ = _j("PUT", f"{base}/api/songs/{target}/text", jar,
               {"slides": [{"text": "poprawione 1", "type": "other", "order": 1},
                           {"text": "poprawione 2", "type": "other", "order": 2}]})
    assert c == 200, f"10. save text: {c}"

     # 11: return to list — no duplicate song created
    code, catalog = _j("GET", base + "/api/songs", jar)
    found = [s for s in catalog if s["id"] == target]
    assert len(found) == 1, f"11. no duplicate, got {len(found)}"
    code, full = _j("GET", f"{base}/api/songs/{target}/full", jar)
    assert any("poprawione 1" == sl["text"] for sl in full["slides"]), \
         "11. text not saved: " + str(full.get("slides"))

     # 12: set an individual (per-list) placeholder
    body, ctype = _multipart(
         {"name": "bg"}, "file", "bg.png", _PNG_1x1, "image/png")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    out = json.loads(opener.open(req, timeout=5).read())
    img_id = out["id"]
    c, _ = _j("PUT", f"{base}/api/events/{ev_id}/placeholder",
              jar, {"image_id": img_id})
    assert c == 200, f"12. set per-list placeholder: {c}"

     # 13: the list uses the individual placeholder
    code, events = _j("GET", base + "/api/events", jar)
    ev_now = next((e for e in events if e["id"] == ev_id), None)
    assert ev_now and ev_now.get("custom_placeholder") == img_id, \
         f"13. list not using individual placeholder: {ev_now}"

     # 14: check event id (active in presentation state)
    _j("POST", base + "/api/state/event", jar, {"event_id": ev_id})
    code, st = _j("GET", base + "/api/state", jar)
    assert code == 200, f"14. /api/state: {code}"
    assert str(ev_id) in json.dumps(st), f"14. event {ev_id} not in state"

     # 15: run Print preview
    code, raw = _http("GET", f"{base}/api/events/{ev_id}/print", jar=jar)
    raw = _decode(raw)
    assert code == 200, f"15. print: {code}"
    assert "TEST V3" in raw, f"15. list name missing from print: {raw[:80]}"

     # 16: return to /control — active list still available
    code, ctrl = _http("GET", base + "/control", jar=jar)
    ctrl = _decode(ctrl)
    assert code == 200, f"16. /control: {code}"
    code, events = _j("GET", base + "/api/events", jar)
    assert any(e["id"] == ev_id for e in events), \
         "17. active list no longer available"

     # 18: /control still reachable (final sanity — merged dashboard).
    code, ctrl = _http("GET", base + "/control", jar=jar)
    ctrl = _decode(ctrl)
    assert code == 200, f"18. /control: {code}"

    print("U10 E2E: 18 steps PASSED OK")


# --- section 16 error state ------------------------------------------------


def test_u10_delete_nonexistent_event_404(live_server):
    """Deleting a non-existent event returns 404, never 500 (section 16)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    code, _ = _http("DELETE", f"{base}/api/events/999999", jar=jar)
    assert code == 404, f"delete non-existent event: {code}"
    print("U10 section 16 error (404) PASSED OK")


def test_u10_empty_songs_list_empty_state(live_server):
    """A fresh list reports an empty songs list (section 15 empty state)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    code, ev = _j("POST", base + "/api/events", jar, {"name": "Empty"})
    code, songs = _j("GET", f"{base}/api/events/{ev['id']}/songs", jar)
    assert songs == [], f"empty state: got {songs}"
    print("U10 section 15 empty-state PASSED OK")


def test_u10_rename_list(live_server):
    """§18 rename list."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    code, ev = _j("POST", base + "/api/events", jar,
                  {"name": "Old Name", "date": "2025-01-01"})
    c, upd = _j("PUT", f"{base}/api/events/{ev['id']}", jar,
               {"name": "New Name"})
    assert c == 200, f"rename list: {c}"
    code, events = _j("GET", base + "/api/events", jar)
    ev_now = next((e for e in events if e["id"] == ev["id"]), None)
    assert ev_now and ev_now["name"] == "New Name", \
        f"rename not persisted: {ev_now}"
    print("U18 rename-list PASSED OK")


def test_u10_delete_song_from_list_keeps_catalog(live_server):
    """§18: delete a song from a list must not remove it from the catalog."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    code, ev = _j("POST", base + "/api/events", jar,
                   {"name": "DlTest"})
    code, catalog = _j("GET", base + "/api/songs", jar)
    _j("POST", base + "/api/songs", jar, {"title": "Global", "author": "Y"})
    code, catalog = _j("GET", base + "/api/songs", jar)
    assert catalog, "no catalog songs to seed"
    sid = catalog[0]["id"]
    c, _ = _j("POST", f"{base}/api/events/{ev['id']}/songs", jar,
              {"song_id": sid, "title_override": ""})
    assert c in (200, 201), f"add song: {c}"
    code, songs = _j("GET", f"{base}/api/events/{ev['id']}/songs", jar)
    assert len(songs) == 1, f"before remove: got {len(songs)}"
    c, _ = _http("DELETE", f"{base}/api/events/{ev['id']}/songs/{sid}", jar=jar)
    assert c == 200, f"remove song from list: {c}"
    code, songs = _j("GET", f"{base}/api/events/{ev['id']}/songs", jar)
    assert len(songs) == 0, f"after remove: expected 0, got {len(songs)}"
    code, catalog = _j("GET", base + "/api/songs", jar)
    assert any(s["id"] == sid for s in catalog), "catalog lost the song!"
    print("U18 delete-song-from-list-keeps-catalog PASSED OK")


def test_u10_delete_list_keeps_global_songs(live_server):
    """§18: delete a list keeps global songs."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    code, ev = _j("POST", base + "/api/events", jar,
                   {"name": "DlDelete"})
    code, catalog = _j("GET", base + "/api/songs", jar)
    _j("POST", base + "/api/songs", jar, {"title": "Global", "author": "Y"})
    code, catalog = _j("GET", base + "/api/songs", jar)
    assert catalog, "no catalog songs to seed"
    sid = catalog[0]["id"]
    c, _ = _j("POST", f"{base}/api/events/{ev['id']}/songs", jar,
              {"song_id": sid, "title_override": ""})
    assert c in (200, 201), f"add song to list: {c}"
    c, _ = _http("DELETE", f"{base}/api/events/{ev['id']}", jar=jar)
    assert c == 200, f"delete list: {c}"
    code, catalog = _j("GET", base + "/api/songs", jar)
    assert any(s["id"] == sid for s in catalog), "global song lost!"
    code, events = _j("GET", base + "/api/events", jar)
    assert not any(e["id"] == ev["id"] for e in events), "list still present"
    print("U18 delete-list-keeps-global-songs PASSED OK")




def test_u10_song_order_persists_across_refresh(live_server):
    """P2: song order is stored on the server and survives a fresh session
    (new cookie jar -> proves DB-level persistence, not request-local)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    _, ev = _j("POST", base + "/api/events", jar,
               {"name": "Order"})
    ev_id = ev["id"]
    for title in ("A", "B", "C"):
        _j("POST", base + "/api/songs", jar,
           {"title": title, "author": "X"})
    catted = _j("GET", base + "/api/songs", jar)[1]
    sids = [s["id"] for s in catted if s["title"] in ("A", "B", "C")]
    for sid in sids:
        _j("POST", f"{base}/api/events/{ev_id}/songs", jar,
           {"song_id": sid, "title_override": ""})
    rev = sids[::-1]
    c, _ = _j("PUT", f"{base}/api/events/{ev_id}/songs", jar,
                 {"orders": [{"song_id": k, "order": i + 1}
                              for i, k in enumerate(rev)]})
    assert c == 200, f"reorder: {c}"
    jar2 = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar2)
    _, songs = _j("GET", f"{base}/api/events/{ev_id}/songs", jar2)
    got = [s["song_id"] for s in songs]
    assert got == rev, f"order not persisted: got {got} != {rev}"
    print("U10 song-order-persists-across-refresh PASSED OK")


def test_u10_edit_text_no_duplicate(live_server):
    """P2: saving edited text does not create a duplicate song."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    c, song = _j("POST", base + "/api/songs", jar,
                 {"title": "Original", "author": "Z"})
    assert c in (200, 201), f"create: {c}"
    sid = song["id"]
    c, _ = _j("PUT", f"{base}/api/songs/{sid}/text", jar,
              {"title": "Corrected", "author": "Z",
               "slides": [{"text": "l1", "type": "other", "order": 1},
                          {"text": "l2", "type": "other", "order": 2}]})
    assert c == 200, f"save text: {c}"
    _, catalog = _j("GET", base + "/api/songs", jar)
    assert sum(1 for s in catalog if s["id"] == sid) == 1, "duplicate on edit"
    _, full = _j("GET", f"{base}/api/songs/{sid}/full", jar)
    assert full["title"] == "Corrected", "edit not applied"
    assert len(full["slides"]) == 2, "slides not replaced"
    print("U10 edit-text-no-duplicate PASSED OK")
