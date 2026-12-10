"""U12: /control text-settings edit the ACTIVE display profile in place.

The operator panel has a collapsible "Ustawienia tekstu" section (font, size,
line-height, width, alignment) that PUTs to /api/profiles/active (gated).  When
no profile is active it creates a default one and activates it.  The write must
land on the active profile AND be re-applied so a /display WS client re-renders
from the same profile (render_payload carries the profile).
"""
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


def _login(base, jar):
    code, _, _ = _http("POST", base + "/api/auth/login",
                       {"password": "admin"}, jar)
    assert code == 200, code


def test_unauthenticated_put_is_forbidden(live_server):
    _, port = live_server
    code, _, _ = _http("PUT", "http://127.0.0.1:%d/api/profiles/active" % port,
                       {"font_size": 80})
    assert code in (401, 403), f"unauthenticated PUT returned {code}"


def test_put_creates_default_profile_when_none_active(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    code, st = call("GET", "/api/state")
    assert code == 200
    assert st.get("profile") is None, st

    code, prof = call("PUT", "/api/profiles/active",
                      {"font_size": 96, "alignment": "justify",
                       "width": "70%"})
    assert code == 200, code
    assert prof.get("profile", {}).get("font_size") == 96
    # /display now renders from the active profile.
    code, st2 = call("GET", "/api/state")
    assert code == 200
    assert st2.get("profile") is not None
    assert st2["profile"]["font_size"] == 96
    assert st2["profile"]["width"] == "70%"
    assert st2["profile"]["alignment"] == "justify"


def test_put_edits_active_profile_in_place(live_server):
    _, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _login(base, jar)

    def call(method, path, payload=None):
        code, _hdr, raw = _http(method, base + path, payload, jar)
        return code, (json.loads(raw) if raw else {})

    # create an active profile first
    code, prof = call("PUT", "/api/profiles/active", {"font_size": 72})
    assert code == 200
    pid = prof["profile"]["id"]

    # edit only some fields; others stay as they were
    code, prof2 = call("PUT", "/api/profiles/active",
                       {"line_height": 2.0, "alignment": "right"})
    assert code == 200
    assert prof2["profile"]["id"] == pid
    assert prof2["profile"]["line_height"] == 2.0
    assert prof2["profile"]["alignment"] == "right"
    assert prof2["profile"]["font_size"] == 72  # untouched
    code, st = call("GET", "/api/state")
    assert st["profile"]["line_height"] == 2.0
