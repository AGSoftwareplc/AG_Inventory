"""E-mail to AG Software when a business registers itself (Mizan Platform > Settings > E-mail).

Uses an ordinary mailbox (for example noreply@appmizan.org made in cPanel > Email Accounts) through
Python's own smtplib: no mail server of our own. Sending runs in the background, so a slow or wrong
mail setting never slows down or breaks a registration; failures are written to the platform log.
"""
import secrets
import smtplib
import ssl
import threading
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from flask import current_app, g
from werkzeug.security import check_password_hash, generate_password_hash

import core

# platform_settings keys (kept out of saas.SETTINGS so the main settings form never touches them)
MAIL_DEFAULTS = {
    'mail_on': '0',          # 1 = send an e-mail for each new self registration
    'mail_verify': '1',      # 1 = a business that registers must type a 6-digit code sent to its e-mail
    'mail_host': '',         # e.g. mail.appmizan.org
    'mail_port': '465',
    'mail_security': 'ssl',  # ssl (port 465), starttls (port 587) or none
    'mail_user': '',         # the full mailbox address, e.g. noreply@appmizan.org
    'mail_password': '',
    'mail_from': '',         # empty = the mailbox address
    'mail_to': '',           # who gets the e-mails; several addresses separated by commas
}
SECURITY = [('ssl', 'SSL (port 465)'), ('starttls', 'STARTTLS (port 587)'), ('none', 'None (port 25)')]


def mail_settings():
    import saas
    s = saas.settings()
    return {k: s.get(k, v) for k, v in MAIL_DEFAULTS.items()}


def save(form):
    """Save the e-mail box of Platform > Settings. An empty password box keeps the saved password."""
    v = {k: form.get(k, '').strip() for k in MAIL_DEFAULTS}
    v['mail_on'] = '1' if form.get('mail_on') else '0'
    v['mail_verify'] = '1' if form.get('mail_verify') else '0'
    if v['mail_security'] not in dict(SECURITY):
        v['mail_security'] = 'ssl'
    if not v['mail_port'].isdigit() or not 1 <= int(v['mail_port']) <= 65535:
        raise core.RuleError('The mail port must be a number such as 465 or 587.')
    for k in ('mail_user', 'mail_from'):
        if v[k] and '@' not in v[k]:
            raise core.RuleError('Write full e-mail addresses, such as noreply@appmizan.org.')
    if any('@' not in a for a in recipients(v['mail_to'])):
        raise core.RuleError('Write full e-mail addresses in "Send to", separated by commas.')
    if v['mail_on'] == '1' and not (v['mail_host'] and v['mail_user'] and recipients(v['mail_to'])):
        raise core.RuleError('To send e-mails, fill in the mail server, the mailbox and "Send to".')
    if v['mail_verify'] == '1' and not (v['mail_host'] and v['mail_user']):
        raise core.RuleError('To send codes, fill in the mail server and the mailbox.')
    p = core.get_platform()
    for k, val in v.items():
        if k == 'mail_password' and not val:
            continue  # left empty: keep the saved password
        p.execute('INSERT OR REPLACE INTO platform_settings(key, value) VALUES (?, ?)', (k, val))
    if form.get('mail_password_clear'):
        p.execute("INSERT OR REPLACE INTO platform_settings(key, value) VALUES ('mail_password', '')")
    g.pop('psettings', None)


def recipients(text):
    return [a.strip() for a in (text or '').replace(';', ',').split(',') if a.strip()]


