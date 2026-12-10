"""Smoke test: Persistence -> PresentationService over a real temp DB."""

import os
import tempfile

from napisownia.core.db import SlideTable, SongTable, init_db
from napisownia.services.presentation import PresentationService


def test_service_flow():
    with tempfile.TemporaryDirectory() as d:
        dbpath = os.path.join(d, "test.db")
        sm = init_db(dbpath)

        s = sm()
        tbl = SongTable(title="Piosenka testowa", author="Test")
        tbl.slides = [SlideTable(text="Slajd 1"), SlideTable(text="Slajd 2"), SlideTable(text="Slajd 3")]
        s.add(tbl)
        s.commit()
        s.close()

        svc = PresentationService(sm)
        assert svc.get_state().song_id is None

        svc.select_song(1)
        st = svc.get_state()
        assert st.song_id == 1
        assert st.slide_index == 0, "selecting a song must reset the slide to 0"

        svc.next()
        assert svc.get_state().slide_index == 1
        svc.next()
        svc.prev()
        assert svc.get_state().slide_index == 1

        svc.set_cover(True)
        assert svc.get_state().cover_enabled is True
        # cover must not change the current song or slide
        after = svc.get_state()
        assert after.song_id == 1 and after.slide_index == 1, "cover must not change state"

        # reload from a fresh service instance to confirm persistence
        svc2 = PresentationService(sm)
        reload = svc2.get_state()
        assert reload.song_id == 1 and reload.slide_index == 1 and reload.cover_enabled is True

        print("OK: select/next/prev/cover + persistence round-trip")


if __name__ == "__main__":
    test_service_flow()
