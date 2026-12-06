"""English / Amharic.

The pages are written in English. lang/am.txt lists English texts with their Amharic, one per line:

    Dashboard = ዳሽቦርድ
    {} products at or below minimum stock. = {} ምርቶች ከዝቅተኛው ክምችት በታች ናቸው።
    0 = on credit == 0 = በዱቤ          (use == when the English itself has " = ")

{} stands for a changing part (a number, a name); it is copied over, and translated too when it is
itself a line in the file. When someone picks Amharic, each page's visible text (and its title,
placeholder and aria-label attributes) is looked up in the file just before the page is sent, so the
templates and the Python code stay in English. Text not in the file stays English. The file is read
again when it changes: edit it, save, and refresh the page. The help text has its own Amharic copy,
templates/_help_am.html.
"""
import html
import os
import re
from functools import lru_cache

from flask import Blueprint, g, redirect, request, url_for

LANGS = {'en': 'English', 'am': 'አማርኛ'}
COOKIE = 'lang'
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lang')

bp = Blueprint('lang', __name__)


@bp.route('/lang')
def switch():
    """The language list in the top bar and on the login page: remembered in this browser for a year."""
    code, nxt = request.args.get('to', ''), request.args.get('next', '')
    resp = redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else url_for('auth.login'))
    if code in LANGS:
        resp.set_cookie(COOKIE, code, max_age=365 * 24 * 3600, samesite='Lax', httponly=True)
    return resp


def current():
    code = request.cookies.get(COOKIE, 'en')
    return code if code in LANGS else 'en'


# ------------------------------------------------------------------ the translation file
_tables = {}  # lang -> (mtime, exact dict, [(regex, amharic with {}), ...])


def table(lang):
    path = os.path.join(DIR, lang + '.txt')
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}, []
    if lang not in _tables or _tables[lang][0] != mtime:
        exact, patterns = {}, []
        with open(path, encoding='utf-8-sig') as f:
            for line in f:
                line = line.strip()
                sep = ' == ' if ' == ' in line else ' = '  # use == when the English itself has " = "
                if not line or line.startswith('#') or sep not in line:
                    continue
                en, am = (' '.join(s.split()) for s in line.split(sep, 1))
                if not en or not am:
                    continue
                if '{}' in en:
                    rx = '^' + '(.+?)'.join(re.escape(p) for p in en.split('{}')) + '$'
                    patterns.append((re.compile(rx), am))
                else:
                    exact[en] = am
        # longer patterns first, so the most specific one wins
        patterns.sort(key=lambda p: -len(p[0].pattern))
        _tables[lang] = (mtime, exact, patterns)
        _text.cache_clear()
    return _tables[lang][1], _tables[lang][2]


_EDGE = re.compile(r'^([^\w(]*)(.*?)([^\w)]*)$', re.S)  # symbols and punctuation around the words


@lru_cache(maxsize=20000)
def _text(lang, s):
    """Translate one piece of text (already unescaped, trimmed); None when it is not in the file."""
    exact, patterns = table(lang)
    if s in exact:
        return exact[s]
    m = _EDGE.match(s)
    head, core_, tail = m.groups()
    if (head or tail) and core_ in exact:
        return head + exact[core_] + tail
    for rx, am in patterns:
        m = rx.match(s)
        if m:
            parts = iter(m.groups())
            return re.sub(r'\{\}', lambda _: _fill(lang, next(parts, '')), am)
    return None


def _fill(lang, part):
    t = _text(lang, part.strip()) if re.search('[A-Za-z]', part) else None
    return t if t is not None else part


def text(s, lang=None):
    """Translate a plain string (for code that builds text outside a page)."""
    lang = lang or current()
    if lang == 'en' or not re.search('[A-Za-z]', s or ''):
        return s
    t = _text(lang, ' '.join(s.split()))
    return s if t is None else t


# ------------------------------------------------------------------ whole pages
_SKIP = re.compile(r'(<(script|style|textarea|code|pre)\b.*?</\2\s*>)', re.S | re.I)
_NODE = re.compile(r'>([^<]+)<')
_ATTR = re.compile(r'\b(title|placeholder|aria-label|data-confirm)="([^"]*)"')
_OPTION = re.compile(r'<option(?![^>]*\bvalue=)([^>]*)>([^<]*)</option>', re.I)


def _node(lang, m):
    raw = m.group(1)
    if not re.search('[A-Za-z]', raw):
        return m.group(0)
    s = ' '.join(html.unescape(raw).split())
    t = _text(lang, s)
    if t is None:
        return m.group(0)
    lead = raw[:len(raw) - len(raw.lstrip())]
    trail = raw[len(raw.rstrip()):]
    return '>' + lead + html.escape(t, quote=False) + trail + '<'


def _attr(lang, m):
    s = ' '.join(html.unescape(m.group(2)).split())
    t = _text(lang, s) if re.search('[A-Za-z]', s) else None
    return m.group(0) if t is None else f'{m.group(1)}="{html.escape(t)}"'


def page(body, lang):
    """Translate a whole HTML page. Scripts, styles, typed text and codes are left as they are."""
    out = []
    for i, chunk in enumerate(_SKIP.split(body)):
        if i % 3 == 1:          # a skipped block (the split also returns its tag name: i % 3 == 2)
            out.append(chunk)
        elif i % 3 == 0:
            # an <option> without value= sends its text: keep sending the English
            chunk = _OPTION.sub(lambda m: f'<option value="{m.group(2)}"{m.group(1)}>{m.group(2)}</option>', chunk)
            chunk = _ATTR.sub(lambda m: _attr(lang, m), chunk)
            out.append(_NODE.sub(lambda m: _node(lang, m), chunk))
    return ''.join(out)


def init_app(app):
    app.register_blueprint(bp)

    @app.before_request
    def set_lang():
        g.lang = current()

    @app.after_request
    def translate(resp):
        lang = g.get('lang', 'en')
        if lang != 'en' and resp.mimetype == 'text/html' and not resp.direct_passthrough and resp.status_code != 304:
            resp.set_data(page(resp.get_data(as_text=True), lang))
        return resp

    app.jinja_env.globals.update(LANGS=LANGS)
