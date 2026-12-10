"""V4 §20 — QR mode on the projector.

QR mode: the operator toggles a QR code on the projector screen via
POST /api/state/qr (gated by require_control).  When enabled the
/display client paints the QR image (from settings.qrcode_url /
NAPISOWNIA_QRCODE_URL) INSTEAD of the slide — QR has priority over
cover.  The /display page carries a <img id="qrimg"> element and the
draw() function checks p.qr_enabled to show/hide it.

Tests:
  1. POST /api/state/qr without auth → 401
  2. POST /api/state/qr with auth → 200, toggles qr_enabled
  3. render_payload carries qr_enabled + qr_data_uri (when configured)
  4. /display HTML has the <img id="qrimg"> element
  5. /display draw() checks p.qr_enabled and p.qr_data_uri
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


def _http(method, url, payload=None, jar=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=JSON, method=method)
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar)) if jar is not None else None
    try:
        resp = opener.open(req, timeout=5) if jar is not None \
            else urllib.request.urlopen(req, timeout=5)
        return resp.getcode(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode() or "")


def _login_jar(base):
    jar = http.cookiejar.CookieJar()
    code, raw = _http("POST", base + "/api/auth/login",
                      {"password": "admin"}, jar=jar)
    assert code == 200, (code, raw)
    return jar


def test_qr_toggle_requires_auth(live_server):
    """POST /api/state/qr without a login cookie → 401."""
    app, port = live_server
    code, raw = _http("POST", f"http://127.0.0.1:{port}/api/state/qr")
    assert code == 401, f"expected 401 without auth, got {code}: {raw[:200]}"


def test_qr_toggle_with_auth(live_server):
    """POST /api/state/qr with auth → 200, toggles qr_enabled in the payload."""
    app, port = live_server
    jar = _login_jar(f"http://127.0.0.1:{port}")
    code, raw = _http("POST", f"http://127.0.0.1:{port}/api/state/qr", jar=jar)
    assert code == 200, f"expected 200, got {code}: {raw[:200]}"
    payload = json.loads(raw)
    assert payload["qr_enabled"] == 1, \
        f"qr_enabled should be 1 after toggle, got {payload.get('qr_enabled')}"
    # Toggle back off
    code2, raw2 = _http("POST", f"http://127.0.0.1:{port}/api/state/qr", jar=jar)
    assert code2 == 200
    payload2 = json.loads(raw2)
    assert payload2["qr_enabled"] == 0, \
        f"qr_enabled should be 0 after second toggle, got {payload2.get('qr_enabled')}"


def test_render_payload_carries_qr_fields(live_server):
    """render_payload must include qr_enabled (int) and qr_data_uri (str|None)."""
    app, port = live_server
    jar = _login_jar(f"http://127.0.0.1:{port}")
    # Enable QR
    code, raw = _http("POST", f"http://127.0.0.1:{port}/api/state/qr", jar=jar)
    assert code == 200
    payload = json.loads(raw)
    assert "qr_enabled" in payload, "qr_enabled missing from payload"
    assert "qr_data_uri" in payload, "qr_data_uri missing from payload"
    assert "wifi_qr" in payload, "wifi_qr missing from payload"
    assert "reader_qr" in payload, "reader_qr missing from payload"
    # In a clean env (no explicit QR/reader env) the payload falls back to the
    # default host:port (QR_DATA) and the default WiFi SSID, so the three QR
    # data URIs are present (not None).
    if not os.environ.get("NAPISOWNIA_QRCODE_URL") and not os.environ.get("QR_DATA"):
        assert payload["qr_data_uri"] is not None, \
            f"qr_data_uri should fall back to the default host:port, got {payload.get('qr_data_uri')!r}"
        assert payload["reader_qr"] is not None, \
            f"reader_qr should fall back to the default host:port, got {payload.get('reader_qr')!r}"
        assert payload["wifi_qr"] is not None, \
            f"wifi_qr should fall back to the default SSID, got {payload.get('wifi_qr')!r}"


def test_display_html_has_qrimg_element(live_server):
    """/display HTML must contain the WiFi + Reader QR <img> elements."""
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/display", timeout=5).read().decode()
    assert 'id="qrimg-wifi"' in html, "missing <img id='qrimg-wifi'> in /display HTML"
    assert 'id="qrimg-reader"' in html, "missing <img id='qrimg-reader'> in /display HTML"
    assert 'id="qrpanel"' in html, "missing <div id='qrpanel'> in /display HTML"


def test_display_draw_checks_qr_enabled(live_server):
    """/display draw() must check p.qr_enabled and paint/hide the QR image."""
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/display", timeout=5).read().decode()
    assert "p.qr_enabled" in html, \
        "draw() must check p.qr_enabled"
    assert "p.qr_data_uri" in html, \
        "draw() must use p.qr_data_uri"
    # QR has priority over cover: when qr is on, cover image is hidden
    assert "showCov = cov && !qr" in html, \
        "QR must have priority over cover (showCov = cov && !qr)"


def test_control_html_has_qrtoggle_button(live_server):
    """/control HTML must have a #qrtoggle button."""
    app, port = live_server
    req = urllib.request.Request(f"http://127.0.0.1:{port}/control")
    resp = urllib.request.urlopen(req, timeout=5)
    html = resp.read().decode()
    assert 'id="qrtoggle"' in html, \
        "missing <button id='qrtoggle'> in /control HTML"
    assert 'id="covertoggle"' in html, \
        "covertoggle button must still be present"


