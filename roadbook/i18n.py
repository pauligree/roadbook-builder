"""Language support for the text drawn in the PDF.

Uses the same files as the web app: webapp/static/locales/<code>.json (flat
key -> message, BCP 47 codes, {placeholders}, plural variants key_one /
key_other) and locales/index.json, which also says how a language writes
numbers ("decimal", "group"). The PDF messages are the keys starting "pdf.".
A missing key falls back to English, then to the key itself.

    from roadbook import i18n
    i18n.set_language("it")
    i18n.t("pdf.footer_left", code="T1", num=2, total=9)
    i18n.num(13.66, 1)            # "13,7"
"""
import json
from pathlib import Path

from roadbook.config import PROJECT_ROOT

LOCALE_DIR = PROJECT_ROOT / "webapp" / "static" / "locales"
FALLBACK = "en"

_lang = FALLBACK
_msgs = {}
_fallback = {}
_meta = {}


def _load(code):
    return json.loads((LOCALE_DIR / f"{code}.json").read_text(encoding="utf-8"))


def languages():
    """[{code, name, decimal?, group?}, ...] as listed in locales/index.json."""
    return json.loads((LOCALE_DIR / "index.json").read_text(encoding="utf-8"))


def is_available(code):
    return any(l["code"] == code for l in languages())


def set_language(code):
    """Switch the PDF language; unknown codes fall back to English."""
    global _lang, _msgs, _fallback, _meta
    if not _fallback:
        _fallback = _load(FALLBACK)
    meta = {l["code"]: l for l in languages()}
    _lang = code if code in meta else FALLBACK
    _meta = meta.get(_lang, {})
    _msgs = _fallback if _lang == FALLBACK else _load(_lang)
    return _lang


def language():
    return _lang


def t(key, **vars):
    """Message for `key`; `count=` selects the plural variant (one / other)."""
    if not _fallback:
        set_language(FALLBACK)
    k = key
    if "count" in vars:
        cat = "one" if vars["count"] == 1 else "other"
        for c in (f"{key}_{cat}", f"{key}_other"):
            if c in _msgs or c in _fallback:
                k = c
                break
    s = _msgs.get(k, _fallback.get(k, key))
    try:
        return s.format(**vars)
    except (KeyError, IndexError, ValueError):
        return s


def num(value, decimals=0, group=False):
    """Number with this language's decimal separator (and, with group=True,
    thousands separator): num(1234.5, 1, True) -> "1,234.5" / "1.234,5"."""
    if not _meta and not _fallback:
        set_language(FALLBACK)
    dec, grp = _meta.get("decimal", "."), _meta.get("group", ",")
    s = f"{value:,.{decimals}f}" if group else f"{value:.{decimals}f}"
    return s.replace(",", "\0").replace(".", dec).replace("\0", grp)
