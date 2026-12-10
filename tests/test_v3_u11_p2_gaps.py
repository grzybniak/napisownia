from __future__ import annotations

"""V3 P2 (§20/§22) — dopracowanie UX, komunikatów, stanów pustych i testów dodatkowych.

Bloki:
  P2-A  image signature edge cases (bad magic + bad MIME)
  P2-B  _migrate_missing_columns idempotency on a fully-migrated DB
  P2-C  per-list placeholder removal: fall-back to global default, not crash
  P2-D  HTML empty-state literals present in the rendered pages
"""

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


# ── helpers (same pattern as test_v3_u8_perlist_placeholder.py) ──────────────

def _http(method, url, payload=None, jar=None, raw=None, headers=None):
    data = None
    hd = dict(headers or {})
    if raw is not None:
        data = raw
    elif payload is not None:
        data = json.dumps(payload).encode()
        hd["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hd, method=method)
    if jar is not None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        try:
            resp = opener.open(req, timeout=5)
            return resp.getcode(), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    try:
        resp = urllib.request.urlopen(req, timeout=5)
        return resp.getcode(), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _login(base, jar):
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)


def _multipart(fields, file_field, filename, content, content_type):
    boundary = "----p2boundary"
    lines = []
    for key, val in fields.items():
        lines.append(("--%s" % boundary).encode())
        lines.append(('Content-Disposition: form-data; name="%s"' % key).encode())
        lines.append(b"")
        lines.append(str(val).encode())
    lines.append(("--%s" % boundary).encode())
    lines.append(
        ('Content-Disposition: form-data; name="%s"; filename="%s"'
         % (file_field, filename)).encode())
    lines.append(("Content-Type: %s" % content_type).encode())
    lines.append(b"")
    lines.append(content)
    lines.append(("--%s--" % boundary).encode())
    body = b"\r\n".join(lines)
    ctype = "multipart/form-data; boundary=%s" % boundary
    return body, ctype