def send(cfg, subject, body, to=None):
    """Send one plain-text e-mail now (to Send to, or to the given address). Raises on any problem."""
    to = recipients(to or cfg['mail_to'])
    if not (cfg['mail_host'] and cfg['mail_user'] and to):
        raise core.RuleError('The e-mail settings are not complete.')
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = cfg['mail_from'] or cfg['mail_user']
    msg['To'] = ', '.join(to)
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=(cfg['mail_user'].split('@')[-1] or None))
    msg.set_content(body)
    port, sec = int(cfg['mail_port'] or 465), cfg['mail_security']
    if sec == 'ssl':
        server = smtplib.SMTP_SSL(cfg['mail_host'], port, timeout=20, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(cfg['mail_host'], port, timeout=20)
    try:
        if sec == 'starttls':
            server.starttls(context=ssl.create_default_context())
        if cfg['mail_password']:
            server.login(cfg['mail_user'], cfg['mail_password'])
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:
            pass


def _send_and_log(app, cfg, subject, body, business_id):
    try:
        send(cfg, subject, body)
        action, details = 'mail_sent', f"{subject} -> {cfg['mail_to']}"
    except Exception as e:  # never let a mail problem reach the person registering
        action, details = 'mail_failed', f'{subject}: {type(e).__name__}: {e}'[:500]
    try:
        with app.app_context():
            core.get_platform().execute(
                'INSERT INTO platform_log(admin, business_id, action, details) VALUES (?,?,?,?)',
                ('', business_id, action, details))
    except Exception:
        app.logger.exception('Could not write the mail result to the platform log')


def new_registration(business_id, name, code, contact, phone, email, address, username, link, active=False):
    """Tell AG Software that a business registered itself. Returns at once; sends in the background."""
    cfg = mail_settings()
    if cfg['mail_on'] != '1':
        return
    subject = f"New Mizan {'business' if active else 'registration'}: {name}"
    body = ((f'A new business registered on Mizan Smart Business and confirmed its e-mail. It is active now and '
             f'its free trial has started.\n\n' if active else
             f'A new business registered on Mizan Smart Business and is waiting for your approval.\n\n') +
            f'Business:  {name} ({code})\nContact:   {contact}\nPhone:     {phone}\n'
            f'E-mail:    {email or "-"}\nAddress:   {address or "-"}\nUsername:  {username}\n\n'
            f"{'See it' if active else 'Check and approve it'} in Mizan Platform:\n{link}\n")
    app = current_app._get_current_object()
    if app.config.get('TESTING') and app.config.get('MAIL_INLINE', True):
        _send_and_log(app, cfg, subject, body, business_id)  # tests: same thread, so the result can be checked
    else:
        threading.Thread(target=_send_and_log, args=(app, cfg, subject, body, business_id), daemon=True).start()


# ---------------------------------------------------------------- e-mail check of a self registration
CODE_MINUTES = 15   # a code works this long
CODE_TRIES = 5      # wrong codes before a new one must be sent
CODE_SENDS = 5      # codes per registration
RESEND_SECONDS = 60
UNVERIFIED_HOURS = 24  # a registration never confirmed is removed after this, so its username can be used again


def verify_on():
    cfg = mail_settings()
    return cfg['mail_verify'] == '1' and bool(cfg['mail_host'] and cfg['mail_user'])


def _now():
    return datetime.now().replace(microsecond=0)


def send_code(b):
    """Send a new 6-digit code to the e-mail of a business that registered itself. Raises RuleError if it can't."""
    if b['verify_sends'] >= CODE_SENDS:
        raise core.RuleError('Too many codes were sent. Please contact AG Software PLC.')
    last = b['verify_sent_at']
    if last and (_now() - datetime.fromisoformat(last)).total_seconds() < RESEND_SECONDS:
        raise core.RuleError('Wait a minute before asking for a new code.')
    code = f'{secrets.randbelow(10 ** 6):06d}'
    try:
        send(mail_settings(), f'Your Mizan code: {code}',
             f'Hello {b["contact"]},\n\nYour code to confirm the registration of {b["name"]} on Mizan Smart Business is:\n\n'
             f'    {code}\n\nIt works for {CODE_MINUTES} minutes. If you did not register, ignore this e-mail.\n\n'
             f'AG Software PLC\n', to=b['email'])
    except Exception as e:
        core.get_platform().execute(
            "INSERT INTO platform_log(admin, business_id, action, details) VALUES ('', ?, 'mail_failed', ?)",
            (b['id'], f'code to {b["email"]}: {type(e).__name__}: {e}'[:500]))
        raise core.RuleError('We could not send the code to this e-mail address. Check the address, or try again later.')
    core.get_platform().execute(
        'UPDATE businesses SET verify_hash=?, verify_sent_at=?, verify_tries=0, verify_sends=verify_sends+1 WHERE id=?',
        (generate_password_hash(code), _now().isoformat(), b['id']))


def check_code(b, code):
    """True when the typed code is right (then the registration goes on to approval). Raises RuleError if not."""
    code = ''.join(c for c in (code or '') if c.isdigit())
    if not b['verify_hash'] or b['verify_tries'] >= CODE_TRIES:
        raise core.RuleError('Ask for a new code.')
    if (_now() - datetime.fromisoformat(b['verify_sent_at'])) > timedelta(minutes=CODE_MINUTES):
        raise core.RuleError('The code is too old. Ask for a new code.')
    p = core.get_platform()
    if not check_password_hash(b['verify_hash'], code):
        p.execute('UPDATE businesses SET verify_tries=verify_tries+1 WHERE id=?', (b['id'],))
        left = CODE_TRIES - b['verify_tries'] - 1
        raise core.RuleError(f'Wrong code. {left} tries left.' if left else 'Wrong code. Ask for a new code.')
    p.execute("UPDATE businesses SET approval='pending', verify_hash='', verify_tries=0 WHERE id=?", (b['id'],))
    return True


def remove_old_unverified():
    """Registrations whose e-mail was never confirmed: delete them after a day (they hold a code and username)."""
    p = core.get_platform()
    old = (_now() - timedelta(hours=UNVERIFIED_HOURS)).strftime('%Y-%m-%d %H:%M:%S')
    for b in p.execute("SELECT * FROM businesses WHERE approval='unverified' AND created_at < ?", (old,)).fetchall():
        try:
            core.delete_business(b['id'], b['code'])
        except Exception:
            current_app.logger.exception('Could not remove unverified registration %s', b['id'])
