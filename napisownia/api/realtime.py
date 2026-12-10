"""WebSocket router: broadcast presentation state to DISPLAY and READER clients.

The presentation service's ``apply()`` calls ``emit(old, new)`` on every
transition; we bridge that into the async Hub and send a granular event type
(song_changed / slide_changed / cover_changed / ...) with a full render payload.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..core.config import get_settings

router = APIRouter()

NA_ROOT_URL_ = get_settings().root
NA_ROOT_JS = (
    f"const NA_ROOT_URL = {json.dumps(NA_ROOT_URL_)};\n"
    "// Root-relative URLs below start from NA_ROOT_URL, so they also work\n"
    "// under a base path (NAPISOWNIA_BASE_PREFIX); at the host root it is ''.\n"
)


hub_ref = None
svc_ref = None

# Live connection counts per public WebSocket route.  Both /ws/display and
# /ws/reader share one Hub, but we track them separately so an operator can see
# how many projectors (/display) and phones (/reader) are connected.  Mutated
# only from the single asyncio event loop (increment on accept, decrement in
# the handler's `finally`), so no lock is needed.
counts = {"display": 0, "reader": 0, "control": 0}


def configure(hub, svc):
    global hub_ref, svc_ref
    hub_ref = hub
    svc_ref = svc


def diff_type(old, new) -> str:
    """Determine a granular event type by diffing old vs new state."""
    if old.song_id != new.song_id:
        return "song_changed"
    if old.slide_index != new.slide_index:
        return "slide_changed"
    if old.cover_enabled != new.cover_enabled:
        return "cover_changed"
    if old.qr_enabled != new.qr_enabled:
        return "qr_changed"
    if old.event_id != new.event_id:
        return "event_changed"
    if old.active_profile_id != new.active_profile_id:
        return "profile_changed"
    # G3: pending-selection changes (propose / cancel).  A *confirm* also moves
    # the active song, so it is already caught by the song_changed branch above;
    # what reaches here is a pure propose or cancel.
    if old.pending_song_id != new.pending_song_id or old.pending_event_id != new.pending_event_id:
        return "pending_changed"
    return "state_changed"


def make_emit():
    """Return an emit(old, new) callable that drives the async hub."""
    hub = hub_ref

    def emit(old, new):
        event_type = diff_type(old, new)
        hub.emit(event_type, (old, new))

    return emit


async def _pump(ws, q, mode: str = "display"):
    """Send the initial snapshot, then forward every queue message as JSON.

    mode="display" (default): data_uri (full-res) for projectors/readers.
    mode="control": thumb_url (small JPEG) for the operator panel.
    """
    await ws.send_json(
        {
            "type": "state_snapshot",
            "version": hub_ref.version,
            "payload": svc_ref.render_payload(mode=mode),
        }
    )
    while True:
        event_type, _pair = await q.get()
        await ws.send_json(
            {
                "type": event_type,
                "version": hub_ref.version,
                "payload": svc_ref.render_payload(mode=mode),
            }
        )


async def _handle(ws: WebSocket, name: str, mode: str = "display"):
    await ws.accept()
    counts[name] = counts.get(name, 0) + 1
    q = await hub_ref.subscribe()
    try:
        await _pump(ws, q, mode=mode)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        hub_ref.unsubscribe(q)
        counts[name] = max(0, counts[name] - 1)


# Display and Reader are public but read-only; each gets its own route so both
# paths are registered independently.
# /ws/display serves two distinct client kinds that both want the live payload:
# the real projector (/display, src=display) and the operator panel (/control,
# src=control — it mirrors the screen).  They are counted separately so the
# "projektor" stat is never inflated by the operator's own panel.
@router.websocket("/ws/display")
async def ws_display(ws: WebSocket):
    src = (ws.query_params.get("src") or "display").strip().lower()
    name = "control" if src == "control" else "display"
    mode = "control" if name == "control" else "display"
    await _handle(ws, name, mode=mode)


@router.websocket("/ws/reader")
async def ws_reader(ws: WebSocket):
    await _handle(ws, "reader")


# Operator-only liveness probe: how many /display and /reader clients are
# connected right now.  Reads the module-level counters maintained above.
@router.get("/api/stats")
def api_stats():
    return {
        "display": counts["display"],
        "reader": counts["reader"],
        "control": counts["control"],
        "total": counts["display"] + counts["reader"] + counts["control"],
    }
