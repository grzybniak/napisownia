"""Runtime context: shared instances owned by one ASGI process/worker."""
from __future__ import annotations

from dataclasses import dataclass

from .api import realtime
from .core.db import init_db
from .services.hub import Hub
from .services.presentation import PresentationService


@dataclass
class SvcContext:
    sessionmaker: object
    hub: Hub
    service: PresentationService
    settings: object


def create_context(settings) -> SvcContext:
    sm = init_db(settings.db_path)
    hub = Hub()
     # __init__ loads the last state without broadcasting a spurious change to
     # late-joining clients, so we wire the emit bridge only after creation.
    service = PresentationService(sm, emit=None, config=settings)
    realtime.configure(hub, service)
    service._emit = realtime.make_emit()
    return SvcContext(sessionmaker=sm, hub=hub, service=service, settings=settings)
