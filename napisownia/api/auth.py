"""Authentication for the CONTROL panel.

A short, signed token is issued after a correct password and stored in an
`HttpOnly, SameSite=Lax` cookie. Only CONTROL mutations are gated; DISPLAY and
READER are public but read-only, so they can show the active state without any
credential. "Any logged-in user can control" — there are no per-operator roles.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request, Response, status

from ..core.config import get_settings

_TTL = get_settings().session_ttl_seconds
COOKIE = "np_session"


def _secret() -> str:
    base = get_settings().session_secret
    return base or hashlib.sha256(b"napisownia-default").hexdigest()


def issue_token() -> str:
    nonce = secrets.token_urlsafe(24)
    exp = int(time.time()) + _TTL
    payload = f"{nonce}:{exp}"
    sig = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{sig}"


def verify_raw_token(token: str | None) -> bool:
    if not token:
        return False
    try:
        payload, sig = token.rsplit(".", 1)
    except ValueError:
        return False
    expected = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        _nonce, exp = payload.split(":")
        if int(exp) < int(time.time()):
            return False
    except ValueError:
        return False
    return True


def login_ok(password: str) -> bool:
    # constant-time compare
    return secrets.compare_digest(str(password), get_settings().password)


def current_token(request: Request) -> str | None:
    """The CONTROL token for a request: the cookie, or a Bearer header.

    Browser tabs carry the cookie (same-origin); cross-origin sync clients
    (a second machine's UI calling over the internet) cannot receive the
    HttpOnly cookie and send ``Authorization: Bearer <token>`` instead.
    Both forms are accepted so the login-gated import endpoints work from
    either.
    """
    tok = request.headers.get("authorization", "")
    if tok.lower().startswith("bearer "):
        return tok[7:].strip() or None
    return request.cookies.get(COOKIE)


def is_control_logged_in(request: Request) -> bool:
    return verify_raw_token(current_token(request))


def require_control(request: Request, response: Response) -> None:
    """FastAPI dependency: 401 when CONTROL is not authenticated."""
    if not is_control_logged_in(request):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="login required")
