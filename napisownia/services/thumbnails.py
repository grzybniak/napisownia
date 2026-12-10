# Disk cache of derived thumbnails for placeholder images (zaslepki).
#
# The /control panel shows placeholder previews next to the playlist.
# Serving those previews as the *full* stored bytes (often large PNGs) is
# slow on a small page, so this module renders a small JPEG (width
# THUMB_WIDTH px) and caches it on disk next to the SQLite DB. The first
# render reads once from the DB; afterwards every request is a plain file
# serve, and the cache is invalidated when the image is updated or deleted.
#
# No extra dependencies: Pillow is used lazily and only when it is
# installed. When it is missing the thumbnail degrades to the original
# bytes at the route layer.
from __future__ import annotations

import io
import os
from pathlib import Path

# Thumbnail target width in pixels (the user asked for ~320 for the small
# /control ZASLEPKA panel). JPEG at q85 keeps the cached file small.
THUMB_WIDTH = 320
THUMB_JPEG_QUALITY = 85


def _base_dir() -> Path:
    """Directory the cache lives in: next to the configured SQLite DB.

    Falls back to ./data when no DB path is configured yet, so a fresh
    install with an empty env still gets a stable, host-side location.
    """
    from ..core.config import get_settings

    db = get_settings().db_path
    base = Path(db).parent
    return base if str(base) and str(base) != "." else Path("./data")


def cache_dir() -> Path:
    """The thumbnails/ subdirectory (created on demand)."""
    return _base_dir() / "thumbnails"


def thumb_path(image_id: int) -> Path:
    """Cache path for one image id: <base>/thumbnails/{id}.jpg."""
    return cache_dir() / ("%d.jpg" % image_id)


def render(data: bytes, mime: str):
    """Render `data` (an image) to a <= THUMB_WIDTH px JPEG.

    Returns (jpg_bytes, "image/jpeg") or None when the source is not an
    image we can downscale (non-image stubs) or Pillow is unavailable.
    Images smaller than THUMB_WIDTH are kept at their original size - the
    panel never upscales.
    """
    if mime not in ("image/png", "image/jpeg"):
        return None
    try:
        from PIL import Image
    except Exception:
        return None  # Pillow missing - the route falls back to the original
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        w, h = img.size
        if max(w, h) <= THUMB_WIDTH:
            size = (w, h)
        else:
            scale = THUMB_WIDTH / max(w, h)
            size = (max(1, round(w * scale)), max(1, round(h * scale)))
        img = img.convert("RGB").resize(size)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=THUMB_JPEG_QUALITY)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return None  # unreadable image - the route falls back


def ensure(image_id: int, data: bytes, mime: str, updated_at):
    """Get-or-build the cached thumbnail for one image row.

    Returns {"path": str(Path), "mime": str} when a usable cached JPEG is
    available, or None when the image must be served as its original bytes
    (stub color, non-image, or no Pillow).
    """
    path = thumb_path(image_id)
    try:
        if path.is_file():
            # Cache hit only when the cached file is no older than the DB
            # row's updated_at, so an in-place update never serves a stale
            # thumbnail.
            if updated_at is None or path.stat().st_mtime >= _parse_iso(updated_at):
                return {"path": path, "mime": "image/jpeg"}
            return None
    except OSError:
        pass
    rendered = render(data, mime)
    if rendered is None:
        return None
    out, mime_out = rendered
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jpg.part")
    tmp.write_bytes(out)
    os.replace(tmp, path)
    return {"path": path, "mime": mime_out}


def delete_thumbnail(image_id: int) -> bool:
    """Remove the cached thumbnail for one image id (no-op when absent)."""
    path = thumb_path(image_id)
    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        pass
    return False


def _parse_iso(value: str) -> float:
    """Parse a SQL ISO timestamp (YYYY-MM-DD HH:MM:SS[.ffffff]) to epoch."""
    from datetime import datetime

    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).timestamp()
        except ValueError:
            continue
    return 0.0