# valid 1×1 transparent PNG (base64-encoded, then decoded — avoids hex pitfalls)
PNG_1x1 = (
    b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC'
    b'AAAAK0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
import base64 as _b64

PNG_1x1 = _b64.b64decode(PNG_1x1)

# valid GIF89a header (13 bytes minimum for a GIF89a signature check)
GIF89A = b"GIF89a" + b"\x01\x00\x01\x00\x00\x00\x00"  # 13 bytes total

# valid WEBP header (12 bytes: RIFF + container size + WEBP)
WEBP = b"RIFF" + len(b"WEBPVP8 \x00\x00\x00").to_bytes(4, "little") + b"WEBP"

# ── P2-A: image signature edge cases ──────────────────────────────────────


def test_p2a_bad_mime_rejected(live_server):
    """P2-A: a mislabelled file (text/plain as image/png) must be rejected → 400."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    # 1. Bad MIME – text body labelled image/png
    body, ctype = _multipart({"name": "falszywy-tekst"}, "file",
                             "fake.png", b"this is not an image\n", "image/png")
    req = urllib.request.Request(base + "/api/placeholders",
                                data=body, headers={"content-type": ctype},
                                method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        resp = opener.open(req, timeout=5)
        raise AssertionError(f"expected rejection, got {resp.getcode()}")
    except urllib.error.HTTPError as e:
        assert e.code == 400, f"bad MIME should be 400, got {e.code}"


def test_p2a_bad_webp_rejected(live_server):
    """P2-A: RIFF without WEBP signature must be rejected → 400."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    # RIFF but not WEBP
    body, ctype = _multipart({"name": "rick-av"}, "file",
                             "fake.webp", b"RIFF\x00\x00\x00\x00AVI "
                                b"\x00\x00\x00\x00", "image/webp")
    req = urllib.request.Request(base + "/api/placeholders",
                                data=body, headers={"content-type": ctype},
                                method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        resp = opener.open(req, timeout=5)
        raise AssertionError(f"expected rejection, got {resp.getcode()}")
    except urllib.error.HTTPError as e:
        assert e.code == 400, f"bad WEBP should be 400, got {e.code}"


def test_p2a_good_images_succeed(live_server):
    """P2-A: valid PNG, GIF89a, WEBP must all be accepted → 200."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    samples = [
        ("pr.png",  PNG_1x1,   "image/png"),
        ("pr.gif",  GIF89A,    "image/gif"),
        ("pr.webp", WEBP,      "image/webp"),
    ]
    ids = []
    for fname, data, mime in samples:
        body, ctype = _multipart({"name": fname}, "file", fname, data, mime)
        req = urllib.request.Request(base + "/api/placeholders",
                                    data=body, headers={"content-type": ctype},
                                    method="POST")
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        out = json.loads(opener.open(req, timeout=5).read())
        assert out.get("id") is not None, f"{fname} should succeed: {out}"
        ids.append(out["id"])
    assert len(set(ids)) == 3, f"all 3 images should get distinct ids: {ids}"


# ── P2-B: migration idempotency ───────────────────────────────────────────

def test_p2b_migration_idempotent(tmp_path):
    """P2-B: running _migrate_missing_columns twice on a complete DB makes
    no changes on the second pass (idempotent no-op)."""
    from sqlalchemy import create_engine, inspect

    db_path = str(tmp_path / "idempotent.db")
    from napisownia.core.db import _migrate_missing_columns, init_db

    init_db(db_path)
    eng = create_engine("sqlite:///" + db_path,
                        connect_args={"check_same_thread": False})

    # First call after init_db should be a no-op (all columns already present)
    added_first = _migrate_missing_columns(eng)
    assert added_first == [] or added_first is None or \
        all(t != "events" or c != "custom_placeholder"
            for t, c in (added_first or [])), \
        f"second migration should not add custom_placeholder: {added_first}"

    # Second call is definitely a no-op
    added_second = _migrate_missing_columns(eng)
    assert not added_second, f"second pass should be no-op, got: {added_second}"

    # Column actually present in DB
    inspector = inspect(eng)
    cols = {c["name"] for c in inspector.get_columns("events")}
    assert "custom_placeholder" in cols, "custom_placeholder column missing"


# ── P2-C: per-list placeholder removal falls back to global default ─────────

def test_p2c_remove_perlist_falls_back_to_global(live_server):
    """P2-C: after a per-list override is set then removed, the display
    snapshot must fall back to the global default image and not crash."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    # Create two placeholder images
    ids = []
    for label, data, mime in (("GLOBAL", PNG_1x1, "image/png"),
                               ("PERLIST", GIF89A, "image/gif")):
        body, ctype = _multipart({"name": label}, "file", "x." + mime,
                                 data, mime)
        req = urllib.request.Request(base + "/api/placeholders",
                                    data=body, headers={"content-type": ctype},
                                    method="POST")
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        out = json.loads(opener.open(req, timeout=5).read())
        ids.append(out["id"])

    img_global, img_list = ids[0], ids[1]

    # Set global default
    code, _ = _http("PUT", base + "/api/placeholders/default",
                     payload={"image_id": img_global}, jar=jar)
    assert code == 200, f"set global default: {code}"

    # Create event and set per-list override
    code, ev_raw = _http("POST", base + "/api/events",
                          payload={"name": "E"}, jar=jar)
    ev_id = json.loads(ev_raw)["id"]

    code, raw = _http("PUT",
                       f"{base}/api/events/{ev_id}/placeholder",
                       payload={"image_id": img_list}, jar=jar)
    assert code == 200, f"set per-list: {code} {raw}"

    # Activate event, confirm per-list is shown
    _http("POST", base + "/api/state/event",
          payload={"event_id": ev_id}, jar=jar)
    code, raw = _http("GET", base + "/api/display/snapshot", jar=jar)
    snap = json.loads(raw)
    assert snap["placeholder"]["id"] == img_list, \
        f"per-list not showing: {snap.get('placeholder')}"

    # Clear per-list override
    code, _ = _http("PUT",
                     f"{base}/api/events/{ev_id}/placeholder",
                     payload={"image_id": None}, jar=jar)
    assert code == 200, f"clear per-list: {code}"

    # Confirm fallback to global default (and not crash / 404)
    code, raw = _http("GET", base + "/api/display/snapshot", jar=jar)
    assert code == 200, f"snapshot after clear: {code}"
    snap = json.loads(raw)
    assert snap["placeholder"]["id"] == img_global, \
       f"fallback to global failed: {snap.get('placeholder')}"


# ── P2-D: empty-state literals in rendered pages ──────────────────────────


def _get_text(url, jar=None):
    req = urllib.request.Request(url, method="GET")
    if jar is not None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
    else:
        opener = urllib.request.build_opener()
    try:
        resp = opener.open(req, timeout=5)
        return resp.getcode(), resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def test_p2d_list_empty_states(live_server):
    """P2-D: the merged /control page embeds the 'Brak piosenek na tej
    playliście' and 'Brak wyników' empty-state literals in its rendered HTML."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    code, html = _get_text(base + "/control", jar=jar)
    assert code == 200, f"/control: {code}"
    assert "Brak piosenek na tej playliście" in html, "missing song-list empty state"
    assert "Brak wyników" in html, "missing 'Brak wyników' empty state"


def test_p2d_control_no_slides(live_server):
    """P2-D: /control page embeds the '— brak —' empty-state literal."""
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    code, html = _get_text(base + "/control", jar=jar)
    assert code == 200, f"/control: {code}"
    assert "— brak —" in html, "missing '— brak —' empty state"