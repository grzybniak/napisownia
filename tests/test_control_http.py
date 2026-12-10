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


def test_mutation_without_cookie_is_forbidden(live_server):
    _, port = live_server
    code, _, _ = _http("POST", "http://127.0.0.1:%d/api/state/next" % port, {})
    assert code in (401, 403), f"unauthenticated mutation returned {code}"


def test_login_wrong_password_fails(live_server):
    _, port = live_server
    code, _, _ = _http(
        "POST", "http://127.0.0.1:%d/api/auth/login" % port,
        {"password": "nie-takie"})
    assert code == 401, f"wrong password returned {code}"


def test_login_then_gated_mutation_succeeds_and_changes_state(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port

    jar = http.cookiejar.CookieJar()
    code, hdr, _ = _http("POST", base + "/api/auth/login",
                            {"password": "admin"}, jar)
    assert code == 200, code
    set_cookie = hdr.get("Set-Cookie") or hdr.get("set-cookie") or ""
    assert "np_session=" in set_cookie, "no np_session Set-Cookie header"
    assert "HttpOnly" in set_cookie, set_cookie
    assert "samesite=lax" in set_cookie.lower(), f"missing SameSite=lax: {set_cookie}"

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    code, song = call("POST", "/api/songs", {"title": "Kolosy", "author": "test"})
    assert code == 200 and song.get("id"), (code, song)

    code, _ = call(
         "POST", "/api/songs/%d/slides" % song["id"],
         {"text": "zwrotka", "type": "verse"})
    assert code == 200, code
    code, _ = call(
         "POST", "/api/songs/%d/slides" % song["id"],
         {"text": "refren", "type": "chorus"})
    assert code == 200, code

    code, _ = call("POST", "/api/state/select", {"song_id": song["id"]})
    assert code == 200, code
    code, st = call("GET", "/api/state")
    assert code == 200, code
    assert st["current_slide"]["text"] == "zwrotka", st

    code, _ = call("POST", "/api/state/next", {})
    assert code == 200, code
    code, st2 = call("GET", "/api/state")
    assert st2["slide_index"] == 1, st2
    assert st2["current_slide"]["text"] == "refren", st2


def test_logout_revokes_access(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    code, _ = call("POST", "/api/auth/login", {"password": "admin"})
    assert code == 200, code
    code, _ = call("POST", "/api/auth/logout")
    assert code == 200, code
    code, _ = call("POST", "/api/state/next", {})
    assert code in (401, 403), f"logout did not revoke access, got {code}"
