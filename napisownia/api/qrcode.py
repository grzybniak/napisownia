"""QR code page — WiFi data + reader link.

Serves an HTML page with two QR codes:
  1. WiFi credentials (SSID + password) in standard WIFI: format
  2. Link to /reader (current host + port)

Uses qrcode library + Pillow for QR generation.
"""
from __future__ import annotations

import base64
import io
import json
import os
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..core.config import get_settings
from ..core.i18n import render_page
from .display import NA_ROOT_URL_, _apply_prefix

# QR libraries — import fails gracefully (no crash on startup)
try:
    import qrcode  # noqa: F401
    from PIL import Image as PILImage  # noqa: F401

    HAS_QR = True
except ImportError:
    HAS_QR = False

# Default WiFi credentials (override with env vars if needed)
DEFAULT_SSID = os.getenv("NAPISOWNIA_WIFI_SSID", "Napisownia")
DEFAULT_PASSWORD = os.getenv("NAPISOWNIA_WIFI_PASSWORD", "change-me")
DEFAULT_TITLE = os.getenv("NAPISOWNIA_TITLE", "Napisownia")

router = APIRouter()

NA_ROOT_JS = (
    f"const NA_ROOT_URL = {json.dumps(NA_ROOT_URL_)};\n"
    "// Root-relative URLs below start from NA_ROOT_URL, so they also work\n"
    "// under a base path (NAPISOWNIA_BASE_PREFIX); at the host root it is ''.\n"
)



def _generate_qr_data(text: str) -> str:
    """Generate base64-encoded PNG QR code as data URI."""
    if not HAS_QR:
        return ""
    # Dynamic import to satisfy static type checker
    qr_module = globals().get('qrcode')
    if qr_module is None:
        return ""
    qr = qr_module.make(text)
    buffered = io.BytesIO()
    qr.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode("ascii")


def make_qr_data_uri(text: str) -> str:
    """Public wrapper: data-URI PNG QR for *text* (empty string when no
    qrcode library is installed). Used by render_payload for the /display
    QR mode."""
    b64 = _generate_qr_data(text)
    return ("data:image/png;base64," + b64) if b64 else ""


def make_wifi_qr_data_uri(ssid: str = "", password: str = "") -> str:
    """Generate a WiFi QR data URI (WIFI: format).
    Uses module-level defaults (DEFAULT_SSID / DEFAULT_PASSWORD) when no
    arguments given.  Returns "" when the qrcode library is not installed."""
    ssid = ssid or DEFAULT_SSID
    password = password or DEFAULT_PASSWORD
    wifi_str = f"WIFI:S:{ssid};T:none;P:{password};;"
    b64 = _generate_qr_data(wifi_str)
    return ("data:image/png;base64," + b64) if b64 else ""


def _wifi_qr(ssid: str, password: str) -> str:
    """Generate QR code string for WiFi connection."""
    # Standard WiFi QR format: WIFI:S:ssid;T:none;P:password;;
    wifi_str = f"WIFI:S:{ssid};T:none;P:{password};;"
    return _generate_qr_data(wifi_str)


@router.get("/qrcode", response_class=HTMLResponse)
async def qrcode_page(request: Request) -> HTMLResponse:
    """Serve an HTML page with two QR codes: WiFi + Reader."""
    if not HAS_QR:
        return HTMLResponse(
            content="<h1>QR library not installed</h1><p>Install qrcode and Pillow.</p>",
            status_code=500,
        )

    # Get base URL from request — or use explicit override
    env_reader_url = os.getenv("NAPISOWNIA_READER_URL", "").strip()
    root = get_settings().root
    if env_reader_url:
        # Explicit override (LAN IP the projector actually scans): the
        # external URL is served full, so the root prefix does NOT apply.
        base_url = env_reader_url.rstrip("/")
    else:
        scheme = request.url.scheme
        host = request.url.hostname
        port = request.url.port
        base_url = f"{scheme}://{host}:{port}" if port else f"{scheme}://{host}"

    # Reader QR points at {host}{root}/reader so a sub-path deployment
    # (e.g. behind /napisownia) scans to the proxied route, not the host root.
    reader_url = f"{base_url}{root}/reader"

    # Generate QR codes
    wifi_qr_data = _wifi_qr(DEFAULT_SSID, DEFAULT_PASSWORD)
    reader_qr_data = _generate_qr_data(reader_url)

    lang = get_settings().lang

    html = render_page(
        """<!DOCTYPE html>
<html lang="{{ lang }}">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{{ qr_page_title }}</title>
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      margin: 0; padding: 2rem;
      background: #1a1a2e; color: #e0e0e0;
    }
    h1 { text-align: center; margin-bottom: 2rem; color: #f0f0f0; }
    .qrcodes {
      display: flex; gap: 3rem; justify-content: center; flex-wrap: wrap;
    }
    .qr-card {
      background: #16213e; border: 2px solid #0f3460; border-radius: 12px;
      padding: 1.5rem; text-align: center; max-width: 300px;
    }
    .qr-card h2 { margin-top: 0; color: #e94560; font-size: 1.2rem; }
    .qr-card img { width: 200px; height: 200px; border-radius: 8px; }
    .qr-card p { color: #a0a0a0; font-size: 0.9rem; margin: 0.5rem 0; }
    .wifi-info { font-family: monospace; background: #0f3460; padding: 0.5rem;
                  border-radius: 4px; font-size: 0.85rem; word-break: break-all; }
    .chip {
      display: inline-flex; align-items: center; gap: 6px;
      background: #16213e; border: 1px solid #0f3460;
      border-radius: 16px; padding: 6px 14px;
      font-size: 13px; color: #e0e0e0;
    }
    .chip .dot {
      width: 8px; height: 8px; border-radius: 50%;
    }
  </style>
</head>
<body>
  <h1>{{ qr_page_title }}</h1>
  <p style="text-align:center;opacity:.6;margin-top:-1rem;margin-bottom:2rem;font-size:1.1rem">__TITLE__</p>
  <div class="qrcodes">
    <div class="qr-card">
      <h2>{{ qr_wifi_title }}</h2>
      <img src="data:image/png;base64,__WIFI_QR__" alt="WiFi QR">
      <div class="wifi-info">
        {{ qr_network }}: __SSID__<br>
        {{ qr_password }}: __PASSWORD__
      </div>
      <p>{{ qr_scan_wifi }}</p>
    </div>
    <div class="qr-card">
      <h2>{{ qr_reader_title }}</h2>
      <img src="data:image/png;base64,__READER_QR__" alt="Reader QR">
      <p class="wifi-info">__READER_URL__</p>
      <p>{{ qr_scan_reader }}</p>
    </div>
  </div>
  <div style="text-align:center;margin-top:2rem">
    <a href="{{NA_ROOT_URL}}/" class="chip" style="cursor:pointer;text-decoration:none;display:inline-block"><span class="dot" style="background:#e94560"></span>← {{ qr_home }}</a>
  </div>
</body>
</html>"""
        .replace("__TITLE__", escape(DEFAULT_TITLE))
        .replace("__WIFI_QR__", wifi_qr_data)
        .replace("__READER_QR__", reader_qr_data)
        .replace("__SSID__", escape(DEFAULT_SSID))
        .replace("__PASSWORD__", escape(DEFAULT_PASSWORD))
        .replace("__READER_URL__", escape(reader_url)),
        lang)
    return HTMLResponse(content=_apply_prefix(html, get_settings().root))
