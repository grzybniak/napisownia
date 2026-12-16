from __future__ import annotations

"""Start-up migration: a pre-existing (pre-G3) SQLite file whose
presentation_state table lacks pending_song_id / pending_event_id must be
reconciled in place by init_db(), NOT crash on the first SELECT.

Reproduces the real-world failure: `no such column:
presentation_state.pending_song_id`, raised by
PresentationService.__init__ -> _load_from_db -> s.get(..., 1).
"""
import os
import sys

from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_stale_db(path: str) -> None:
    """Build a DB whose presentation_state table is the OLD shape: no
    pending_* columns — exactly what a file from before G3.1 looks like."""
    if os.path.exists(path):
        os.remove(path)
    eng = create_engine("sqlite:///" + path, connect_args={"check_same_thread": False})
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE presentation_state ("
                " id INTEGER NOT NULL, event_id INTEGER, song_id INTEGER, "
                "slide_index INTEGER NOT NULL DEFAULT 0, "
                "cover_enabled INTEGER NOT NULL DEFAULT 0, "
                "active_profile_id INTEGER)"
            )
        )
        # one pre-existing row, id must stay 1 (the single-row invariant)
        c.execute(text("INSERT INTO presentation_state (id, song_id, slide_index) VALUES (1, 5, 2)"))
    eng.dispose()


def test_migration_adds_missing_pending_columns(tmp_path):
    from sqlalchemy import inspect

    from napisownia.core.db import init_db

    db = str(tmp_path / "stale.db")
    _make_stale_db(db)

    init_db(db)  # must NOT raise

    eng = create_engine("sqlite:///" + db, connect_args={"check_same_thread": False})
    cols = {c["name"] for c in inspect(eng).get_columns("presentation_state")}
    assert "pending_song_id" in cols, "pending_song_id not migrated"
    assert "pending_event_id" in cols, "pending_event_id not migrated"
    # V12 (własny tekst ad-hoc): the two new columns must also be added in
    # place so an old DB upgrades without a fresh file
    assert "custom_text" in cols, "custom_text not migrated"
    assert "custom_text_on" in cols, "custom_text_on not migrated"
    eng.dispose()


def test_migration_preserves_row_and_loads_service(tmp_path):
    """After migration the service can construct (the original crash point)
    and the pre-existing row is preserved."""
    from napisownia.core.db import init_db

    db = str(tmp_path / "stale2.db")
    _make_stale_db(db)
    init_db(db)

    from napisownia.services.presentation import PresentationService

    svc = PresentationService(init_db(db), emit=None)  # this was the crash line
    st = svc.get_state()
    assert st.song_id == 5  # pre-existing row kept
    assert st.slide_index == 2
    assert st.pending_song_id is None


def test_migration_is_idempotent(tmp_path):
    """Running init_db twice adds nothing the second time and never errors."""
    from sqlalchemy import inspect

    from napisownia.core.db import init_db

    db = str(tmp_path / "idem.db")
    _make_stale_db(db)
    init_db(db)

    init_db(db)  # second pass: columns already present -> no DDL, no error
    eng = create_engine("sqlite:///" + db, connect_args={"check_same_thread": False})
    cols = [c["name"] for c in inspect(eng).get_columns("presentation_state")]
    assert cols.count("pending_song_id") == 1
    eng.dispose()
