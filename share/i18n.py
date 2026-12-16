"""Sunshift's words in the language of the desktop: the same catalogues and rules as the panel's I18n.js.

The language is the one picked in Omarchy (Setup > Language, `omarchy language`), which the shell keeps in
~/.config/omarchy/language; without that file the desktop speaks English, as Omarchy's shell does. The catalogues lie
in the plugin's i18n/ folder, keyed by the English text, with %1, %2 … for the values that go in. The program keeps
writing English where a machine reads it (status.json, `status`); its messages for people are put into the desktop's
language where they leave it: tr() for text made here, localize() for an English message made elsewhere.
"""
import json
import os
from pathlib import Path
import re

FOLDER = Path(__file__).resolve().parent.parent / 'i18n'
LANGUAGES = ('en', 'de')
_CODE = re.compile(r'^[a-z]{2,3}(-[A-Za-z]{2})?$')
_cache = {}


def language_file():
    """Where Omarchy keeps the language; OMARCHY_LANGUAGE_FILE moves it, as it does for the shell and omarchy-i18n."""
    override = os.environ.get('OMARCHY_LANGUAGE_FILE')
    if override:
        return Path(override)
    config = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    return Path(config) / 'omarchy' / 'language'


def language():
    """'de' or 'en': the desktop's language when Sunshift has words for it, else English."""
    try:
        code = language_file().read_text(encoding='utf-8').strip().splitlines()[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return 'en'
    if not _CODE.match(code):
        return 'en'
    base = code.split('-')[0].lower()
    return base if base in LANGUAGES else 'en'


def _read(name):
    path = FOLDER / f'{name}.json'
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    if name not in _cache or _cache[name][0] != stamp:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError):  # RecursionError: nested too deeply
            data = {}
        _cache[name] = (stamp, data if isinstance(data, dict) else {})
    return _cache[name][1]


def english():
    return _read('en')


def catalogue(lang=None):
    """English keys to the words of lang (the desktop's when not given), English below them."""
    lang = language() if lang is None else lang
    merged = dict(english())
    if lang != 'en':
        merged.update({k: v for k, v in _read(lang).items() if isinstance(v, (str, dict))})
    return merged


def pick(entry, count):
    """The plural form for count: English and German both say "one" for exactly 1."""
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return None
    try:
        one = abs(float(count)) == 1
    except (TypeError, ValueError):
        one = False
    form = entry.get('one') if one and isinstance(entry.get('one'), str) else entry.get('other')
    return form if isinstance(form, str) else None


def format_text(text, args=()):
    """%1, %2 … filled in, all in one pass, so a value that holds "%2" itself stays as it is."""
    def fill(m):
        i = int(m[1]) - 1
        return str(args[i]) if 0 <= i < len(args) else m[0]
    return re.sub(r'%(\d)', fill, str(text))


def translate(cat, key, args=(), count=None):
    value = pick(cat.get(key), (args[0] if args else 0) if count is None else count)
    return format_text(value if isinstance(value, str) and value else key, args)


def tr(key, *args, lang=None):
    """The text for key in the desktop's language, %1 … filled with args; a plural entry is chosen by args[0]."""
    return translate(catalogue(lang), key, args)


def tn(key, count, *args, lang=None):
    """Like tr, the plural form chosen by count."""
    return translate(catalogue(lang), key, args, count)


def _forms(key, eng):
    out = [key]
    entry = eng.get(key)
    if isinstance(entry, dict):
        out += [f for f in entry.values() if isinstance(f, str) and f not in out]
    return out


def localize(text, lang=None):
    """An English message in the desktop's language: the entry it is, or the entry with %1 … it matches (the one with
    the most fixed text when several do). Text no entry matches (another program's own output) stays as it is."""
    if not isinstance(text, str) or not text:
        return text
    cat = catalogue(lang)
    if text in cat:
        return translate(cat, text)
    eng = english()
    best, best_fixed = None, -1
    for key in cat:
        if '%' not in key:
            continue
        for form in _forms(key, eng):
            m = re.fullmatch(re.sub(r'%(\d)', '(.+?)', re.escape(form).replace(r'\%', '%')), text, re.S)
            if not m:
                continue
            fixed = len(re.sub(r'%\d', '', form))
            if fixed > best_fixed:
                order = [int(n) for n in re.findall(r'%(\d)', form)]
                args = [None] * max(order, default=0)
                for n, value in zip(order, m.groups(), strict=True):
                    args[n - 1] = value
                best, best_fixed = (key, args), fixed
    return translate(cat, best[0], best[1]) if best else text
