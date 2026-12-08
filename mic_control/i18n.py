"""Interface language: Russian or English.

The texts in the code are Russian; `_()` gives the English one from lang_en.EN when the app speaks
English (or the Russian text itself if a translation is missing: tests/check_i18n.py looks for those).
Numbers follow the language too: 1,5 in Russian, 1.5 in English.
"""

import os

from .lang_en import EN

LANGUAGES = (("en", "English"), ("ru", "Русский"))      # each named in its own language
CODES = [code for code, _name in LANGUAGES]
_lang = "ru"


def system_language():
    """The desktop's language if the app speaks it, otherwise English."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        if value:
            return "ru" if value.split(":")[0].lower().startswith("ru") else "en"
    return "en"


def set_language(code):
    global _lang
    _lang = code if code in CODES else system_language()


def language():
    return _lang


def _(text):
    return EN.get(text, text) if _lang == "en" else text


def num(value, digits=1):
    """A number with `digits` decimals, written the way the language writes it."""
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if _lang == "ru" else text
