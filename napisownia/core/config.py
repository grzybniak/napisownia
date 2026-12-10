"""Configuration for Napisownia.

Loaded from environment variables (with optional .env file support). At runtime
nothing requires Internet — only local LAN access.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse


def _load_dotenv() -> None:
    """Best-effort .env loader (no external runtime dependency required)."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass


def _norm_prefix(raw: str) -> str:
    """Normalise a base path: trim whitespace, one leading "/", no trailing
    "/".  Returns "" for the empty string or a bare root ("/")."""
    raw = (raw or "").strip().strip("/")
    return "/" + raw if raw else ""


def _env_str(key: str, default: str = "") -> str:
    """Read an environment variable as a string."""
    return os.environ.get(key, default)


def _default_reader_url() -> str:
    """Default Reader URL: explicit NAPISOWNIA_READER_URL, else the current
    host:port (so the Reader QR points at this server when nothing is set)."""
    env = os.environ.get("NAPISOWNIA_READER_URL", "").strip()
    if env:
        return env
    host = os.environ.get("NAPISOWNIA_HOST", "0.0.0.0")
    port = os.environ.get("NAPISOWNIA_PORT", "8000")
    return f"http://{host}:{port}"


def _default_wifi_ssid() -> str:
    """Default WiFi SSID."""
    return os.environ.get("WIFI_SSID", "Napisownia")


def _default_wifi_password() -> str:
    """Default WiFi password."""
    return os.environ.get("WIFI_PASSWORD", "change-me")


@dataclass
class Settings:
    password: str = "admin"          # CONTROL panel password
    db_path: str = "./data/napisownia.db"
    host: str = "0.0.0.0"
    port: int = 8000
    session_secret: str = field(default="")
    session_ttl_seconds: int = 12 * 3600
    title: str = "Napisownia"   # title shown on display/reader screens
    max_slide_warning_chars: int = 220   # soft warning threshold in the editor
    # UI language: "pl" (Polish, default) or "en" (English).
    lang: str = "pl"
    # URL of the /display page; shown as a scannable QR code in /control.
    QRCODE_URL: str = ""
    # Optional custom payload for the QR (defaults to QRCODE_URL).
    QR_DATA: str = "https://napisownia.local/"
    # WiFi credentials for the /qrcode + /display QR panel.
    wifi_ssid: str = "Napisownia"
    wifi_password: str = "change-me"
    # External URL for the Reader QR (e.g. "http://192.168.1.50:8000").
    reader_url: str = ""
    # CORS policy for cross-origin sync UIs (comma-separated origins, or "*"
    # for any origin).  Only the read-only export + login endpoints are ever
    # called cross-origin, so an open default is acceptable; tighten for prod.
    cors_origins: str = "*"
    # Base path the app is served under (e.g. "/napisownia") so it can run
    # behind a reverse proxy on a sub-path.  Normalised: leading "/", no
    # trailing "/"; "" when served at the host root.  When empty, it is
    # derived from the QRCODE_URL path so one variable covers both.
    base_prefix: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv()
        port = int(os.environ.get("NAPISOWNIA_PORT", "8000"))
        pw = os.environ.get("NAPISOWNIA_PASSWORD", "admin")
        if pw == "admin":
             # warn once so the operator remembers to change it
             pass
        lang = os.environ.get("NAPISOWNIA_LANG", "pl").strip().lower()
        if lang not in ("pl", "en"):
            lang = "pl"
        qrcode_url = os.environ.get("NAPISOWNIA_QRCODE_URL", "")
        base_prefix = _norm_prefix(_env_str("NAPISOWNIA_BASE_PREFIX", ""))
        if not base_prefix:
            # Derive it from the QR / reader URL so a sub-path deployment
            # (http://HOST:PORT/napisownia) needs no extra variable.
            base_prefix = _norm_prefix(urlparse(qrcode_url).path)
        return cls(
            password=pw,
            db_path=os.environ.get("NAPISOWNIA_DB_PATH", "./data/napisownia.db"),
            host=os.environ.get("NAPISOWNIA_HOST", "0.0.0.0"),
            port=port,
            session_secret=os.environ.get("NAPISOWNIA_SESSION_SECRET", ""),
            session_ttl_seconds=int(os.environ.get("NAPISOWNIA_SESSION_TTL", str(12 * 3600))),
            title=os.environ.get("NAPISOWNIA_TITLE", "Napisownia"),
            lang=lang,
            QRCODE_URL=os.environ.get("NAPISOWNIA_QRCODE_URL", ""),
            QR_DATA=_env_str("QR_DATA", _default_reader_url()),
            reader_url=_env_str("READER_URL", ""),
            cors_origins=_env_str("NAPISOWNIA_CORS_ORIGINS", "*").strip() or "*",
            base_prefix=base_prefix,
            wifi_ssid=_env_str("WIFI_SSID", _default_wifi_ssid()),
            wifi_password=_env_str("WIFI_PASSWORD", _default_wifi_password()),
        )

    @property
    def qrcode_url(self) -> str:
        """QR payload: explicit QR_DATA if set, else QRCODE_URL."""
        return self.QR_DATA or self.QRCODE_URL

    @property
    def root(self) -> str:
        """Base path to prefix root-absolute links with ("" = host root)."""
        return self.base_prefix


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings
