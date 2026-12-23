"""Mizan: start the web app, login and shared page setup.

Run for development:  python app.py
Run in the shop:      python serve.py   (uses the Waitress server)
"""
import gzip
import os
import secrets
import threading
import time

from flask import (Blueprint, Flask, abort, flash, g, make_response, redirect, render_template, request, send_file, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import core
import notify
import pgdb
import saas
from core import (BASE_DIR, audit, can, check_csrf, close_db, csrf_field, fmt_money, fmt_qty,
                  get_db, load_user, login_required, money_input, once_field, setting, tx)

auth = Blueprint('auth', __name__)

# Slow down password guessing: after 10 wrong passwords for one username from one address,
# that username is refused from that address for 15 minutes (kept in memory; a restart clears it).
MAX_FAILS, LOCK_SECONDS = 10, 15 * 60
COMPRESS_TYPES = {'text/html', 'text/css', 'text/javascript', 'application/javascript', 'application/json',
                  'application/manifest+json', 'image/svg+xml', 'text/plain', 'text/csv'}
_fails = {}
_fails_lock = threading.Lock()


def _recent_fails(key):
    now = time.time()
    with _fails_lock:
        times = [t for t in _fails.get(key, []) if now - t < LOCK_SECONDS]
        _fails[key] = times
        if not times:
            _fails.pop(key, None)
        return len(times)


def _add_fail(key):
    with _fails_lock:
        _fails.setdefault(key, []).append(time.time())


@auth.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET' and g.get('user'):
        # already logged in: go straight to the dashboard (or the page asked for)
        nxt = request.args.get('next', '')
        return redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else url_for('dash.index'))
    if request.method == 'POST':
        name = request.form.get('username', '').strip()
        key = (name.lower(), request.remote_addr)
        if _recent_fails(key) >= MAX_FAILS:
            flash('Too many wrong passwords. Wait 15 minutes and try again, or ask the administrator.', 'error')
            return render_template('login.html'), 429
        # find the user's business first: each business has its own database
        login = core.get_platform().execute('SELECT business_id FROM logins WHERE username=?', (name,)).fetchone()
        u = None
        if login and core.use_business(login['business_id']):
            u = get_db().execute('SELECT * FROM users WHERE username=?', (name,)).fetchone()
        if u and u['active'] and check_password_hash(u['password_hash'], request.form.get('password', '')):
            if g.business['approval'] == 'unverified':  # registered but never typed the e-mail code
                session.clear()
                session['verify_bid'] = login['business_id']
                flash(saas.login_block(g.business), 'error')
                return redirect(url_for('auth.register_verify'))
            blocked = saas.login_block(g.business)  # waiting for approval, not approved or suspended
            if blocked:
                flash(blocked, 'error')
                return render_template('login.html')
            with _fails_lock:
                _fails.pop(key, None)
            session.clear()
            session['uid'], session['bid'] = u['id'], login['business_id']
            g.user = u
            audit('login', u['username'])
            nxt = request.args.get('next', '')
            return redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else url_for('dash.index'))
        _add_fail(key)
        flash('Wrong username or password, or the account is deactivated.', 'error')
    return render_template('login.html')


# Self registration: a new business fills in the form on its own; it waits for AG Software to approve it.
SIGNUPS_PER_HOUR = 5  # from one address (kept in memory, like the password lockout)
_signups = {}


def _signup_code(p, name):
    """A short free business code made from the name, e.g. 'Selam Supermarket' -> SELAMS, SELAMS2..."""
    base = ''.join(ch for ch in name.upper() if ch.isascii() and ch.isalnum())[:6] or 'BIZ'
    code, n = base, 1
    while p.execute('SELECT 1 FROM businesses WHERE code=?', (code,)).fetchone():
        n += 1
        code = f'{base[:10 - len(str(n))]}{n}'
    return code


PHONE_RULE = 'Type a phone number we can call to activate your account, such as 0911 223344 or +251 911 223344.'
PASSWORD_RULES = ('At least 6 characters, with a capital letter, a small letter, a number and a symbol '
                  '(such as ! @ # $). It must not contain the username or the business name.')
WEAK_PARTS = ('password', 'passw0rd', 'qwerty', 'asdf', '1234', 'abcd', 'admin', 'welcome', 'letmein', 'mizan')


def strong_password(pw, username, business):
    """Self registration: the new administrator's password must be strong (it can see the whole business)."""
    low = pw.lower()
    if (len(pw) < 6 or not any(c.isupper() for c in pw) or not any(c.islower() for c in pw)
            or not any(c.isdigit() for c in pw) or all(c.isalnum() for c in pw)):
        raise core.RuleError('The password is too weak. ' + PASSWORD_RULES)
    words = [w for w in [username.lower()] + business.lower().split() if len(w) >= 3]
    if any(w in low for w in WEAK_PARTS + tuple(words)):
        raise core.RuleError('The password is too easy to guess. ' + PASSWORD_RULES)


@auth.route('/register', methods=['GET', 'POST'])
def register():
    if saas.settings().get('self_signup') != '1':
        flash('Registration is closed. Please contact AG Software PLC to open an account.', 'error')
        return redirect(url_for('auth.login'))
    f = request.form
    verify = notify.verify_on()
    if request.method == 'POST':
        notify.remove_old_unverified()
        now, ip = time.time(), request.remote_addr
        with _fails_lock:
            recent = [t for t in _signups.get(ip, []) if now - t < 3600]
            _signups[ip] = recent
        try:
            if f.get('website'):  # a hidden box that only robots fill in
                raise core.RuleError('Registration refused.')
            if len(recent) >= SIGNUPS_PER_HOUR:
                raise core.RuleError('Too many registrations from this connection. Please try again later.')
            name, phone, contact = f.get('name', '').strip(), f.get('phone', '').strip(), f.get('admin_name', '').strip()
            if not name or not phone or not contact:
                raise core.RuleError('Business name, phone and your full name are required.')
            if not core.phone_ok(phone):
                raise core.RuleError(PHONE_RULE)
            email = f.get('email', '').strip()
            if verify and ('@' not in email or '.' not in email.split('@')[-1]):
                raise core.RuleError('Type your e-mail address: we send a code to it to confirm the registration.')
            if not f.get('agree'):
                raise core.RuleError('Please read and agree to the Terms of Service, Privacy Policy and Security Policy.')
            if f.get('admin_password', '') != f.get('confirm', ''):
                raise core.RuleError('The two passwords are not the same.')
            strong_password(f.get('admin_password', ''), f.get('admin_username', '').strip(), name)
            p = core.get_platform()
            code = _signup_code(p, name)
            bid = core.create_business(name, code, f.get('admin_username', ''), contact, f.get('admin_password', ''),
                                       trial=False)
            p.execute('UPDATE businesses SET approval=? WHERE id=?', ('unverified' if verify else 'pending', bid))
            core.record_agreement(bid, f.get('admin_username', '').strip(), request.remote_addr)
            saas.set_offers(bid, f.get('offers'), f.get('admin_username', '').strip())
            reg = {k: f.get(k, '') for k in ('phone', 'email', 'tin', 'address', 'notes')}
            core.save_registration(bid, dict(reg, name=name, code=code, contact=contact))
            saas.log('signup', f"{code} {name} ({f.get('admin_username', '').strip()}, {phone})", bid)
            with _fails_lock:
                _signups.setdefault(ip, []).append(now)
            if verify:  # the e-mail must be confirmed with a code before AG Software sees the registration
                session['verify_bid'] = bid
                try:
                    notify.send_code(p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone())
                except core.RuleError as e:
                    flash(str(e), 'error')
                return redirect(url_for('auth.register_verify'))
            _registered(bid)
            return render_template('register_done.html', name=name, username=f.get('admin_username', '').strip(),
                                   s=saas.settings())
        except core.RuleError as e:
            flash(str(e), 'error')
    return render_template('register.html', f=f, rules=PASSWORD_RULES, verify=verify)


def _registered(bid, active=False):
    """A registration is ready for approval (or active already): tell AG Software by e-mail (if set up)."""
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    admin = core.get_platform().execute('SELECT username FROM logins WHERE business_id=? LIMIT 1',
                                        (bid,)).fetchone()
    notify.new_registration(bid, b['name'], b['code'], b['contact'], b['phone'], b['email'], b['address'],
                            admin['username'] if admin else '',
                            request.url_root.rstrip('/') + url_for('platform.business', bid=bid), active)
    return b, (admin['username'] if admin else '')


@auth.route('/register/verify', methods=['GET', 'POST'])
def register_verify():
    """Type the 6-digit code that was e-mailed to the business that registered itself."""
    bid = session.get('verify_bid')
    p = core.get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone() if bid else None
    if not b or b['approval'] != 'unverified':
        session.pop('verify_bid', None)
        return redirect(url_for('auth.login'))
    if request.method == 'POST':
        try:
            if request.form.get('resend'):
                notify.send_code(b)
                flash(f"A new code was sent to {b['email']}.", 'ok')
            elif notify.check_code(b, request.form.get('code', '')):
                session.pop('verify_bid', None)
                saas.log('signup_verified', b['email'], bid)
                auto = saas.settings().get('signup_manual') != '1'
                if auto:  # e-mail confirmed: active at once, the free trial starts today
                    saas.approve(p, bid)
                    saas.log('approve', 'automatic after e-mail code', bid)
                b, username = _registered(bid, auto)
                # plain text (not database text) so the sentences can be translated whole
                return render_template('register_done.html', name=str(b['name']), username=str(username),
                                       s=saas.settings(), active=auto, trial_days=str(saas.num('trial_days', 30)))
        except core.RuleError as e:
            flash(str(e), 'error')
        return redirect(url_for('auth.register_verify'))
    return render_template('register_verify.html', name=str(b['name']), email=str(b['email']), minutes=notify.CODE_MINUTES)


LEGAL_TITLES = {'terms': 'Terms of Service', 'privacy': 'Privacy Policy', 'security': 'Security Policy'}


def _company():
    """AG Software's name and contact, from Mizan Platform > Settings, for the legal pages."""
    from markupsafe import escape
    s = saas.settings()
    bits = [f'<b>{escape(s.get("company_name") or "AG Software PLC")}</b>']
    if s.get('company_address'):
        bits.append(str(escape(s['company_address'])))
    if s.get('company_phone'):
        bits.append('phone ' + str(escape(s['company_phone'])))
    if s.get('company_email'):
        e = escape(s['company_email'])
        bits.append(f'e-mail <a href="mailto:{e}">{e}</a>')
    return {'name': s.get('company_name') or 'AG Software PLC', 'contact': ', '.join(bits)}


def legal_args():
    return dict(co=_company(), version=core.LEGAL_VERSION, effective=core.LEGAL_EFFECTIVE, titles=LEGAL_TITLES)


@auth.route('/legal/<doc>')
def legal(doc):
    """Terms of Service, Privacy Policy and Security Policy: open to everyone, logged in or not."""
    if doc not in LEGAL_TITLES:
        abort(404)
    return render_template('legal/page.html', doc=doc, **legal_args())


