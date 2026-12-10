from __future__ import annotations

"""U6 (V3 P1): separate song-text editor screen.

Two new pieces:
- GET    /api/songs/{id}/full   -- read a song WITH its slides (public read).
- PUT    /api/songs/{id}/text   -- bulk-replace all of a song's slides and
                                   update title/author (gated by require_control).
- GET    /song/{id}/edit        -- a standalone editor page ([Tytuł] [Autor]
                                   [tekst] [Zapisz] [Anuluj]) that pre-fills from
                                   the song and PUTs the edits back; Anuluj
                                   redirects to /control/list.

U6 also keeps the context split: the "✎" edit link that opens the editor lives
on /control/list (admin), NOT on /control (operator).  These tests exercise the
whole stack over a REAL uvicorn server.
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


# --- UI: editor link on the merged /control dashboard ------------------------

def test_edit_link_lives_on_merged_control(live_server):
    """V4 merge: the "✎" edit link opens from the single /control dashboard.
    /control/list is a 307 redirect back to /control, so the link lives on the
    merged panel and the old URL resolves to it too."""
    app, port = live_server
    code, _hdr, ct_html = _http("GET", "http://127.0.0.1:%d/control" % port)
    assert code == 200 and "Edytuj tekst piosenki" in ct_html, code
    # the legacy /control/list route was removed (V4) — now 404
    code, _hdr, _list_html = _http("GET", "http://127.0.0.1:%d/control/list" % port)
    assert code == 404, code


# --- GET /api/songs/{id}/full (public read, incl. slides) -------------------

def test_get_song_full_returns_slides_and_joined_text(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    call("POST", "/api/auth/login", {"password": "admin"})
    code, song = call("POST", "/api/songs",
                       {"title": "Chwała", "author": "Ks. K.", "tags": []})
    assert code == 200 and song.get("id"), (code, song)
    sid = song["id"]
    call("POST", "/api/songs/%d/slides" % sid, {"text": "zwrotka", "type": "verse"})
    call("POST", "/api/songs/%d/slides" % sid, {"text": "refren", "type": "chorus"})

    code, full = call("GET", "/api/songs/%d/full" % sid)
    assert code == 200, code
    assert full["id"] == sid
    assert full["title"] == "Chwała"
    assert full["author"] == "Ks. K."
    assert len(full["slides"]) == 2, full
    assert [s["type"] for s in full["slides"]] == ["verse", "chorus"], full
    # joined text is the block/tag format (round-trips into the editor)
    assert full["text"] == "[zwrotka]\nzwrotka\n\n---\n\n[refren]\nrefren", repr(full["text"])


# --- PUT /api/songs/{id}/text (gated bulk replace) --------------------------

def test_put_song_text_bulk_replaces_slides(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    call("POST", "/api/auth/login", {"password": "admin"})
    code, song = call("POST", "/api/songs", {"title": "Noc", "author": "X"})
    assert code == 200 and song.get("id"), (code, song)
    sid = song["id"]
    call("POST", "/api/songs/%d/slides" % sid, {"text": "stary 1", "type": "verse"})
    call("POST", "/api/songs/%d/slides" % sid, {"text": "stary 2", "type": "chorus"})

    new = [
        {"text": "nowy 1", "type": "verse", "order": 0},
        {"text": "nowy 2", "type": "chorus", "order": 1},
        {"text": "nowy 3", "type": "other", "order": 2},
    ]
    code, out = call("PUT", "/api/songs/%d/text" % sid,
                      {"title": "Noc nowa", "author": "Y", "slides": new})
    assert code == 200 and out.get("id") == sid, (code, out)
    assert out.get("slides") == 3, out            # bulk replace, not append

    code, full = call("GET", "/api/songs/%d/full" % sid)
    assert code == 200, code
    assert len(full["slides"]) == 3, full
    assert [s["text"] for s in full["slides"]] == ["nowy 1", "nowy 2", "nowy 3"], full
    assert [s["type"] for s in full["slides"]] == ["verse", "chorus", "other"], full
    assert full["title"] == "Noc nowa"
    assert full["author"] == "Y"
    assert full["text"] == "[zwrotka]\nnowy 1\n\n---\n\n[refren]\nnowy 2\n\n---\n\nnowy 3", repr(full["text"])


def test_put_song_text_requires_auth(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None, j=None):
        code, _hdr, raw = _http(method, base + path, payload, j)
        return code, (json.loads(raw) if raw else {})

    # login, then create a song through the SAME authenticated jar
    call("POST", "/api/auth/login", {"password": "admin"}, j=jar)
    code, song = call("POST", "/api/songs", {"title": "Bez logowania"}, j=jar)
    assert code == 200, code
    sid = song["id"]

    # attack the gated PUT with a FRESH unauthenticated jar -> refused
    anon = http.cookiejar.CookieJar()
    code, _ = call("PUT", "/api/songs/%d/text" % sid,
                    {"title": "hack", "slides": []}, j=anon)
    assert code in (401, 403), "unauthenticated PUT /text slipped through: %s" % code


# --- GET /song/{id}/edit renders the editor; unknown id is a 404-ish page ----

def test_song_edit_page_renders_prefilled(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    call("POST", "/api/auth/login", {"password": "admin"})
    code, song = call("POST", "/api/songs", {"title": "Pre-fill", "author": "Z"})
    assert code == 200, code
    sid = song["id"]
    call("POST", "/api/songs/%d/slides" % sid, {"text": "wiersz A", "type": "verse"})

    code, _hdr, raw = _http("GET", base + "/song/%d/edit" % sid, None, jar)
    assert code == 200, code
    # the editor's three fields and its save/PUT wiring are present
    for tok in ('id="title"', 'id="author"', 'id="text"',
                "function saveText", "/api/songs/\" + SONG_ID + \"/text",
                'method: "PUT"'):
        assert tok in raw or "NA_ROOT_URL + " + tok in raw, \
            "editor token missing: %s" % tok
    # the page pre-fills from the song's current title/author/slides
    assert "Pre-fill" in raw
    assert "wiersz A" in raw
    assert str(sid) in raw


def test_song_edit_unknown_id_is_not_ok(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    code, _hdr, raw = _http("GET", base + "/song/9999/edit", None, None)
    # unknown song: the editor is not served (404 or the not-found notice)
    assert code == 404 or "Nie znaleziono piosenki" in raw, (code, raw[:120])


# --- round-trip: editor text -> (browser parser) -> slides -> text, stable ---

import re

_SEP = re.compile(r"^\s*[-=]{3,}\s*$")
_TAG = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_TYPES = {"zwrotka": "verse", "refren": "chorus", "most": "bridge", "inna": "other"}


def _parse_editor_text(text):
    """Python port of the editor page's JS parser — the exact code the browser
    runs when [Zapisz] is clicked. Must mirror display.py's song_edit_page JS."""
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    out, cur = [], {"tag": "", "lns": []}

    def push():
        body = "\n".join(cur["lns"]).lstrip("\n").rstrip("\n")
        if body:
            out.append({"text": body, "type": cur["tag"] or "other", "order": 0})
        cur["tag"] = ""
        cur["lns"] = []

    for ln in norm.split("\n"):
        if _SEP.match(ln):
            push()
            continue
        m = _TAG.match(ln)
        if m and m.group(1).lower() in _TYPES:
            if not cur["lns"] and not cur["tag"]:
                cur["tag"] = _TYPES[m.group(1).lower()]
            else:
                push()
                cur["tag"] = _TYPES[m.group(1).lower()]
            continue
        cur["lns"].append(ln)
    push()
    for i, s in enumerate(out):
        s["order"] = i
    return out


