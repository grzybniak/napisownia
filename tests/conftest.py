"""Shared pytest fixtures for Napisownia E2E / integration tests.

`live_server` boots a REAL uvicorn server on a free port with an ISOLATED sqlite
DB (explicit Settings, so get_settings()'s module-global cache never leaks state
between builds), and yields (app, port). Transport is real: a live server, real
HTTP via urllib + a cookie jar, and (in WS tests) a real websockets client.
"""
from __future__ import annotations

import os
import socket
import threading
import time

import pytest
import uvicorn


@pytest.fixture(autouse=True)
def _test_db_isolation():
    """Force every test's DB to an isolated :memory: engine, regardless of test
    order.

    get_settings() in napisownia.core.config memoizes the first db_path it sees
    for the lifetime of the process.  Under pytest -n auto (xdist) the random
    per-worker test order means a fixture that only sets
    NAPISOWNIA_DB_PATH=:memory: AFTER get_settings() has already memoized the
    real ./data/napisownia.db ends up writing test rows (songs A/B/C, Msza,
    Zaślepka 1/2, stub color) into the PRODUCTION database.  This session-scoped
    autouse fixture pins :memory: and resets the memoized cache before any test
    runs, in every xdist worker, and restores the original env var / cache after.
    """
    import napisownia.core.config as cfg
    orig_env = os.environ.get("NAPISOWNIA_DB_PATH")
    orig_prefix = os.environ.get("NAPISOWNIA_BASE_PREFIX")
    orig_qrcode_url = os.environ.get("NAPISOWNIA_QRCODE_URL")
    orig_settings = cfg._settings
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    # The suite is written for the host root; a deployment prefix (from .env)
    # must not leak into tests that build the app via get_settings().
    #
    # The pop alone is NOT enough: Settings.from_env() calls _load_dotenv()
    # again (best-effort python-dotenv load), and the project .env file is
    # still present on disk with NAPISOWNIA_BASE_PREFIX=/napisownia.
    #
    # python-dotenv's load_dotenv() without args calls find_dotenv() which
    # walks UP from CWD and returns the FIRST .env it finds.  When pytest
    # runs from the project root, that is the PROJECT .env (not a tests-local
    # shadow), so the pop is ineffective: the re-load re-injects the prefix.
    #
    # The fix: set PYTHON_DOTENV_DISABLED=1 so the re-load is a no-op, and
    # set the env vars directly (empty strings = "no prefix / no QR URL").
    os.environ.pop("NAPISOWNIA_BASE_PREFIX", None)
    os.environ.pop("NAPISOWNIA_QRCODE_URL", None)
    _prev_disabled = os.environ.get("PYTHON_DOTENV_DISABLED")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["NAPISOWNIA_BASE_PREFIX"] = ""
    os.environ["NAPISOWNIA_QRCODE_URL"] = ""
    cfg._settings = None
    try:
        yield
    finally:
        # Restore the original env vars.
        if orig_env is None:
            os.environ.pop("NAPISOWNIA_DB_PATH", None)
        else:
            os.environ["NAPISOWNIA_DB_PATH"] = orig_env
        if orig_prefix is None:
            os.environ.pop("NAPISOWNIA_BASE_PREFIX", None)
        else:
            os.environ["NAPISOWNIA_BASE_PREFIX"] = orig_prefix
        if orig_qrcode_url is None:
            os.environ.pop("NAPISOWNIA_QRCODE_URL", None)
        else:
            os.environ["NAPISOWNIA_QRCODE_URL"] = orig_qrcode_url
        if _prev_disabled is None:
            os.environ.pop("PYTHON_DOTENV_DISABLED", None)
        else:
            os.environ["PYTHON_DOTENV_DISABLED"] = _prev_disabled
        cfg._settings = orig_settings


def free_port() -> int:
    """Get a free port, retrying until the port is actually available.

    socket.bind(127.0.0.1, 0) returns a port, but it may be taken by another
    process (a previous uvicorn daemon thread) before uvicorn binds it.
    Loop until the port is actually free. After 50 tries (2.5s), give up and
    return the last port — uvicorn will fail loudly rather than hang.
    """
    import time
    port = 0
    for _ in range(50):
        s = socket.socket()
        # uvicorn binds to 0.0.0.0:port, so free_port must bind to 127.0.0.1:0
        # to correctly detect if the port is already taken by a previous
        # uvicorn daemon thread.
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        time.sleep(0.05)
        s2 = socket.socket()
        s2.settimeout(0.25)
        try:
            s2.connect(("127.0.0.1", port))
            s2.close()
            # Port is taken (a previous uvicorn daemon thread still listens on
            # 0.0.0.0:port, which is reachable via 127.0.0.1:port) — try another.
            continue
        except (ConnectionRefusedError, OSError):
            # Port not yet bound — good, return it.
            s2.close()
            return port
    # Gave up — return the last port, let uvicorn fail loudly.
    return port


def run_uvicorn(app, host, port):
    # Use the app's _e2e_port if set, otherwise let uvicorn pick a free port.
    # uvicorn.Config(port=0) makes uvicorn bind to an ephemeral port (the OS
    # assigns a free port), so uvicorn never fails with "address already in
    # use" (a previous uvicorn daemon thread still listens on the port).
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning")
    uvicorn.Server(cfg).run()


@pytest.fixture()
def live_server(tmp_path):
    """Start a real uvicorn server on a real port; yield (app, port)."""
    import napisownia.app as appmod
    from napisownia.core.config import Settings

    db = os.fspath(tmp_path / "e2e.db")
    # Explicit Settings so this build never reuses the module-global config cache
    # (get_settings() memoizes the first db_path); otherwise a previous build's
    # presentation state leaks into this otherwise-fresh DB.
    app = appmod.build_app(Settings(db_path=db))
    app._e2e_port = free_port()

    t = threading.Thread(
        target=run_uvicorn, args=(app, "127.0.0.1", app._e2e_port), daemon=True)
    t.start()

    deadline = time.time() + 10    # wait for the listen socket to accept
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