def test_control_keymap_has_q(live_server):
    """/control KEYMAP must map 'q' and 'Q' to the 'qr' action."""
    app, port = live_server
    req = urllib.request.Request(f"http://127.0.0.1:{port}/control")
    resp = urllib.request.urlopen(req, timeout=5)
    html = resp.read().decode()
    assert 'q: "qr"' in html, "KEYMAP must map 'q' → 'qr'"
    assert 'Q: "qr"' in html, "KEYMAP must map 'Q' → 'qr'"


def test_qr_page_translations_rendered(live_server):
    """/qrcode must render translated strings, not raw {{ key }} markers.

    Regression: the template was an f-string, so render_page() never saw the
    double-brace placeholders and the page shipped with literal {qr_...} text.
    """
    import re
    app, port = live_server
    html = urllib.request.urlopen(
        f"http://127.0.0.1:{port}/qrcode", timeout=5).read().decode()
    # No i18n placeholder may survive into the served page.
    leftovers = re.findall(r"\{\{\s*[\w.]+\s*\}\}", html)
    assert not leftovers, f"untranslated placeholders in /qrcode: {leftovers}"
    # Dynamic values (QR data URIs) must be spliced in, not left as markers.
    for marker in ("__TITLE__", "__WIFI_QR__", "__READER_QR__",
                   "__SSID__", "__PASSWORD__", "__READER_URL__"):
        assert marker not in html, f"{marker} marker not replaced in /qrcode"
    # QR data URIs present as base64 img src.
    assert 'data:image/png;base64,' in html, "QR img src missing from /qrcode"


def test_control_action_url_has_qr(live_server):
    """/control page (display.py) ACTION_URL must map qr to /api/state/qr."""
    app, port = live_server
    req = urllib.request.Request(f"http://127.0.0.1:{port}/control")
    resp = urllib.request.urlopen(req, timeout=5)
    html = resp.read().decode()
    plain = html.replace('NA_ROOT_URL + ', '')
    assert 'qr: "/api/state/qr"' in plain, "ACTION_URL must map qr to /api/state/qr"


def test_qr_template_home_link_uses_trailing_slash():
    """Regression: home chip href must be ``{{NA_ROOT_URL}}/``, not ``/{{NA_ROOT_URL}}``.

    The old leading-slash form rendered e.g. ``//napisownia`` under a
    /napisownia base, which _apply_prefix then joined to
    ``/napisownia//napisownia``.  The trailing-slash form renders
    ``{root}/`` and _join leaves it unchanged (it already starts with
    ``base + "/"``).
    """
    import inspect

    import napisownia.api.qrcode as q
    src = inspect.getsource(q.qrcode_page)
    assert 'href="{{NA_ROOT_URL}}/"' in src, "home link must use trailing-slash form"
    assert 'href="/{{NA_ROOT_URL}}"' not in src, "leading-slash form causes //napisownia"