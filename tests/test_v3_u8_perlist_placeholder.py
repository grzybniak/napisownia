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


# V3 U8 — per-list (per-event) placeholder override.
#
#   resolution rule: list.custom_placeholder ?: global.default,
#   evaluated at display time (presentation._event_placeholder ->
#   catalog.resolve_event_placeholder).
#
# New pieces wired end-to-end over a REAL uvicorn server:
#    - catalog.set_list_placeholder / get_list_placeholder_id /
#      resolve_event_placeholder (custom ?: global)
#    - API:  PUT /api/events/{event_id}/placeholder  {image_id|null}
#    - GET   /api/events now carries "custom_placeholder"
#    - the display snapshot serves the per-list override when set,
#      and falls back to the global default when cleared.


def test_perlist_placeholder_overrides_global_default(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)

    # two events
    code, _ = _http("POST", base + "/api/events",
                    payload={"name": "KONCERT A"}, jar=jar)
    assert code == 200, code
    ev_a = json.loads(_http("POST", base + "/api/events", payload={"name": "KONCERT A"}, jar=jar)[1])["id"]
    ev_b = json.loads(_http("POST", base + "/api/events", payload={"name": "KONCERT B"}, jar=jar)[1])["id"]

    # upload two distinct placeholder images
    ids = []
    for label in ("GLOBAL bg", "LIST A bg"):
        body, ctype = _multipart({"name": label}, "file", "bg.png", Png1x1, "image/png")
        req = urllib.request.Request(base + "/api/placeholders",
                                   data=body, headers={"content-type": ctype},
                                   method="POST")
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        out = json.loads(opener.open(req, timeout=5).read())
        assert out.get("id"), out
        ids.append(out["id"])
    img_global, img_list = ids[0], ids[1]
    assert img_global != img_list, ids

    # make the first image the GLOBAL default
    code, _ = _http("PUT", base + "/api/placeholders/default",
                    payload={"image_id": img_global}, jar=jar)
    assert code == 200, "set global default: %s" % code

    # event B has no override -> falls back to the global default
    _http("POST", base + "/api/state/event", payload={"event_id": ev_b}, jar=jar)
    code, raw = _http("GET", base + "/api/display/snapshot")
    snap = json.loads(raw)
    assert snap["placeholder"] is not None, "global should show"
    assert snap["placeholder"]["id"] == img_global, snap["placeholder"]

    # --- the per-list override wins over the global default ---------------
    code, raw = _http("PUT", base + "/api/events/%d/placeholder" % ev_a,
                      payload={"image_id": img_list}, jar=jar)
    assert code == 200, "set per-list placeholder: %s %s" % (code, raw)
    assert json.loads(raw)["custom_placeholder"] == img_list, raw

    # GET /api/events now carries custom_placeholder
    code, raw = _http("GET", base + "/api/events", jar=jar)
    evs = {e["id"]: e for e in json.loads(raw)}
    assert evs[ev_a]["custom_placeholder"] == img_list, evs[ev_a]
    assert evs[ev_b]["custom_placeholder"] is None, evs[ev_b]

    # activate event A -> snapshot now serves the per-list override
    _http("POST", base + "/api/state/event", payload={"event_id": ev_a}, jar=jar)
    code, raw = _http("GET", base + "/api/display/snapshot")
    snap = json.loads(raw)
    ph = snap["placeholder"]
    assert ph is not None, "override should be shown"
    assert ph["id"] == img_list, "override must win over global: %s" % ph
    assert ph["id"] != img_global, ph

    # --- clearing the override falls back to the global default ---------
    code, _ = _http("PUT", base + "/api/events/%d/placeholder" % ev_a,
                    payload={"image_id": None}, jar=jar)
    assert code == 200, "clear per-list: %s" % code

    code, raw = _http("GET", base + "/api/display/snapshot")
    snap = json.loads(raw)
    ph = snap["placeholder"]
    assert ph is not None, "fallback to global"
    assert ph["id"] == img_global, "cleared override -> global: %s" % ph


# --- bad image id / bad event are rejected, not a crash ------------------


def test_perlist_placeholder_bad_image_rejected(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login", payload={"password": "admin"}, jar=jar)

    ev = json.loads(_http("POST", base + "/api/events",
                    payload={"name": "E"}, jar=jar)[1])["id"]

    # pointing at a non-existent image id -> 400
    code, raw = _http("PUT", base + "/api/events/%d/placeholder" % ev,
                      payload={"image_id": 999999}, jar=jar)
    assert code == 400, "bad image id should be 400, got %s %s" % (code, raw)

    # pointing at a non-existent event -> 400
    code, raw = _http("PUT", base + "/api/events/999999/placeholder",
                      payload={"image_id": 1}, jar=jar)
    assert code in (400, 404), "bad event should fail: %s %s" % (code, raw)


# --- the override is gated behind control auth ---------------------------


def test_perlist_placeholder_requires_auth(live_server):
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    anon = http.cookiejar.CookieJar()
    # no control session -> 401/403
    code, raw = _http("PUT", base + "/api/events/1/placeholder",
                      payload={"image_id": 1}, jar=anon)
    assert code in (401, 403), "unauth per-list set slipped through: %s" % code

