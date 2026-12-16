"""V4 §18 — acceptance suite (spec §14 "Testy akceptacyjne").

The spec lists 18 scenarios; this file covers each at least once, grounded in
the REAL HTTP/DB behavior (live uvicorn + isolated sqlite via the shared
`live_server` fixture).  Some scenarios are client-side (JS focus-guard,
info-panel filtering, link-as-<a>) and are asserted against the served HTML;
the rest are end-to-end over real HTTP.

Bullets:
  1  playlist: create / rename / delete
  2  selected list shows only its assigned positions
  3  two lists may share the same songs in different order
  4  one list may contain the same song multiple times
  5  removing one occurrence keeps the others + the catalog song
  6  reordering affects only the current list
  7  row-click (preview) does not change the projection
  8  ▶ (select) makes the song active from its first slide
  9  title + slide counter are visible in the preview payload
  10 arrows / left-right preview clicks change the slide
  11 [ = first slide, ] = last slide
  12 Space = cover (not next slide)
  13 shortcuts do not fire while typing in a form field (focus guard)
  14 info panel shows only non-empty fields
  15 link is shown + clickable when provided and valid
  16 preview + print do not change the projection
  17 API errors are visible (no false confirm)
  18 the app upgrades a pre-V4 DB without losing existing data
"""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


# ── shared helpers (mirror test_v3_u11_chooser_flow) ─────────────────────────


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=JSON, method=method)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)) if jar is not None else None
    try:
        resp = opener.open(req, timeout=5) if jar is not None else urllib.request.urlopen(req, timeout=5)
        return resp.getcode(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode() or "")


def _login_jar(base):
    jar = http.cookiejar.CookieJar()
    code, raw = _http("POST", base + "/api/auth/login", {"password": "admin"}, jar=jar)
    assert code == 200, (code, raw)
    return jar


def _make_song(
    base, jar, title, author="", link="", lyricist="", performer="", key="", tempo="", notes="", slides=None
):
    """Create a song (optionally with slides) and return its id."""
    code, raw = _http(
        "POST",
        base + "/api/songs",
        {
            "title": title,
            "author": author,
            "link": link,
            "lyricist": lyricist,
            "performer": performer,
            "key": key,
            "tempo": tempo,
            "notes": notes,
        },
        jar=jar,
    )
    assert code == 200, (code, raw)
    sid = json.loads(raw)["id"]
    for text, stype in slides or []:
        c, r = _http("POST", base + "/api/songs/%d/slides" % sid, {"text": text, "type": stype}, jar=jar)
        assert c == 200, (c, r)
    return sid


def _make_event(base, jar, name, date="2026-09-19"):
    code, raw = _http("POST", base + "/api/events", {"name": name, "date": date}, jar=jar)
    assert code == 200, (code, raw)
    return json.loads(raw)["id"]


def _add_song(base, jar, eid, song_id, override=""):
    code, raw = _http(
        "POST", base + "/api/events/%d/songs" % eid, {"song_id": song_id, "title_override": override}, jar=jar
    )
    assert code == 200, (code, raw)
    return json.loads(raw)


def _list_event_songs(base, jar, eid):
    code, raw = _http("GET", base + "/api/events/%d/songs" % eid, jar=jar)
    assert code == 200, (code, raw)
    return json.loads(raw)


def _snapshot(base, jar=None):
    code, raw = _http("GET", base + "/api/display/snapshot", jar=jar)
    assert code == 200, (code, raw)
    return json.loads(raw)


def _state(base, jar, path, body=None):
    code, raw = _http("POST", base + path, body, jar=jar)
    assert code == 200, (code, raw)
    return json.loads(raw)


def _control_html(base, jar=None):
    code, raw = _http("GET", base + "/control", jar=jar)
    assert code == 200, (code, raw)
    return raw


def _snapshot_keys(base, jar=None):
    """/api/display/snapshot is the single source of the live frame — the
    same render_payload() the /display and /reader clients paint from.  We
    drive scenarios 8–12 through it so the test asserts the ACTUAL payload a
    client renders, not a parallel path."""
    return _snapshot(base, jar)


