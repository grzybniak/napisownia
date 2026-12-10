"""Domain-level tests: business rules without persistence."""
from napisownia.domain import (
    AppEvent,
    DisplayProfile,
    PresentationState,
    SlideType,
    Song,
)


def _song(n=3):
    s = Song(title="Test Song")
    for i in range(n):
        s.add_slide(f"slide {i}", SlideType.OTHER)
    s.id = 1
    return s


def test_song_order_and_types():
    s = _song(3)
    assert [x.text for x in s.slides] == ["slide 0", "slide 1", "slide 2"]
    assert s.slide_count == 3
    assert s.next_index(2) == 2      # clamps at last
    assert s.prev_index(0) == 0      # clamps at first
    assert s.next_index(1) == 2


def test_slidetype_polskie_aliases():
    assert SlideType.coerce("REFREN") == SlideType.CHORUS
    assert SlideType.coerce("zwrotka") == SlideType.VERSE
    assert SlideType.coerce("most") == SlideType.BRIDGE
    assert SlideType.coerce("??") == SlideType.OTHER


def test_select_song_resets_to_zero():
    s = _song(3)
    st = PresentationState(song_id=1, slide_index=2)
    st = st.select_song(s)
    assert st.song_id == 1
    assert st.slide_index == 0       # selecting always resets to first slide


def test_prev_next_and_home_end():
    s = _song(3)
    st = PresentationState(song_id=1, slide_index=0)
    st = st.next_slide(s)
    assert st.slide_index == 1
    st = st.next_slide(s)
    assert st.slide_index == 2
    st = st.next_slide(s)            # clamp
    assert st.slide_index == 2
    st = st.last_slide(s)
    assert st.slide_index == 2
    st = st.first_slide()
    assert st.slide_index == 0
    st = st.prev_slide(s)            # clamp
    assert st.slide_index == 0


def test_cover_does_not_change_state():
    _song(3)
    st = PresentationState(song_id=1, slide_index=2)
    st = st.set_cover(True)
    assert st.cover_enabled is True
    assert st.song_id == 1 and st.slide_index == 2
    st = st.toggle_cover()
    assert st.cover_enabled is False


def test_event_numbered_list():
    e = AppEvent(name="Niedziela 16.09")
    e.add_song(3, "Piosenka A")
    e.add_song(7, "Piosenka B")
    e.add_song(12, "Piosenka C")
    pairs = e.numbered_list
    numbers = [n for n, _ in pairs]
    assert numbers == [1, 2, 3]       # 1-based position
    assert pairs[0] == (1, "Piosenka A")


def test_event_move_reindex():
    e = AppEvent(name="E")
    for sid in (1, 2, 3):
        e.add_song(sid)
    e.move(0, +1)    # move first after second
    assert [x.song_id for x in e.songs] == [2, 1, 3]
    e.move(2, -1)    # move last before second
    assert [x.song_id for x in e.songs] == [2, 3, 1]


def test_display_profile_css():
    p = DisplayProfile(name="Projektor", aspect="16:9", font_size=80,
                       margin=30, line_height=1.5, alignment="center", width="100%")
    css = p.as_css()
    assert css["font-size"] == "80px"
    assert css["margin"] == "30px"
    assert css["line-height"] == "1.5"
    assert css["text-align"] == "center"
