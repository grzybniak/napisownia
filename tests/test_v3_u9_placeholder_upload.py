"""V3 U9 — placeholder upload: file type, size, write integrity, error handling.

Extends U7/U8 over a REAL uvicorn server:
- POST /api/placeholders already validates MIME allow-list + 8 MB size cap;
  U9 additionally verifies image signature (magic bytes) so a file mislabelled
  as an image is rejected with 400 before it corrupts the stored BLOB.
- The existing set-global-default flow must NOT delete the previous default;
  this test confirms the old BLOB survives after the new one is saved.
- Error handling: bad type / bad size / bad signature all yield 400 with a
  descriptive "detail" field.
"""
from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request

JSON = {"content-type": "application/json"}


# --- helpers ---------------------------------------------------------------

def _http(method, url, payload=None, jar=None, raw=None):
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


# tiny valid PNG (1×1 transparent, 68 bytes)
_PNG_1x1 = (
     bytes.fromhex(
           "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
           "890000000d49444154789c6360000000020000329462f2050000000049454e44"
           "ae426082"))


# ==========================================================================
# U9 test cases
# ==========================================================================


def test_placeholder_valid_png_accepted(live_server):
    """A real 1×1 PNG uploads successfully."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)

    body, ctype = _multipart(
        {"name": "test"}, "file", "test.png", _PNG_1x1, "image/png")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    resp = opener.open(req, timeout=5)
    assert resp.getcode() == 200, resp.getcode()
    out = json.loads(resp.read())
    assert out["id"], out
    assert out["mime"] == "image/png", out
    assert out["size"] == len(_PNG_1x1), out


def test_placeholder_wrong_type_rejected(live_server):
    """A text file with content-type application/text is rejected (400)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    text = b"This is certainly not an image."
    body, ctype = _multipart(
        {"name": "textfile"}, "file", "hello.txt", text, "text/plain")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        opener.open(req, timeout=5)
        raise AssertionError("expected 400, got 200")
    except urllib.error.HTTPError as e:
        assert e.code == 400, "wrong-type should be 400, got %d" % e.code
        detail = json.loads(e.read()).get("detail", "")
        assert "unsupported" in detail.lower(), detail


def test_placeholder_bad_signature_rejected(live_server):
    """
    Content-type says image/png, magic bytes say otherwise — rejected (400).
    This is the new U9 integrity check: the BLOB must start with the PNG
    signature, even if the MIME type is correct.
    """
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    # Fake "image": starts with text, claims image/png
    fake_png = b"This is not a real PNG at all."
    body, ctype = _multipart(
        {"name": "fake"}, "file", "fake.png", fake_png, "image/png")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        opener.open(req, timeout=5)
        raise AssertionError("expected 400 for bad signature, got 200")
    except urllib.error.HTTPError as e:
        assert e.code == 400, "bad-sig should be 400, got %d" % e.code
        detail = json.loads(e.read()).get("detail", "")
        assert "invalid image data" in detail, detail


def test_placeholder_too_large_rejected(live_server):
    """A file > 8 MB is rejected (400)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)
    # 8 MB + 1 of PNG-signature-prefixed junk
    large = bytes.fromhex("89504e470d0a1a0a") + b"\x00" * (8 * 1024 * 1024 + 1)
    body, ctype = _multipart(
        {"name": "large"}, "file", "large.png", large, "image/png")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        opener.open(req, timeout=5)
        raise AssertionError("expected 400 for >8 MB, got 200")
    except urllib.error.HTTPError as e:
        assert e.code == 400, "too-large should be 400, got %d" % e.code
        detail = json.loads(e.read()).get("detail", "")
        assert "too large" in detail.lower(), detail


def test_placeholder_set_default_does_not_delete_old(live_server):
    """U9 requirement: setting a new default does not drop the old BLOB.

    Upload two images, set the second as default, then confirm both are
    still retrievable via GET /api/placeholders/image/{id}.
    """
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    jar = http.cookiejar.CookieJar()
    _http("POST", base + "/api/auth/login",
          payload={"password": "admin"}, jar=jar)

    # --- two distinct uploads -------------------------------------------
    ids = []
    for label in ("first", "second"):
        body, ctype = _multipart(
            {"name": label}, "file", "bg.png", _PNG_1x1, "image/png")
        req = urllib.request.Request(
            base + "/api/placeholders",
            data=body, headers={"content-type": ctype}, method="POST")
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        out = json.loads(opener.open(req, timeout=5).read())
        ids.append(out["id"])
    img_first, img_second = ids[0], ids[1]
    assert img_first != img_second, ids

    # make img_second the global default
    _http("PUT", base + "/api/placeholders/default",
          payload={"image_id": img_second}, jar=jar)

    # --- both still retrievable ----------------------------------------
    for img_id in (img_first, img_second):
        code, raw = _http(
            "GET",
            base + "/api/placeholders/image/%d" % img_id,
            jar=jar)
        assert code == 200, "image %d should survive: %s" % (img_id, code)
        assert len(raw) == len(_PNG_1x1), "wrong size: %d" % len(raw)
        assert raw.startswith(bytes.fromhex("89504e47")), "not PNG"

    # GET /api/placeholders still lists both
    code, raw = _http("GET", base + "/api/placeholders", jar=jar)
    imgs = json.loads(raw)
    listed = {i["id"] for i in imgs}
    assert img_first in listed, "first image dropped after default change"
    assert img_second in listed, "second image dropped after default change"
    # verify default pointer moved
    defaults = [i for i in imgs if i.get("is_default")]
    assert len(defaults) == 1, defaults
    assert defaults[0]["id"] == img_second, defaults


def test_placeholder_upload_requires_auth(live_server):
    """Anonymous upload attempt is rejected (401/403)."""
    app, port = live_server
    base = "http://127.0.0.1:%d" % port
    anon = http.cookiejar.CookieJar()
    # no login — just try uploading
    body, ctype = _multipart(
        {"name": "x"}, "file", "x.png", _PNG_1x1, "image/png")
    req = urllib.request.Request(
        base + "/api/placeholders",
        data=body, headers={"content-type": ctype}, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(anon))
    try:
        opener.open(req, timeout=5)
        raise AssertionError("anonymous upload slipped through")
    except urllib.error.HTTPError as e:
        assert e.code in (401, 403), "expected 401/403, got %d" % e.code
