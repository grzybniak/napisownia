"""

Single source of truth: ``strings.py`` (a dict of ``{lang: {key: str}}``).
``render_page(html, lang)`` substitutes ``{{ KEY }}`` placeholders in a
pre-built HTML template with the string for the given language, and falls
back to Polish (with a warning) for missing keys.
"""

from __future__ import annotations

import logging
import re

from .strings import STRINGS

logger = logging.getLogger(__name__)

DEFAULT_LANG = "pl"
SUPPORTED_LANGS: tuple[str, ...] = ("pl", "en")

# Regex for the {{ key }} placeholder.  Key = word chars (Unicode, incl.
# diacritics like ś/ż) plus dot and hyphen — no spaces, so the regex never
# eats the surrounding HTML.
_PLACEHOLDER = re.compile(r"\{\{\s*([\w.-]+)\s*\}\}")


def t(lang: str, key: str) -> str:
    """Translate ``key`` into ``lang``; fall back to Polish (with a log)."""
    table = STRINGS.get(lang) or STRINGS[DEFAULT_LANG]
    text = table.get(key)
    if text is None:
        table = STRINGS[DEFAULT_LANG]
        text = table.get(key, f"[missing:{lang}:{key}]")
        logger.warning("i18n: missing key %r for lang %r (fell back to %r)", key, lang, DEFAULT_LANG)
    return text


def render_page(html: str, lang: str) -> str:
    """Render an HTML template, substituting every ``{{ key }}``.

    ``html`` is a Python string that may contain literal ``{{ key }}``
    placeholders.  This function does a single regex pass over the string,
    so it is safe for both small templates (login wall) and the big
    2400-line control HTML.
    """
    if lang not in SUPPORTED_LANGS:
        lang = DEFAULT_LANG
    table = STRINGS.get(lang) or STRINGS[DEFAULT_LANG]

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in table:
            logger.warning("i18n: key %r missing for lang %r", key, lang)
        return table.get(key, f"[missing:{lang}:{key}]")

    return _PLACEHOLDER.sub(_sub, html)


def available_langs() -> list[str]:
    return list(SUPPORTED_LANGS)
