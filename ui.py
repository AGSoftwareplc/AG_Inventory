"""Button labels with a small icon in front of the word, in one place for every page.

A button or a.btn whose English text starts with a known word (Save, Search, Print, Cancel...) gets an icon
before it and a colour by what it does: create / save green, delete / undo red, edit yellow, print / export blue,
search outline, Cancel / Back / Close grey outline (class "neutral"). Runs before the translation (i18n.py), which keeps
the icon and translates the words after it. Buttons whose text already starts with a sign (+, −, ⬆...) are left as they are.
"""
import re

from flask import g

# first word(s) of the English label -> (icon, kind). The kind gives the button its colour (style.css .act-*):
# ok = create / save (green), del = delete / undo (red), edit = change (yellow), out = print / export (blue),
# draft = save as draft (slate), find = search (outline), back = cancel / back (grey outline)
ACTIONS = [
    (('Save as draft', 'Save draft'), '✎', 'draft'),
    (('Save', 'Confirm', 'Complete', 'Approve', 'Record', 'Receive', 'Mark'), '✓', 'ok'),
    (('Search', 'Show', 'Find', 'Check'), '🔍', 'find'),
    (('Print',), '🖨', 'out'),
    (('Delete', 'Remove'), '🗑', 'del'),
    (('Edit', 'Change'), '✎', 'edit'),
    (('Cancel', 'Close', 'Back', 'All businesses'), None, 'back'),
    (('Reject',), '✕', 'del'),
    (('Deduct',), '−', 'del'),
    (('Add', 'New', 'Create', 'Register'), '+', 'ok'),
    (('Excel', 'Download', 'Export'), '⬇', 'out'),
    (('Import', 'Upload'), '⬆', 'out'),
    (('PDF',), '📄', 'out'),
    (('Send',), '➤', 'ok'),
    (('Reverse', 'Return', 'Restore', 'Reset', 'Write off', 'Suspend', 'Turn off'), '↩', 'del'),
    (('Reopen', 'Reactivate', 'Turn on'), '▶', 'ok'),
]
SIGNS = {'+': 'ok', '−': 'del', '⬆': 'out', '⬇': 'out', '←': 'back', '✕': 'back', '🖨': 'out'}  # labels that already start with a sign
BACK_ICONS = {'Back': '←', 'All businesses': '←'}
SKIP_CLASSES = {'x', 'pin', 'minibtn', 'pweye', 'helpbtn', 'glowbtn', 'noicon', 'morebtn'}

_BTN = re.compile(r'(<button\b[^>]*>|<a\b[^>]*\bclass="[^"]*\bbtn\b[^"]*"[^>]*>)(\s*)([^<\s][^<]*)(?=<)')
_CLASS = re.compile(r'\bclass="([^"]*)"')
_SKIP = re.compile(r'(<(?:script|style|textarea)\b.*?</(?:script|style|textarea)\s*>)', re.S | re.I)


def _action(text):
    """(icon or None, kind) for a button label, or None when it is not a known action."""
    if text[:1] in SIGNS:
        return None, SIGNS[text[:1]]
    for words, icon, kind in ACTIONS:
        for w in words:
            if text == w or text.startswith(w + ' ') or text.startswith(w + ':'):
                if kind == 'back':
                    icon = BACK_ICONS.get(w, '✕')
                return icon, kind
    return None


def _button(m):
    tag, space, text = m.group(1), m.group(2), m.group(3)
    cm = _CLASS.search(tag)
    classes = cm.group(1).split() if cm else []
    if SKIP_CLASSES & set(classes):
        return m.group(0)
    act = _action(text.strip())
    if not act:
        return m.group(0)
    icon, kind = act
    add = 'act-' + kind + (' neutral' if kind == 'back' else '')
    tag = (tag[:cm.start(1)] + cm.group(1) + ' ' + add + tag[cm.end(1):]) if cm else tag[:-1] + f' class="{add}">'
    if icon and text.strip()[:1].isalpha():
        return f'{tag}{space}<span class="bi" aria-hidden="true">{icon}</span> {text}'
    return f'{tag}{space}{text}'


def decorate(body):
    parts = _SKIP.split(body)
    for i in range(0, len(parts), 2):  # odd parts are <script>/<style>/<textarea> blocks: unchanged
        parts[i] = _BTN.sub(_button, parts[i])
    return ''.join(parts)


def init_app(app):
    # registered after i18n.init_app, so it runs before the translation (Flask runs after_request last-first)
    @app.after_request
    def button_icons(resp):
        if resp.mimetype != 'text/html' or resp.direct_passthrough or resp.status_code != 200:
            return resp
        resp.set_data(decorate(resp.get_data(as_text=True)))
        return resp