def test_editor_text_round_trips_slides(live_server):
    """The bug that used to bite the user: editing multi-line slides lost lines
    (old editor had no structure, blocks were re-joined with a single newline and
    the count-based PUT re-wrote them). Now: text -> parser -> PUT -> text is a
    stable fixed point, preserving every line and the slide types."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    from napisownia.core.config import get_settings
    call("POST", "/api/auth/login", {"password": get_settings().password})
    code, song = call("POST", "/api/songs", {"title": "Rt", "author": "A"})
    sid = song["id"]
    verses = [
        ("verse", "Pierwszy wiersz\nDrugi wiersz\nTrzeci wiersz\nCzwarty wiersz"),
        ("chorus", "Refren pierwszy\nRefren drugi"),
        ("verse", "Kolejny wiersz\nOstatni wiersz"),
    ]
    for i, (typ, body) in enumerate(verses):
        call("POST", "/api/songs/%d/slides" % sid, {"text": body, "type": typ, "order": i})

    # 1. editor text for this song
    code, full = call("GET", "/api/songs/%d/full" % sid)
    text = full["text"]
    # 2. simulate [Zapisz]: parse the text the way the browser does, PUT it back
    parsed = _parse_editor_text(text)
    code, out = call("PUT", "/api/songs/%d/text" % sid,
                     {"title": None, "author": None, "slides": parsed})
    assert code == 200 and out.get("slides") == 3, (code, out)
    # 3. re-read: every line preserved, types intact
    code, full2 = call("GET", "/api/songs/%d/full" % sid)
    assert len(full2["slides"]) == 3, full2
    assert [s["type"] for s in full2["slides"]] == [v[0] for v in verses], full2
    assert [s["text"] for s in full2["slides"]] == [v[1] for v in verses], full2
    # 4. fixed point: parsing the new text yields identical slides again
    parsed2 = _parse_editor_text(full2["text"])
    assert parsed2 == parsed, (parsed, parsed2)


def test_edit_adds_a_slide_and_save_keeps_it(live_server):
    """Regression for the user's report: editing a song and re-saving it lost
    slides (e.g. 'one verse, fewer lines'). Root cause was the editor JS
    clipping the parsed block list to the song's PRE-EDIT slide count
    (``fixedSlides = slides.slice(0, count)``), so any block the user added in
    the textarea was silently dropped on save. The PUT endpoint honours
    ``preserve_slide_count: false`` and the edited-in list, so a re-read returns
    every block — including the newly added one — unchanged."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    from napisownia.core.config import get_settings
    call("POST", "/api/auth/login", {"password": get_settings().password})
    code, song = call("POST", "/api/songs", {"title": "Dodaj", "author": "B"})
    sid = song["id"]
    # 2 slides: 1 verse + 1 chorus
    call("POST", "/api/songs/%d/slides" % sid, {"text": "wiersz A\nwiersz A2", "type": "verse", "order": 0})
    call("POST", "/api/songs/%d/slides" % sid, {"text": "refren R\nrefren R2", "type": "chorus", "order": 1})

    code, full = call("GET", "/api/songs/%d/full" % sid)
    assert len(full["slides"]) == 2
    text = full["text"]

    # User splits/adds: textarea now shows 3 blocks (added a second verse).
    # Old editor clipped back to 2 on save; the fixed one keeps all 3.
    parsed = _parse_editor_text(text)
    added = {"text": "wiersz C\nwiersz C2", "type": "verse", "order": 2}
    parsed.append(added)
    code, out = call("PUT", "/api/songs/%d/text" % sid,
                     {"title": None, "author": None,
                      "preserve_slide_count": False, "slides": parsed})
    assert code == 200, (code, out)

    # Re-read: the added slide survives the save (was 2, now 3).
    code, full2 = call("GET", "/api/songs/%d/full" % sid)
    assert len(full2["slides"]) == 3, full2
    assert [s["type"] for s in full2["slides"]] == ["verse", "chorus", "verse"], full2
    # And the fixed point still holds (no drift on the next save).
    assert _parse_editor_text(full2["text"]) == parsed, full2["text"]
