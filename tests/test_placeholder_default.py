from __future__ import annotations

"""U7 (V3 P1): global default placeholder (zaślepka domyślna / cover image).

New pieces wired end-to-end over a REAL uvicorn server:
- catalog.add_placeholder_image / set_global_default_placeholder /
  list_placeholder_images / get_placeholder_image / delete_placeholder_image /
  get_placeholder_image_bytes / resolve_global_default_placeholder
- API (gated unless noted):
      POST     /api/placeholders          (multipart `file`) -> new image
      GET      /api/placeholders          (public) -> [{id,name,mime,size,is_default}]
      PUT      /api/placeholders/default  {image_id|null}  -> set/clear global default
      GET      /api/placeholders/image/{id}  (public) -> raw image bytes
      DELETE   /api/placeholders/{id}    -> refuses to delete the global default
- render_payload now carries `placeholder` (None until one is set, else
  {id,name,mime,size,data_uri}) so /api/display/snapshot hands the projector
  the image to show.  Per-list override (U8) is deferred; this is the global
  default only.
"""

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


# --- multipart/JSON helpers ------------------------------------------------


def _http(method, url, payload=None, jar=None, raw=None):
    """GET/JSON-POST/PUT/DELETE with an optional cookie jar or raw body."""
    data = None
    headers = {}
    if raw is not None:
        data = raw
    elif payload is not None:
        data = json.dumps(payload).encode()
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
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


def _multipart(fields, file_field, filename, content, content_type):
    """Build a multipart/form-data body (bytes) for a single file upload."""
    boundary = "----napisowniaU7boundary"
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


# --- a tiny valid PNG (1x1 transparent) ------------------------------------

Png1x1 = (
     bytes.fromhex(
          "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
          "890000000d49444154789c6360000000020000329462f2050000000049454e44"
          "ae426082"))


# --- public GET: empty global placeholder list -----------------------------


def test_placeholders_empty_by_default(live_server):
    app, port = live_server
    code, raw = _http("GET", "http://127.0.0.1:%d/api/placeholders" % port)
    assert code == 200, code
    body = json.loads(raw or b"")
    assert body == [], body


# --- gated POST upload -> list -> mark default -> snapshot carries it -------


def test_upload_then_set_default_flows_into_snapshot(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()

    code, raw = _http("POST", base + "/api/auth/login",
                        payload={"password": "admin"}, jar=jar)
    assert code == 200, "login failed: %s" % code

     # upload a placeholder image (multipart `file`)
    body, ctype = _multipart(
         {"name": "Świąteczne tło"}, "file", "sxc.png", Png1x1, "image/png")
    req = urllib.request.Request(base + "/api/placeholders",
                                  data=body, headers={"content-type": ctype},
                                  method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    resp = opener.open(req, timeout=5)
    out = json.loads(resp.read())
    assert out.get("id") == 1, out
    assert out.get("mime") == "image/png", out
    assert out.get("size") == len(Png1x1), out

     # it shows up in the (public) list and is already the global default
    code, raw = _http("GET", base + "/api/placeholders", jar=jar)
    assert code == 200, code
    listing = json.loads(raw)
    assert len(listing) == 1, listing
    assert listing[0]["is_default"] is True, listing

     # the display snapshot now carries the placeholder (data_uri for the client)
    code, raw = _http("GET", base + "/api/display/snapshot")
    snap = json.loads(raw)
    assert "placeholder" in snap, "snapshot missing placeholder key"
    ph = snap["placeholder"]
    assert ph is not None, "placeholder should be set now"
    assert ph["id"] == 1 and ph["mime"] == "image/png", ph
    # U13: prefer thumb_url when available; fall back to data_uri otherwise
    if ph.get("thumb_url"):
        assert ph["thumb_url"].startswith("/api/placeholders/thumb/"), ph
    else:
        assert ph["data_uri"].startswith("data:image/png;base64,"), ph

     # the raw-bytes GET endpoint serves the exact image
    code, raw = _http("GET", base + "/api/placeholders/image/1")
    assert code == 200, code
    assert raw == Png1x1, "raw bytes don't match uploaded image"


# --- deleting the global default is refused ---------------------------------


def test_delete_global_default_is_refused(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", payload={"password": "admin"}, jar=jar)

    body, ctype = _multipart({}, "file", "a.png", Png1x1, "image/png")
    req = urllib.request.Request(base + "/api/placeholders",
                                  data=body, headers={"content-type": ctype},
                                  method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    out = json.loads(opener.open(req, timeout=5).read())
    _http("PUT", base + "/api/placeholders/default",
            payload={"image_id": out["id"]}, jar=jar)

     # refusing to delete the global default
    code, raw = _http("DELETE", base + "/api/placeholders/%d" % out["id"], jar=jar)
    assert code == 400, "deleting global default should be 400, got %s %s" % (
         code, raw)


# --- clear the default (image_id=null) -------------------------------------


def test_clear_global_default(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", payload={"password": "admin"}, jar=jar)
    body, ctype = _multipart({}, "file", "a.png", Png1x1, "image/png")
    req = urllib.request.Request(base + "/api/placeholders",
                                  data=body, headers={"content-type": ctype},
                                  method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    json.loads(opener.open(req, timeout=5).read())

     # clear it
    code, raw = _http("PUT", base + "/api/placeholders/default",
                        payload={"image_id": None}, jar=jar)
    assert code == 200, "clear default: %s %s" % (code, raw)

     # nothing is default now, and the snapshot carries no placeholder
    code, raw = _http("GET", base + "/api/placeholders")
    assert json.loads(raw)[0]["is_default"] is False

    code, raw = _http("GET", base + "/api/display/snapshot")
    assert json.loads(raw)["placeholder"] is None


# --- gated: unauthenticated upload is refused --------------------------------


def test_upload_requires_auth(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    anon = http.cookiejar.CookieJar()
    body, ctype = _multipart({}, "file", "a.png", Png1x1, "image/png")
    code, raw = _http("POST", base + "/api/placeholders", jar=anon, raw=body)
    # a fresh jar with no control session -> 401/403
    assert code in (401, 403), "unauthenticated upload slipped through: %s" % code


# --- non-image uploads are rejected (400) -----------------------------------


def test_non_image_upload_rejected(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", payload={"password": "admin"}, jar=jar)
    body, ctype = _multipart({}, "file", "doc.pdf", b"%PDF-1.4 junk",
                             "application/pdf")
    # authenticated jar: the 400 (not 401) comes from the MIME check.
    code, raw = _http("POST", base + "/api/placeholders", jar=jar, raw=body)
    assert code == 400, "non-image upload should be rejected with 400, got %s" % code


# --- The ZAŚLEPKA panel lives on /control (merged dashboard) -----------------


def test_placeholder_panel_on_control(live_server):
    app, port = live_server
    # The legacy /control/list route was removed (V4) — now 404.
    code, _raw = _http("GET", "http://127.0.0.1:%d/control/list" % port)
    assert code == 404, code
    code, raw = _http("GET", "http://127.0.0.1:%d/control" % port)
    assert code == 200, code
    html = raw.decode("utf-8", "replace")
    for tok in ("PLACEHOLDER", "/api/placeholders"):
        assert tok in html, "placeholder panel token missing: %s" % tok
    # /control carries the merged admin dashboard directly.
    op_html = html
    for tok in ("PLACEHOLDER", "/api/placeholders"):
        assert tok in op_html, "placeholder panel missing from /control: %s" % tok
