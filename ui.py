"""Button labels with a small icon in front of the word, in one place for every page.

A button or a.btn whose English text starts with a known word (Save, Search, Print, Cancel...) gets an icon
before it, so each button is easy to recognise. Cancel / Back / Close buttons also get the class "neutral"
(grey outline), so the main action of a page stands out. Runs before the translation (i18n.py), which keeps
the icon and translates the words after it. Buttons whose text already starts with a sign (+, −, ⬆...) are left as they are.
"""
import re

from flask import g

ICONS = [  # first word(s) of the English label -> icon
    (('Save', 'Confirm', 'Complete', 'Approve', 'Record', 'Receive', 'Mark'), '✓'),
    (('Search', 'Show', 'Find', 'Check'), '🔍'),
    (('Print',), '🖨'),
    (('Delete', 'Remove'), '🗑'),
    (('Edit', 'Change'), '✎'),
    (('Cancel', 'Close', 'Reject'), '✕'),
    (('Back', 'All businesses'), '←'),
    (('Deduct',), '−'),
    (('Add', 'New', 'Create', 'Register'), '+'),
    (('Excel', 'Download', 'Export'), '⬇'),
    (('Import', 'Upload'), '⬆'),
    (('PDF',), '📄'),
    (('Send',), '➤'),
    (('Reverse', 'Return', 'Restore', 'Reset', 'Reopen', 'Reactivate', 'Write off'), '↩'),
    (('Suspend', 'Turn off'), '⏸'),
    (('Turn on',), '▶'),
]
NEUTRAL = ('Cancel', 'Back', 'Close', 'All businesses')
SKIP_CLASSES = {'x', 'pin', 'minibtn', 'pweye', 'helpbtn', 'glowbtn', 'noicon'}

_BTN = re.compile(r'(<button\b[^>]*>|<a\b[^>]*\bclass="[^"]*\bbtn\b[^"]*"[^>]*>)(\s*)([A-Z][^<]*)(?=<)')
_CLASS = re.compile(r'\bclass="([^"]*)"')
_SKIP = re.compile(r'(<(?:script|style|textarea)\b.*?</(?:script|style|textarea)\s*>)', re.S | re.I)


def _icon(text):
    for words, icon in ICONS:
        for w in words:
            if text == w or text.startswith(w + ' ') or text.startswith(w + ':'):
                return icon
    return None


def _button(m):
    tag, space, text = m.group(1), m.group(2), m.group(3)
    cm = _CLASS.search(tag)
    classes = cm.group(1).split() if cm else []
    if SKIP_CLASSES & set(classes):
        return m.group(0)
    icon = _icon(text.strip())
    if not icon:
        return m.group(0)
    if text.strip().startswith(NEUTRAL) and 'neutral' not in classes:
        tag = (tag[:cm.start(1)] + cm.group(1) + ' neutral' + tag[cm.end(1):]) if cm else \
            tag[:-1] + ' class="neutral">'
    return f'{tag}{space}<span class="bi" aria-hidden="true">{icon}</span> {text}'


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
