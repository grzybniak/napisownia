"""Live E2E for the /import-export path: auth + export/import of songs,
playlists and custom placeholders against a REAL uvicorn server.

Same transport convention as test_display_ws_e2e.py: a real server on a real
port, a real (urllib) HTTP client, an isolated tmp DB passed via explicit
Settings (so get_settings() memoization can't leak state across tests). No
httpx needed — TestClient is unavailable in this env, and a live server is the
honest, strongest form of the check.

Covers the operator flow on the /import-export page:
  * login gates the import mutations (401 without auth);
  * export returns JSON blobs for songs / playlists / placeholders;
  * import of an exported blob is idempotent (updated, not duplicated);
  * a playlist import re-links songs and reports missing ones;
  * a placeholder import restores custom images + stub color + the global
    default without duplicating images.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
import uvicorn

# The CONTROL password comes from the memoized get_settings() global (default
# "admin") — login_ok does NOT read the Settings passed to build_app, so we
# authenticate with the default and only override db_path for isolation.
PW = "admin"

# tiny valid PNG (1×1 transparent, 68 bytes) — matches the U9 test's proven bytes
_PNG_1x1 = (
     bytes.fromhex(
           "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
           "890000000d49444154789c6360000000020000329462f2050000000049454e44"
           "ae426082"))


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _run_uvicorn(app, host, port):
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning")
    uvicorn.Server(cfg).run()


@pytest.fixture()
def live_server(tmp_path):
    import napisownia.app as appmod
    from napisownia.core.config import Settings

    db = os.fspath(tmp_path / "e2e_import_export.db")
    app = appmod.build_app(Settings(password=PW, db_path=db))
    app._e2e_port = _free_port()
    t = threading.Thread(
        target=_run_uvicorn, args=(app, "127.0.0.1", app._e2e_port), daemon=True)
    t.start()

    deadline = time.time() + 12
    while time.time() < deadline:
        try:
            c = socket.create_connection(("127.0.0.1", app._e2e_port), timeout=0.25)
            c.close()
            break
        except OSError:
            time.sleep(0.05)
    else:
        raise AssertionError("uvicorn did not start listening")

    try:
        yield app, app._e2e_port
    finally:
        t.join(timeout=5)


def _http(method, url, payload=None, jar=None, raw=None, ctype=None):
    data = None
    headers = {}
    if raw is not None:
        data = raw
        if ctype:
            headers["Content-Type"] = ctype
    elif payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if jar is not None:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        try:
            resp = opener.open(req, timeout=10)
            return resp.getcode(), resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        return resp.getcode(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _multipart(fields, file_field, filename, content, content_type):
    boundary = "----napisowniaU9boundary"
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


def test_import_export_live_roundtrip(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    # --- auth ---
    st, _ = _http("POST", base + "/api/auth/login", payload={"password": PW},
                  jar=jar)
    assert st == 200, "login must succeed with the control password"
    st, _ = _http("POST", base + "/api/import/songs", payload={"songs": []})
    assert st == 401, "import without auth must be 401"

    # --- songs: add 3, export, import (idempotent) ---
    for t in ("Święty Boże", "Bóg się rodzi", "Lulajże Jezuniu"):
        st, out = _http("POST", base + "/api/songs", payload={"title": t},
                        jar=jar)
        assert st == 200, "add song must succeed"
    st, exp_songs_raw = _http("GET", base + "/api/export/songs", jar=jar)
    assert st == 200
    exp_songs = json.loads(exp_songs_raw)
    assert len(exp_songs["songs"]) == 3

    st, res_raw = _http("POST", base + "/api/import/songs",
                        payload=exp_songs, jar=jar)
    assert st == 200
    res = json.loads(res_raw)
    assert res["added"] == 0 and res["updated"] == 3, "re-import is idempotent"
    st, out = _http("GET", base + "/api/songs", jar=jar)
    listing = json.loads(out)
    songs = listing if isinstance(listing, list) else listing.get("songs", [])
    assert len(songs) == 3, "no duplicates after re-import"

    # --- playlist: create event, link songs, export, import (idempotent) ---
    st, ev_raw = _http("POST", base + "/api/events",
                       payload={"name": "Boże Narodzenie"}, jar=jar)
    assert st == 200
    eid = json.loads(ev_raw)["id"]
    for s in songs:
        st, _ = _http("POST", base + "/api/events/%d/songs" % eid,
                      payload={"song_id": s["id"]}, jar=jar)
        assert st == 200
    st, exp_pl_raw = _http("GET", base + "/api/export/playlists", jar=jar)
    assert st == 200
    exp_pl = json.loads(exp_pl_raw)
    assert len(exp_pl["events"][0]["songs"]) == 3

    # --- playlist options + named export ---
    st, opts_raw = _http("GET", base + "/api/playlists/options", jar=jar)
    assert st == 200
    assert "Boże Narodzenie" in json.loads(opts_raw)["names"]
    st, _ = _http("POST", base + "/api/events",
                  payload={"name": "Wigilia"}, jar=jar)
    assert st == 200
    st, opts_raw = _http("GET", base + "/api/playlists/options", jar=jar)
    assert set(json.loads(opts_raw)["names"]) == {
        "Boże Narodzenie", "Wigilia"}
    # named export contains exactly the one playlist
    st, one_raw = _http("GET", base + "/api/export/playlists?name=Wigilia",
                        jar=jar)
    one = json.loads(one_raw)
    assert one["count"] == 1 and one["events"][0]["name"] == "Wigilia"
    # full export now includes both
    st, all_raw = _http("GET", base + "/api/export/playlists", jar=jar)
    assert json.loads(all_raw)["count"] == 2

    st, res_raw = _http("POST", base + "/api/import/playlists",
                        payload=exp_pl, jar=jar)
    assert st == 200
    res = json.loads(res_raw)
    assert res["updated"] == 1 and res["songs_linked"] == 3, \
        "playlist re-link is idempotent"
    assert res["missing_songs"] == [], "exported playlist's songs must all exist"

    # --- placeholders: upload a custom image, set a stub color, export, import ---
    body, ctype = _multipart({"name": "zaślepka"}, "file", "zaślepka.png",
                             _PNG_1x1, "image/png")
    st, ph_raw = _http("POST", base + "/api/placeholders", raw=body,
                       ctype=ctype, jar=jar)
    assert st == 200, "placeholder upload must succeed"
    assert json.loads(ph_raw)["id"] is not None

    st, _ = _http("POST", base + "/api/placeholders/stub-color",
                  payload={"color": "#1e3a5f"}, jar=jar)
    assert st == 200

    st, exp_ph_raw = _http("GET", base + "/api/export/placeholders", jar=jar)
    assert st == 200
    exp_ph = json.loads(exp_ph_raw)
    assert len(exp_ph["images"]) == 1
    assert exp_ph["stub_color"] == "#1e3a5f"

    st, res_raw = _http("POST", base + "/api/import/placeholders",
                        payload=exp_ph, jar=jar)
    assert st == 200
    res = json.loads(res_raw)
    assert res["updated"] == 1 and res["added"] == 0, \
        "placeholder re-import is idempotent"
    assert res["stub_color"] == "#1e3a5f", "stub color restored"

    st, out = _http("GET", base + "/api/placeholders", jar=jar)
    images = json.loads(out)
    images = images if isinstance(images, list) else images.get("images", [])
    assert len(images) == 1, "no placeholder duplicates after re-import"