@auth.route('/agree', methods=['GET', 'POST'])
@login_required
def agree():
    """Every user agrees to the current Terms, Privacy and Security Policy before using Mizan."""
    if g.user['agreed_version'] == core.LEGAL_VERSION:
        return redirect(url_for('dash.index'))
    if request.method == 'POST':
        if not request.form.get('agree'):
            flash('Tick the box to agree, or log out.', 'error')
        else:
            with tx() as db:
                db.execute("UPDATE users SET agreed_version=?, agreed_at=datetime('now','localtime') WHERE id=?",
                           (core.LEGAL_VERSION, g.user['id']))
                audit('terms_agreed', f'version {core.LEGAL_VERSION} from {request.remote_addr}', db)
            if g.user['role'] == core.ADMIN:
                saas.set_offers(g.business['id'], request.form.get('offers'), g.user['username'])
            nxt = session.pop('after_agree', '')
            return redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else url_for('dash.index'))
    return render_template('legal/agree.html', again=bool(g.user['agreed_version']),
                           is_admin=g.user['role'] == core.ADMIN, offers=saas.subscription_of(g.business['id'])[0]['offers_ok'], **legal_args())


@auth.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('auth.login'))


@auth.route('/password', methods=['GET', 'POST'])
@login_required
def password():
    if request.method == 'POST':
        cur, new = request.form.get('current', ''), request.form.get('new', '')
        if not check_password_hash(g.user['password_hash'], cur):
            flash('Current password is wrong.', 'error')
        elif new == cur:
            flash('Choose a password that is different from the current one.', 'error')
        elif len(new) < 6 or new != request.form.get('confirm'):
            flash('New password must be at least 6 characters and match the confirmation.', 'error')
        else:
            with tx() as db:
                db.execute('UPDATE users SET password_hash=?, must_change=0 WHERE id=?',
                           (generate_password_hash(new), g.user['id']))
                audit('password_change', g.user['username'], db)
            flash('Password changed.', 'ok')
            return redirect(url_for('dash.index'))
    return render_template('password.html')


@auth.route('/branch', methods=['POST'])
@login_required
def switch_branch():
    """Work in another branch (only one the user is assigned to)."""
    bid = request.form.get('branch', type=int)
    if any(b['id'] == bid for b in g.branches):
        session['branch'] = bid
    nxt = request.form.get('next', '')
    return redirect(nxt if nxt.startswith('/') and not nxt.startswith('//') else url_for('dash.index'))


@auth.route('/favicon.ico')
def favicon():
    # Browsers ask for /favicon.ico on their own; serve the app icon there too.
    return send_file(os.path.join(BASE_DIR, 'static', 'favicon.ico'), mimetype='image/x-icon', max_age=0)


@auth.route('/manifest.webmanifest')
def manifest():
    # lets phones install Mizan on the home screen (name, icon, colours)
    return send_file(os.path.join(BASE_DIR, 'static', 'manifest.webmanifest'),
                     mimetype='application/manifest+json', max_age=0)


@auth.route('/sw.js')
def service_worker():
    # served from the top of the site so it covers every page; online only, it keeps no data on the phone
    return send_file(os.path.join(BASE_DIR, 'static', 'sw.js'), mimetype='text/javascript', max_age=0)


@auth.route('/logo')
@login_required
def logo():
    path = core.logo_path()
    if not path:
        return ('', 404)
    # The browser keeps the logo and only asks "changed?" on each page (ETag): unchanged -> a tiny 304 reply,
    # instead of sending the whole picture with every page.
    kind = 'image/png' if path.lower().endswith('.png') else 'image/jpeg'
    return send_file(path, mimetype=kind, max_age=0, conditional=True, etag=True)


@auth.route('/help-text')
@login_required
def help_text():
    """The Help pop-up's manual, fetched when Help is first opened. Its link carries the manual's change time,
    language and add-ons (see help_src), so the browser keeps it and asks again only after a change."""
    resp = make_response(render_template('_help_am.html' if g.lang == 'am' else '_help.html'))
    if request.args.get('v'):
        resp.headers['Cache-Control'] = 'private, max-age=31536000'
    return resp


def help_src():
    name = '_help_am.html' if g.get('lang') == 'am' else '_help.html'
    try:
        v = int(os.path.getmtime(os.path.join(BASE_DIR, 'templates', name)))
    except OSError:
        v = 1
    return url_for('auth.help_text', v=v, lang=g.get('lang', 'en'), p=int(core.addon('projects')))


