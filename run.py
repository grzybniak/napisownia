#!/usr/bin/env python3
"""Napisownia launcher (run this with `python run.py` or `python -m napisownia`).

Starts the FastAPI server on NAPISOWNIA_HOST:NAPISOWNIA_PORT (default 0.0.0.0:8000).
"""

from __future__ import annotations

from napisownia.main import main

if __name__ == "__main__":
    main()