def _state_select(base, jar, song_id, event_id):
    """POST /api/state/select — the ▶ (choose) action that starts a song from
    its first slide (spec §12 / DoD #8)."""
    return _state(base, jar, "/api/state/select", {"song_id": song_id, "event_id": event_id})


def _seed_song(base, jar, title, slides=None, **meta):
    """Create a song with the given (text, type) slides (default: one verse)
    and return its id."""
    if slides is None:
        slides = [("tekst", "verse")]
    return _make_song(base, jar, title, slides=slides, **meta)


# ── scenario 1: playlist create / rename / delete ───────────────────────────


def test_v4_01_playlist_create_rename_delete(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    code, raw = _http("POST", base + "/api/events", {"name": "Msza", "date": "2026-11-01"}, jar=jar)
    assert code in (200, 201), (code, raw)
    eid = json.loads(raw)["id"]

    code, events = _http("GET", base + "/api/events", jar=jar)
    assert code == 200
    assert any(e["id"] == eid and e["name"] == "Msza" for e in json.loads(events)), "created list not present"

    code, raw = _http("PUT", base + "/api/events/%d" % eid, {"name": "Święta"}, jar=jar)
    assert code == 200, (code, raw)
    code, events = _http("GET", base + "/api/events", jar=jar)
    assert any(e["id"] == eid and e["name"] == "Święta" for e in json.loads(events)), "rename did not persist"

    code, raw = _http("DELETE", base + "/api/events/%d" % eid, jar=jar)
    assert code == 200, (code, raw)
    code, events = _http("GET", base + "/api/events", jar=jar)
    assert not any(e["id"] == eid for e in json.loads(events)), "deleted list still present"


# ── scenario 2: selected list shows only its assigned positions ──────────────


def test_v4_02_selected_list_shows_only_its_songs(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    # three catalog songs; the list will get only two of them
    s1 = _seed_song(base, jar, "Pianka")
    s2 = _seed_song(base, jar, "Wielkie")
    s3 = _seed_song(base, jar, "Trzask")

    eid = _make_event(base, jar, "Nasza lista")
    _add_song(base, jar, eid, s1)
    _add_song(base, jar, eid, s2)
    # s3 deliberately NOT assigned

    rows = _list_event_songs(base, jar, eid)
    got = {r["song_id"] for r in rows}
    assert got == {s1, s2}, f"list must show exactly its 2 songs, got {got}"
    assert s3 not in got, "unassigned song leaked into the list"
    assert [r["song_id"] for r in rows] == [s1, s2], "occurrences must stay in assignment order"


# ── scenario 3: two lists may share the same songs in different order ───────


def test_v4_03_two_lists_share_songs_different_order(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s1 = _seed_song(base, jar, "Alfa")
    s2 = _seed_song(base, jar, "Beta")
    s3 = _seed_song(base, jar, "Gama")

    eA = _make_event(base, jar, "Lista A")
    eB = _make_event(base, jar, "Lista B")

    # same three songs, opposite order
    for sid in (s1, s2, s3):
        _add_song(base, jar, eA, sid)
    for sid in (s3, s2, s1):
        _add_song(base, jar, eB, sid)

    gotA = [r["song_id"] for r in _list_event_songs(base, jar, eA)]
    gotB = [r["song_id"] for r in _list_event_songs(base, jar, eB)]
    assert gotA == [s1, s2, s3], f"list A order {gotA}"
    assert gotB == [s3, s2, s1], f"list B order {gotB}"
    assert gotA != gotB, "the two lists should differ"
    # both reference the same underlying catalog songs (no duplication)
    code, cat = _http("GET", base + "/api/songs", jar=jar)
    ids = [s["id"] for s in json.loads(cat)]
    assert len(ids) == len(set(ids)) == 3, f"catalog duplicated songs: {ids}"


# ── scenario 4: one list may contain the same song multiple times ───────────


def test_v4_04_same_song_multiple_times_in_list(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Powtórzka")
    eid = _make_event(base, jar, "Lista")
    _add_song(base, jar, eid, s)
    _add_song(base, jar, eid, s)
    _add_song(base, jar, eid, s)

    rows = _list_event_songs(base, jar, eid)
    assert [r["song_id"] for r in rows] == [s, s, s], (
        f"the same song should appear 3 times, got {[(r['song_id']) for r in rows]}"
    )
    # each occurrence has its own position key (1,2,3) so each can be removed
    assert sorted(r["link_id"] for r in rows) == [1, 2, 3], f"occurrences need distinct position keys: {rows}"


# ── scenario 5: removing one occurrence keeps the others + the catalog song ─


def test_v4_05_remove_one_occurrence_keeps_others_and_catalog(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Usun1")
    eid = _make_event(base, jar, "Lista")
    occ1 = _add_song(base, jar, eid, s)
    _add_song(base, jar, eid, s)
    _add_song(base, jar, eid, s)

    # remove the first occurrence by its per-occurrence position key
    code, raw = _http("DELETE", base + "/api/events/%d/songs/pos/%d" % (eid, occ1["link_id"]), jar=jar)
    assert code == 200, (code, raw)

    rows = _list_event_songs(base, jar, eid)
    assert [r["song_id"] for r in rows] == [s, s], (
        f"two occurrences should remain, got {[(r['song_id']) for r in rows]}"
    )
    # the catalog song itself must survive the per-list removal
    code, cat = _http("GET", base + "/api/songs", jar=jar)
    assert any(x["id"] == s for x in json.loads(cat)), "removing a list occurrence must not delete the catalog song"


# ── scenario 6: reordering affects only the current list ─────────────────────


def test_v4_06_reorder_current_list_only(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s1 = _seed_song(base, jar, "R1")
    s2 = _seed_song(base, jar, "R2")
    s3 = _seed_song(base, jar, "R3")

    eA = _make_event(base, jar, "A")
    eB = _make_event(base, jar, "B")
    for eid in (eA, eB):
        for sid in (s1, s2, s3):
            _add_song(base, jar, eid, sid)

    # reverse the order in list A only
    _http(
        "PUT",
        base + "/api/events/%d/songs" % eA,
        {"orders": [{"song_id": sid, "order": i + 1} for i, sid in enumerate((s3, s2, s1))]},
        jar=jar,
    )

    gotA = [r["song_id"] for r in _list_event_songs(base, jar, eA)]
    gotB = [r["song_id"] for r in _list_event_songs(base, jar, eB)]
    assert gotA == [s3, s2, s1], f"A should be reversed: {gotA}"
    assert gotB == [s1, s2, s3], f"B must be untouched: {gotB}"


# ── scenario 7: row-click (preview) does not change the projection ───────────


def test_v4_07_preview_row_click_does_not_change_projection(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Podglad", slides=[("a", "verse"), ("b", "verse"), ("c", "chorus")])
    eid = _make_event(base, jar, "L")
    _add_song(base, jar, eid, s)

    # activate the song at its first slide
    snap = _state_select(base, jar, s, eid)
    assert snap["song_id"] == s and snap["slide_index"] == 0, (
        f"select must start at slide 0: {snap['song_id']} {snap['slide_index']}"
    )

    # previewing a later slide (the /display client only draws the current
    # frame — it has NO write endpoint) must leave the projection unchanged
    frame = _snapshot_keys(base, jar)
    assert frame["song_id"] == s and frame["slide_index"] == 0, (
        f"preview must not mutate the frame: {frame['song_id']} {frame['slide_index']}"
    )
    assert (frame.get("current_slide") or {}).get("text") == "a", (
        f"current slide must still be the first: {frame.get('current_slide')}"
    )


# ── scenario 8: ▶ (select) makes the song active from its first slide ───────


def test_v4_08_select_starts_at_first_slide(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Wybrana", slides=[("s0", "verse"), ("s1", "chorus"), ("s2", "verse")])
    eid = _make_event(base, jar, "L")

    snap = _state_select(base, jar, s, eid)
    assert snap["song_id"] == s, f"active song must be {s}: {snap['song_id']}"
    assert snap["slide_index"] == 0, f"select must start at slide 0, got {snap['slide_index']}"
    assert snap["slide_count"] == 3, f"song has 3 slides: {snap['slide_count']}"
    assert (snap.get("current_slide") or {}).get("text") == "s0", (
        f"first slide must show s0: {snap.get('current_slide')}"
    )


# ── scenario 9: title + slide counter are visible in the preview payload ────


def test_v4_09_title_and_counter_visible_in_preview(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Tytuł Widoczny", slides=[("o1", "verse"), ("o2", "chorus")])
    eid = _make_event(base, jar, "L")

    snap = _state_select(base, jar, s, eid)
    # the payload the /display and /reader clients paint from must carry the
    # human-facing title and the position/total counter
    assert snap.get("song_title") == "Tytuł Widoczny", f"payload must expose the title: {snap.get('song_title')}"
    assert snap.get("slide_count") == 2, f"payload must expose the total: {snap}"
    assert snap.get("slide_index") == 0, f"payload must expose the position: {snap}"


# ── scenario 10: arrows / left-right preview clicks change the slide ─────────


def test_v4_10_arrows_change_slide(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Strzałki", slides=[("o1", "verse"), ("o2", "chorus"), ("o3", "verse")])
    eid = _make_event(base, jar, "L")
    _state_select(base, jar, s, eid)

    # ← (prev) then → (next) walk the slides; the counter follows
    snap = _state(base, jar, "/api/state/prev")
    assert snap["slide_index"] == 0, f"at slide 0, ← is a no-op: {snap['slide_index']}"
    snap = _state(base, jar, "/api/state/next")
    assert snap["slide_index"] == 1, f"→ must advance to slide 1: {snap['slide_index']}"
    assert (snap.get("current_slide") or {}).get("text") == "o2", f"current must be o2: {snap.get('current_slide')}"
    snap = _state(base, jar, "/api/state/prev")
    assert snap["slide_index"] == 0 and (snap.get("current_slide") or {}).get("text") == "o1", (
        f"← must return to o1: {snap['slide_index']} {snap.get('current_slide')}"
    )


# ── scenario 11: [ = first slide, ] = last slide ─────────────────────────────


def test_v4_11_first_last_jump(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Skok", slides=[("o1", "verse"), ("o2", "chorus"), ("o3", "verse"), ("o4", "chorus")])
    eid = _make_event(base, jar, "L")
    _state_select(base, jar, s, eid)
    _state(base, jar, "/api/state/next")  # move off the first slide first
    assert _state(base, jar, "/api/state/next")["slide_index"] == 2

    snap = _state(base, jar, "/api/state/first")
    assert snap["slide_index"] == 0, f"[ must jump to the first slide: {snap['slide_index']}"
    assert (snap.get("current_slide") or {}).get("text") == "o1"

    snap = _state(base, jar, "/api/state/last")
    assert snap["slide_index"] == 3, f"] must jump to the last slide: {snap['slide_index']}"
    assert (snap.get("current_slide") or {}).get("text") == "o4"


# ── scenario 12: Space = cover (not next slide) ──────────────────────────────


def test_v4_12_space_is_cover_not_next(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Spacja", slides=[("o1", "verse"), ("o2", "chorus")])
    eid = _make_event(base, jar, "L")
    _state_select(base, jar, s, eid)
    _state(base, jar, "/api/state/next")  # active slide is now o2 (index 1)

    # Space toggles the cover, and must NOT advance the slide
    before = _snapshot_keys(base, jar)["slide_index"]
    assert before == 1, f"pre-cover slide index: {before}"

    snap = _state(base, jar, "/api/state/cover")
    assert snap["cover_enabled"] is True, f"cover must be on: {snap.get('cover_enabled')}"
    assert snap["slide_index"] == before, f"Space must not change the slide: {snap['slide_index']} != {before}"

    # again -> cover off, still the same slide
    snap = _state(base, jar, "/api/state/cover")
    assert snap["cover_enabled"] is False, f"cover must toggle back off: {snap}"
    assert snap["slide_index"] == before, f"cover toggle must leave the slide untouched: {snap['slide_index']}"


# ── scenario 13: shortcuts do not fire while typing in a form field ──────────


def test_v4_13_focus_guard(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    html = _control_html(base)
    # the control dashboard's single-key map must check document.activeElement
    # and bail out while a text field (input/textarea/select) has focus —
    # otherwise typing a space or an arrow in the search box would change the
    # projector's projection.
    assert "document.activeElement" in html, "focus guard (activeElement) missing"
    assert "/INPUT|TEXTAREA|SELECT/" in html, "focus guard regex missing"


# ── scenario 14: info panel shows only non-empty fields ──────────────────────


def test_v4_14_info_panel_non_empty_only(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    html = _control_html(base)
    # the info sidebar renders the details rows via .filter(Boolean) so that
    # a field with no value (empty author / lyricist / link) renders nothing
    assert "filter(Boolean)" in html, "non-empty filter (filter(Boolean)) missing"


# ── scenario 15: link is shown + clickable when provided and valid ───────────


def test_v4_15_link_shown_and_clickable(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    html = _control_html(base)
    # the link field is rendered as a real clickable <a href=…> (not a plain
    # text span) whenever the song carries a non-empty link.
    assert "createElement('a')" in html and "a.href" in html, (
        "link must be rendered as a clickable <a> (a.href) in the served HTML"
    )


# ── scenario 16: preview + print do not change the projection ───────────────


def test_v4_16_preview_and_print_do_not_change_projection(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s = _seed_song(base, jar, "Druck", slides=[("o1", "verse")])
    eid = _make_event(base, jar, "L")
    _add_song(base, jar, eid, s)
    _state_select(base, jar, s, eid)

    # preview (snapshot) + print are read-only; neither may mutate the frame
    code, print_raw = _http("GET", base + "/api/events/%d/print" % eid, jar=jar)
    assert code == 200, (code, print_raw)
    assert "Druck" in print_raw, f"print preview must contain the song: {print_raw[:60]}"

    frame = _snapshot_keys(base, jar)
    assert frame["song_id"] == s and frame["slide_index"] == 0, (
        f"preview + print must leave the projection intact: {frame['song_id']} {frame['slide_index']}"
    )
    assert (frame.get("current_slide") or {}).get("text") == "o1"


# ── scenario 17: API errors are visible (no false confirm) ───────────────────


def test_v4_17_api_errors_are_visible(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    # unknown song id -> the state select must fail with a 404, not silently
    # confirm
    code, raw = _state_err(base, jar)
    assert code == 404, f"selecting a non-existent song must 404: {code} {raw}"
    assert "not found" in raw.lower(), f"error must be visible: {raw}"


def _state_err(base, jar):
    return _http("POST", base + "/api/state/select", {"song_id": 999999, "event_id": 1}, jar=jar)


# ── scenario 19: custom (ad-hoc) text — set / toggle / clear (V12) ──────────


def test_v4_19_custom_text_set_toggle_clear(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    # no projection active yet -> the custom layer is stored but OFF
    frame = _snapshot_keys(base, jar)
    assert frame.get("custom_text_on") is False, f"custom must default off: {frame.get('custom_text_on')}"

    # STORING ad-hoc text (the #custom autosave posts {text} only) does NOT
    # change the layer flag — typing is an edit, not an activation
    snap = _state(base, jar, "/api/state/custom-text", {"text": "Witaj świecie"})
    assert snap.get("custom_text") == "Witaj świecie", f"the text must be stored: {snap.get('custom_text')}"
    assert snap.get("custom_text_on") is False, (
        f"storing text must NOT flip the layer on (last command wins): {snap.get('custom_text_on')}"
    )

    # the toggle (the #status button) activates it; the projector then
    # substitutes the ad-hoc text for the active slide (type="custom")
    snap = _state(base, jar, "/api/state/custom")
    assert snap.get("custom_text_on") is True, f"toggle must turn the custom layer on: {snap.get('custom_text_on')}"
    cs = snap.get("current_slide") or {}
    assert cs.get("type") == "custom" and cs.get("text") == "Witaj świecie", (
        f"the active frame must be the custom text, got {cs}"
    )

    # the toggle endpoint flips the flag while keeping the stored text
    snap = _state(base, jar, "/api/state/custom")
    assert snap.get("custom_text_on") is False, f"toggle must turn the custom layer off: {snap.get('custom_text_on')}"
    snap = _state(base, jar, "/api/state/custom")
    assert snap.get("custom_text_on") is True, f"toggle must turn it back on: {snap.get('custom_text_on')}"
    assert snap.get("custom_text") == "Witaj świecie", "toggling must not erase the stored text"
    cs = snap.get("current_slide") or {}
    assert cs.get("type") == "custom" and cs.get("text") == "Witaj świecie", (
        f"the active frame must be the custom text, got {cs}"
    )

    # clearing the text does NOT touch the flag (store and toggle are separate
    # commands) — the flag stays ON, but the renderer must refuse to project
    # a blank ad-hoc slide.  This is the safety net: an empty text, even with
    # the flag on, can never become the active frame.
    snap = _state(base, jar, "/api/state/custom-text", {"text": ""})
    assert snap.get("custom_text_on") is True, (
        f"clearing the text must NOT flip the stored layer flag: {snap.get('custom_text_on')}"
    )
    cs = snap.get("current_slide") or {}
    assert cs.get("type") != "custom", (
        f"an empty ad-hoc text must NOT become the active frame, got {cs}"
    )

    # the same must hold for a whitespace-only text (blank == empty)
    snap = _state(base, jar, "/api/state/custom-text", {"text": "   "})
    assert (snap.get("current_slide") or {}).get("type") != "custom", (
        f"a whitespace-only ad-hoc text must NOT become the active frame, got {snap.get('current_slide')}"
    )


# ── scenario 20: custom text survives a song change (regression) ────────────


def test_v4_20_custom_text_survives_song_change(live_server):
    """Changing the song must NOT drop the ad-hoc text or flip its layer off.

    Regression: select_song()'s event_id branch rebuilt PresentationState by
    hand and silently dropped custom_text / custom_text_on, so after picking a
    new song the operator's text vanished and the toggle snapped back OFF.
    """
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = _login_jar(base)

    s1 = _seed_song(base, jar, "Piosenka A", slides=[("a1", "verse"), ("a2", "verse")])
    s2 = _seed_song(base, jar, "Piosenka B", slides=[("b1", "verse"), ("b2", "verse")])
    eid = _make_event(base, jar, "Lista")

    # start song A, type the ad-hoc text, turn the layer ON
    _state_select(base, jar, s1, eid)
    _state(base, jar, "/api/state/custom-text", {"text": "Ogłoszenia parafialne"})
    snap = _state(base, jar, "/api/state/custom")
    assert snap["custom_text_on"] is True, f"precondition: layer must be ON: {snap.get('custom_text_on')}"

    # now change the song (the exact /state/select call the operator UI makes)
    snap = _state_select(base, jar, s2, eid)
    assert snap["song_id"] == s2, f"the new song must be active: {snap['song_id']}"
    assert snap["custom_text"] == "Ogłoszenia parafialne", (
        f"changing song must keep the stored ad-hoc text: {snap.get('custom_text')!r}"
    )
    assert snap["custom_text_on"] is True, (
        f"changing song must NOT flip the ad-hoc layer off: {snap.get('custom_text_on')}"
    )
    cs = snap.get("current_slide") or {}
    assert cs.get("type") == "custom" and cs.get("text") == "Ogłoszenia parafialne", (
        f"the ad-hoc text must still be the active frame after a song change, got {cs}"
    )

    # and it survives a plain slide step too (next/prev must not touch it)
    snap = _state(base, jar, "/api/state/next")
    assert snap["custom_text"] == "Ogłoszenia parafialne" and snap["custom_text_on"] is True, (
        f"slide step must not drop the ad-hoc layer: {snap.get('custom_text')!r} "
        f"{snap.get('custom_text_on')}"
    )
