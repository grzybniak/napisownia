"""U16 i18n core tests.

Covers:
- t() translation with fallback
- render_page() placeholder substitution
- available_langs()
- config.lang default and env override
"""

from __future__ import annotations

from napisownia.core.config import Settings
from napisownia.core.i18n import available_langs, render_page, t
from napisownia.core.strings import STRINGS


def test_t_pl_default():
    assert t("pl", "common_save") == "Zapisz"
    assert t("pl", "panel_title") == "Panel operatora"
    assert t("pl", "display_next") == "Następny"


def test_t_en():
    assert t("en", "common_save") == "Save"
    assert t("en", "panel_title") == "Operator panel"
    assert t("en", "display_next") == "Next"


def test_t_missing_key_falls_back_to_pl():
    # Unknown key returns [missing:...] marker, not crash
    result = t("en", "no_such_key_xyz")
    assert "no_such_key_xyz" in result
    assert "missing" in result


def test_render_page_substitutes_placeholders():
    html = "<h1>{{ panel_title }}</h1><button>{{ common_save }}</button>"
    pl_out = render_page(html, "pl")
    en_out = render_page(html, "en")
    assert "Panel operatora" in pl_out
    assert "Zapisz" in pl_out
    assert "Operator panel" in en_out
    assert "Save" in en_out


def test_render_page_preserves_other_html():
    html = "<div class='x'>{{ common_save }}</div>"
    out = render_page(html, "pl")
    assert "<div class='x'>" in out
    assert "Zapisz" in out
    assert "{{" not in out  # no unsubstituted placeholders


def test_render_page_unknown_key_marker():
    html = "<span>{{ no_such_key }}</span>"
    out = render_page(html, "en")
    assert "no_such_key" in out
    assert "missing" in out


def test_available_langs():
    langs = available_langs()
    assert "pl" in langs
    assert "en" in langs
    assert len(langs) == 2


def test_config_lang_default_pl(tmp_path, monkeypatch):
    monkeypatch.delenv("NAPISOWNIA_LANG", raising=False)
    settings = Settings.from_env()
    assert settings.lang == "pl"


def test_config_lang_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NAPISOWNIA_LANG", "en")
    settings = Settings.from_env()
    assert settings.lang == "en"


def test_render_page_whitespace_around_key():
    html = "<p>{{ panel_title }}</p>"
    out = render_page(html, "pl")
    assert "Panel operatora" in out


# --- U16d/e: page-specific keys ---


def test_lst_keys_pl():
    assert t("pl", "lst_empty") == "Brak piosenek na tej playliście"
    assert t("pl", "lst_preview") == "Podgląd slajdu"


def test_lst_keys_en():
    assert t("en", "lst_empty") == "No songs in this playlist"
    assert t("en", "lst_preview") == "Slide preview"


def test_ie2_keys_pl():
    assert t("pl", "ie2_pl_desc") is not None


def test_ie2_keys_en():
    assert t("en", "ie2_pl_desc") is not None


def test_lst_confirm_keys_en():
    # These use single-quoted strings with embedded double quotes
    assert "{name}" in t("en", "lst_confirm_delete_list")
    assert "{name}" in t("en", "lst_confirm_delete_song")


def test_render_page_lst_placeholders():
    html = "<div>{{ lst_empty }}</div><span>{{ lst_preview }}</span>"
    pl_out = render_page(html, "pl")
    en_out = render_page(html, "en")
    assert "Brak piosenek na tej playliście" in pl_out
    assert "Podgląd slajdu" in pl_out
    assert "No songs in this playlist" in en_out
    assert "Slide preview" in en_out
    assert "{{" not in pl_out


def test_pl_en_key_sets_symmetric():
    """Every PL key has an EN counterpart and vice versa (prefix asymmetry guard)."""
    pl = set(STRINGS["pl"].keys())
    en = set(STRINGS["en"].keys())
    assert pl - en == set(), f"PL-only keys (missing EN translation): {sorted(pl - en)}"
    assert en - pl == set(), f"EN-only keys (missing PL translation): {sorted(en - pl)}"
