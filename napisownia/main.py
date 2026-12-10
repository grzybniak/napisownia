"""Napisownia launch entry point.

Reads host/port from the environment (NAPISOWNIA_HOST / NAPISOWNIA_PORT,
defaults 0.0.0.0:8000) and runs the FastAPI app under uvicorn.

    python run.py
"""

from __future__ import annotations

import argparse
import os

import uvicorn
from fastapi import FastAPI

from .app import build_app
from .core.config import get_settings


def _create_app() -> FastAPI:
    """Factory used by uvicorn --reload (must be importable by path)."""
    return build_app(get_settings())


def main() -> None:
    parser = argparse.ArgumentParser(description="Napisownia server")
    parser.add_argument(
        "--reload",
        action="store_true",
        help="auto-reload on code changes (development)",
    )
    args = parser.parse_args()
    settings = get_settings()
    if args.reload:
        # uvicorn requires an import string (not a callable) for reload.
        os.environ.setdefault("NAPISOWNIA_HOST", settings.host)
        os.environ.setdefault("NAPISOWNIA_PORT", str(settings.port))
        uvicorn.run(
            "napisownia.main:_create_app",
            host=settings.host,
            port=settings.port,
            reload=True,
            reload_dirs=[os.path.dirname(os.path.abspath(__file__))],
        )
    else:
        uvicorn.run(
            _create_app(),
            host=settings.host,
            port=settings.port,
        )


# console-script entry point (pyproject.toml: napisownia = "napisownia.main:run")
run = main


if __name__ == "__main__":
    main()