@auth.route('/manual')
@login_required
def manual():
    """The full user manual on one printable page (same text as the Help pop-up)."""
    return render_template('manual.html')


def low_stock_count():
    return get_db().execute('SELECT COUNT(*) FROM pv WHERE active=1 AND in_branch AND stock<=min_stock '
                            'AND min_stock>0').fetchone()[0]


def create_app(database=None, testing=False):
    app = Flask(__name__)
    _fails.clear()
    data_dir = os.path.join(BASE_DIR, 'data')
    os.makedirs(data_dir, exist_ok=True)
    key_file = os.path.join(data_dir, 'secret.key')
    if not os.path.exists(key_file):
        with open(key_file, 'w') as f:
            f.write(secrets.token_hex(32))
    with open(key_file) as f:
        secret = f.read().strip()
    app.config.update(
        SECRET_KEY=secret,
        # SQLite files in data/, or with AGINV_DATABASE_URL set, PostgreSQL schemas (pgdb.py)
        DATABASE=database or os.environ.get('AGINV_DB') or ('pg:shop' if pgdb.enabled() else os.path.join(data_dir, 'shop.db')),
        DATA_DIR=data_dir,
        BACKUP_DIR=os.path.join(BASE_DIR, 'backups'),
        TESTING=testing,
        LEGAL_GATE=not testing,   # ask users to agree to the Terms (tests turn it on where they check it)
        MAX_CONTENT_LENGTH=200 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        # set AGINV_HTTPS=1 when the app is reached through HTTPS (VPS / internet): the login cookie is then
        # never sent over plain http
        SESSION_COOKIE_SECURE=os.environ.get('AGINV_HTTPS') == '1',
        SEND_FILE_MAX_AGE_DEFAULT=0,  # browsers re-check CSS/JS, so updates show without clearing the cache
    )

    # CSS, scripts and pictures: each link carries the file's change time (?v=...), so a browser can keep
    # the file for a year without asking again, and still gets a changed file at once after an update
    static_dir = app.static_folder
    stamps = {}

    @app.url_defaults
    def static_version(endpoint, values):
        if endpoint == 'static' and 'filename' in values and 'v' not in values:
            name = values['filename']
            if name not in stamps:
                try:
                    stamps[name] = int(os.path.getmtime(os.path.join(static_dir, name)))
                except OSError:
                    return
            values['v'] = stamps[name]

    default_max_age = app.get_send_file_max_age
    app.get_send_file_max_age = lambda name: 31536000 if request.args.get('v') else default_max_age(name)
    core.backup_before_upgrade(app.config['DATABASE'], app.config['BACKUP_DIR'])
    # one small platform file lists the businesses; each business has its own database file
    app.config['PLATFORM_DB'] = ('pg:platform' if str(app.config['DATABASE']).startswith('pg:') else
                                 os.path.join(os.path.dirname(os.path.abspath(app.config['DATABASE'])), 'platform.db'))
    core.init_platform(app.config['PLATFORM_DB'], app.config['DATABASE'], app.config['BACKUP_DIR'])
    pgdb.close_idle()  # no open connection is carried into the worker processes a host may fork from here

    # Pages, CSS and scripts go out gzip-compressed (about a fifth of the size) to browsers that accept it:
    # on a slow mobile or shared-hosting connection the download is most of the waiting.
    # Registered before the translation step, so it runs after it (Flask runs these last-registered first).
    @app.after_request
    def compress(resp):
        if (resp.status_code != 200 or 'gzip' not in request.headers.get('Accept-Encoding', '')
                or resp.mimetype not in COMPRESS_TYPES or 'Content-Encoding' in resp.headers
                or resp.is_streamed and not resp.direct_passthrough):
            return resp
        resp.direct_passthrough = False  # static files are sent as a file: read them in
        data = resp.get_data()
        if len(data) < 1024:
            return resp
        resp.set_data(gzip.compress(data, compresslevel=5))
        resp.headers['Content-Encoding'] = 'gzip'
        resp.vary.add('Accept-Encoding')
        etag, weak = resp.get_etag()
        if etag and not weak:  # same content, other bytes: a weak tag (a browser's re-check still gets 304)
            resp.set_etag(etag, weak=True)
        return resp

    import admin, contacts, expenses, i18n, inventory, mizan_platform, products, projects, purchases, reports, sales, ui
    i18n.init_app(app)  # English / Amharic (lang/am.txt)
    ui.init_app(app)  # icons on buttons (runs before the translation)
    for bp in (auth, reports.dash, admin.bp, contacts.bp, expenses.bp, inventory.bp, mizan_platform.bp, products.bp,
               projects.bp, purchases.bp, reports.bp, sales.bp):
        app.register_blueprint(bp)

    app.teardown_appcontext(close_db)

    @app.after_request
    def safety_headers(resp):
        # other websites may not show Mizan inside a frame (click tricks), and browsers must not guess file types
        resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('Referrer-Policy', 'same-origin')
        return resp

    @app.before_request
    def before():
        if request.endpoint == 'static':
            return
        load_user()
        check_csrf()
        core.drop_kept()
        g.sub = saas.info(g.business) if g.user else None
        # subscription ended (after the grace days): the business can look, print and export, not record
        if g.sub and g.sub['read_only'] and request.method == 'POST' and request.endpoint not in saas.READ_ONLY_ALLOWED:
            flash('Your Mizan subscription has ended, so nothing new can be saved. '
                  'You can still view, print and export. Renew under Admin → Subscription.', 'error')
            return redirect(request.referrer or url_for('dash.index'))
        # a password reset to the default must be changed before anything else
        if g.user and g.user['must_change'] and request.endpoint not in ('auth.password', 'auth.logout', 'auth.logo'):
            flash('Your password was reset. Please choose a new password to continue.', 'error')
            return redirect(url_for('auth.password'))
        # the Terms of Service, Privacy and Security Policy must be agreed to (again after they change)
        if (g.user and app.config['LEGAL_GATE'] and g.user['agreed_version'] != core.LEGAL_VERSION
                and request.endpoint not in ('auth.agree', 'auth.legal', 'auth.logout', 'auth.logo', 'auth.password')):
            if request.method == 'GET':
                session['after_agree'] = request.full_path.rstrip('?')
            return redirect(url_for('auth.agree'))
        if g.user and not app.config['TESTING']:
            try:
                core.daily_backup()
            except Exception as e:  # never block the shop because of a backup problem
                app.logger.warning('Daily backup failed: %s', e)

    app.jinja_env.filters.update(money=fmt_money, qty=fmt_qty, num=core.fmt_num, money_input=money_input, signed=core.fmt_signed)
    app.jinja_env.globals.update(csrf=csrf_field, once=once_field, can=can, setting=setting, kept=core.kept,
                            units=core.units, addon=core.addon, help_src=help_src,
                            signup_open=lambda: saas.settings().get('self_signup') == '1')

    @app.context_processor
    def ctx():
        low = low_stock_count() if g.get('user') and can('inventory') else 0
        sub_bar = saas.banner(g.sub, g.user['role'] == core.ADMIN) if g.get('sub') else None
        return {'low_stock': low, 'currency': setting('currency'), 'sub_bar': sub_bar}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template('error.html', title='Not allowed',
                               msg='Your role does not have permission for this page.'), 403

    @app.errorhandler(404)
    def notfound(_e):
        return render_template('error.html', title='Not found', msg='This page does not exist.'), 404

    @app.errorhandler(400)
    def badreq(e):
        return render_template('error.html', title='Request refused', msg=e.description), 400

    return app


if __name__ == '__main__':
    create_app().run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
