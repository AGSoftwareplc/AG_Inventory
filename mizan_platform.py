"""Mizan Platform (/platform): where AG Software runs Mizan as a service.

A separate login for platform administrators (no shop pages). Five screens: Dashboard, Businesses
(with each business's subscription, limits and usage), Activity (usage counts, see activity.py), Payments (bank transfers and VAT invoices)
and Settings (price, VAT, trial, grace days, default limits, invoice details, administrators).
"""
from datetime import date, timedelta
from functools import wraps

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import activity
import core
import notify
import saas
from core import RuleError

bp = Blueprint('platform', __name__, url_prefix='/platform')


@bp.before_request
def load_admin():
    g.padmin = None
    aid = session.get('padmin')
    if aid:
        g.padmin = core.get_platform().execute('SELECT * FROM platform_admins WHERE id=? AND active=1',
                                               (aid,)).fetchone()


def platform_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.get('padmin'):
            return redirect(url_for('platform.login', next=request.path))
        return view(*a, **kw)
    return wrapped


@bp.context_processor
def waiting_badge():
    """Number of self-registered businesses waiting for approval, shown on the Dashboard link."""
    if not g.get('padmin'):
        return {}
    n = core.get_platform().execute("SELECT COUNT(*) FROM businesses WHERE approval='pending'").fetchone()[0]
    return {'waiting_count': n or 0}


@bp.app_template_filter('mb')
def mb_filter(n):
    return saas.mb(n)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET' and g.get('padmin'):
        # already logged in to Mizan Platform: go straight to its dashboard
        nxt = request.args.get('next', '')
        return redirect(nxt if nxt.startswith('/platform') else url_for('platform.dashboard'))
    if request.method == 'POST':
        p = core.get_platform()
        a = p.execute('SELECT * FROM platform_admins WHERE username=? AND active=1',
                      (request.form.get('username', '').strip(),)).fetchone()
        if a and check_password_hash(a['password_hash'], request.form.get('password', '')):
            session.clear()
            session['padmin'] = a['id']
            p.execute("UPDATE platform_admins SET last_login=datetime('now','localtime') WHERE id=?", (a['id'],))
            g.padmin = a
            saas.log('login', request.remote_addr or '')
            nxt = request.args.get('next', '')
            return redirect(nxt if nxt.startswith('/platform') else url_for('platform.dashboard'))
        flash('Wrong username or password.', 'error')
    return render_template('login.html', platform=True)


@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('platform.login'))


def all_businesses():
    """Every business with its subscription state (no usage: that opens each business's data)."""
    rows = []
    for b in core.get_platform().execute('SELECT * FROM businesses ORDER BY name').fetchall():
        rows.append(dict(b, **saas.info(b)))
    return rows


# ---------------------------------------------------------------- dashboard
@bp.route('/')
@platform_required
def dashboard():
    rows = all_businesses()
    counts = {s: 0 for s in saas.STATES}
    for b in rows:
        counts[b['state']] += 1
    t = date.today()
    this_m = t.replace(day=1)
    last_m = (this_m - timedelta(days=1)).replace(day=1)
    p = core.get_platform()
    revenue = {'this': [0, 0, 0], 'last': [0, 0, 0]}
    for r in p.execute("SELECT * FROM payments WHERE status='confirmed' AND confirmed_at >= ?", (last_m.isoformat(),)):
        key = 'this' if (r['confirmed_at'] or '')[:10] >= this_m.isoformat() else 'last'
        for i, col in enumerate(('amount', 'vat', 'total')):
            revenue[key][i] += r[col]
    pending = p.execute("SELECT y.*, b.name FROM payments y JOIN businesses b ON b.id=y.business_id "
                        "WHERE y.status='pending' ORDER BY y.id").fetchall()
    soon = [b for b in rows if b['state'] in ('Active', 'Due soon') and b['days_left'] is not None
            and b['days_left'] <= 14]
    trials = [b for b in rows if b['state'] == 'Trial' and b['days_left'] <= 14]
    ended = [b for b in rows if b['state'] in ('Grace', 'Read-only')]
    waiting = sorted((b for b in rows if b['state'] == 'Waiting approval'), key=lambda b: b['created_at'])
    for lst in (soon, trials, ended):
        lst.sort(key=lambda b: b['end'])
    return render_template('platform/dashboard.html', counts=counts, total=len(rows), revenue=revenue,
                           pending=pending, soon=soon, trials=trials, ended=ended, waiting=waiting, this_m=this_m, last_m=last_m)


# ---------------------------------------------------------------- businesses
@bp.route('/businesses', methods=['GET', 'POST'])
@platform_required
def businesses():
    if request.method == 'POST':
        f = request.form
        try:
            if not core.phone_ok(f.get('phone', '')):
                raise RuleError('Type the business phone number (9 to 15 digits): it is needed to contact them for activation.')
            bid = core.create_business(f.get('name', ''), f.get('code', ''), f.get('admin_username', ''),
                                       f.get('admin_name', ''), f.get('admin_password', ''), trial=bool(f.get('trial')))
            core.get_platform().execute('UPDATE businesses SET phone=?, email=?, contact=? WHERE id=?',
                                        (f.get('phone', '').strip(), f.get('email', '').strip(),
                                         f.get('admin_name', '').strip(), bid))
            saas.log('business_create', f"{f.get('code', '').upper()} {f.get('name', '')}", bid)
            flash(f"Business created. Its administrator logs in to Mizan as {f.get('admin_username', '').strip()}.", 'ok')
            return redirect(url_for('platform.business', bid=bid))
        except RuleError as e:
            return core.fail(e, 'platform.businesses')
    q, st = request.args.get('q', '').strip().lower(), request.args.get('state', '')
    rows = []
    for b in all_businesses():
        if q and q not in f"{b['name']} {b['code']} {b['phone']} {b['email']}".lower():
            continue
        if st and b['state'] != st:
            continue
        b.update(usage=saas.usage(b), lim={k: saas.limit(b, k) for k in ('users', 'branches', 'storage_mb')})
        rows.append(b)
    return render_template('platform/businesses.html', rows=rows, q=q, st=st, states=saas.STATES)


@bp.route('/businesses/<int:bid>', methods=['GET', 'POST'])
@platform_required
def business(bid):
    p = core.get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        abort(404)
    if request.method == 'POST':
        f, what = request.form, request.form.get('what')
        try:
            if what == 'profile':
                v = core.save_registration(bid, f)
                saas.log('business_profile', f"{v['code']} {v['name']}", bid)
                flash('Business registration saved.', 'ok')
            elif what == 'subscription':
                end = f.get('end_date', '').strip()
                if end and not saas.day(end):
                    raise RuleError('The end date is not a valid date.')
                price = f.get('price', '').strip()
                price = core.parse_money(price, 'Price per month') if price else None
                p.execute('UPDATE businesses SET end_date=?, trial=?, price=? WHERE id=?',
                          (end or None, 1 if f.get('trial') else 0, price, bid))
                saas.log('subscription_change', f"end={end or 'none'} trial={1 if f.get('trial') else 0} "
                                                f"price={core.fmt_money(price) if price is not None else 'default'}", bid)
                flash('Subscription saved.', 'ok')
            elif what == 'extend':
                days = int(f.get('days') or 0)
                if days < 1 or days > 400:
                    raise RuleError('Extend by 1 to 400 days.')
                start = max(saas.day(b['end_date']) or date.today(), date.today() - timedelta(days=1))
                end = start + timedelta(days=days)
                p.execute('UPDATE businesses SET end_date=? WHERE id=?', (end.isoformat(), bid))
                saas.log('extend', f'{days} days to {end.isoformat()} (free)', bid)
                flash(f'End date moved to {end:%d %b %Y} (no payment).', 'ok')
            elif what == 'limits':
                vals = []
                for k in ('max_users', 'max_branches', 'max_storage_mb'):
                    v = f.get(k, '').strip()
                    if v and not v.isdigit():
                        raise RuleError('Limits are whole numbers: empty = the default, 0 = no limit.')
                    vals.append(int(v) if v else None)
                p.execute('UPDATE businesses SET max_users=?, max_branches=?, max_storage_mb=? WHERE id=?',
                          vals + [bid])
                saas.log('limits', f'users={vals[0]} branches={vals[1]} storage_mb={vals[2]}', bid)
                flash('Limits saved.', 'ok')
            elif what == 'addons':
                on = 1 if f.get('addon_projects') else 0
                if on != b['addon_projects']:
                    p.execute('UPDATE businesses SET addon_projects=? WHERE id=?', (on, bid))
                    saas.log('addon', f"Projects & orders {'on' if on else 'off'}", bid)
                flash('Projects & orders add-on is ' + ('on: the next payment includes its price.' if on else
                      'off. The business\'s projects, proposals and orders are kept, only hidden.'), 'ok')
            elif what in ('approve', 'reject'):
                if not b['approval'] or (what == 'reject' and b['approval'] == 'rejected'):
                    raise RuleError('This business is already approved.' if not b['approval'] else 'Already rejected.')
                (saas.approve if what == 'approve' else saas.reject)(p, bid)
                saas.log(what, f.get('reason', '').strip(), bid)
                flash(f"{b['name']} approved: its administrator can log in now and the free trial has started."
                      if what == 'approve' else f"{b['name']} rejected: nobody can log in to it.", 'ok')
            elif what in ('suspend', 'unsuspend', 'deactivate', 'reactivate'):
                if what in ('suspend', 'unsuspend'):
                    p.execute('UPDATE businesses SET suspended=? WHERE id=?', (1 if what == 'suspend' else 0, bid))
                else:
                    p.execute('UPDATE businesses SET active=? WHERE id=?', (0 if what == 'deactivate' else 1, bid))
                saas.log(what, f.get('reason', '').strip(), bid)
                flash({'suspend': 'Business suspended: nobody can log in until you reactivate it.',
                       'unsuspend': 'Business can log in again.',
                       'deactivate': 'Business deactivated. Its data is kept.',
                       'reactivate': 'Business reactivated.'}[what], 'ok')
            elif what == 'delete':
                d = core.delete_business(bid, f.get('confirm_code', ''))
                saas.log('business_delete', f"{d['code']} {d['name']} (users freed: {', '.join(d['users']) or 'none'})",
                         bid)
                flash(f"Business {d['code']} {d['name']} deleted. Its code and usernames can be used again.", 'ok')
                return redirect(url_for('platform.businesses'))
            elif what == 'payment':
                pid = saas.add_payment(bid, f.get('paid_on', ''), int(f.get('months') or 0), f.get('reference', ''),
                                       f.get('method', 'Bank transfer'), f.get('note', ''), g.padmin['username'])
                inv, end = saas.confirm_payment(pid, admin=g.padmin['username'])
                saas.log('payment', f'{inv} paid to {end.isoformat()}', bid)
                flash(f'Payment recorded: invoice {inv}. Paid until {end:%d %b %Y}.', 'ok')
            return redirect(url_for('platform.business', bid=bid))
        except ValueError:
            return core.fail('Enter whole numbers.', 'platform.business', bid=bid)
        except RuleError as e:
            return core.fail(e, 'platform.business', bid=bid)
    pays = p.execute('SELECT * FROM payments WHERE business_id=? ORDER BY id DESC', (bid,)).fetchall()
    logs = p.execute('SELECT * FROM platform_log WHERE business_id=? ORDER BY id DESC LIMIT 30', (bid,)).fetchall()
    i = saas.info(b)
    lim = {k: saas.limit(b, k) for k in ('users', 'branches', 'storage_mb')}
    return render_template('platform/business.html', b=b, i=i, u=saas.usage(b), lim=lim, pays=pays, logs=logs,
                           s=saas.settings(), today=date.today().isoformat(), base=saas.base_price(b),
                           addons=saas.addons_of(b), why=core.business_activity(bid),
                           due=saas.amounts(saas.price_of(b), 1))


# ---------------------------------------------------------------- payments and invoices
@bp.route('/activity')
@platform_required
def business_activity():
    """How each business uses Mizan (counts only) and a simple suggestion for each."""
    show = request.args.get('show', '')
    return render_template('platform/activity.html', rows=activity.rows(all_businesses(), show), show=show)


@bp.route('/businesses/<int:bid>/remind', methods=['GET', 'POST'])
@platform_required
def remind(bid):
    """A friendly reminder for a business that is not active: check the text, then e-mail, SMS or copy it."""
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        abort(404)
    b = dict(b, **saas.info(b))
    why = activity.stage(b, activity.summary(b)) if b['state'] in activity.WORKING else ''
    last, cfg = activity.last_reminder(bid), notify.mail_settings()
    if b['reminders_off'] or not why:
        flash('This business does not want reminders.' if b['reminders_off'] else 'This business does not need a reminder now.', 'error')
        return redirect(url_for('platform.business_activity'))
    if request.method == 'POST':
        f, how = request.form, request.form.get('how')
        try:
            if last[:10] == date.today().isoformat():
                raise RuleError('A reminder was already sent to this business today.')
            if how == 'email':
                subject, text = ' '.join(f.get('subject', '').split()), f.get('text', '').strip()
                if not subject or not text:
                    raise RuleError('Write the subject and the message.')
                if '@' not in b['email']:
                    raise RuleError('This business has no e-mail address.')
                try:
                    notify.send(cfg, subject, text, to=b['email'])
                except RuleError:
                    raise
                except Exception as e:  # wrong mail settings, server not reachable, address refused
                    saas.log('mail_failed', f'reminder: {type(e).__name__}: {e}'[:500], bid)
                    raise RuleError('The e-mail could not be sent. Check Settings, or send it by SMS.')
            saas.log('reminder', f"{why}, {'by e-mail' if how == 'email' else 'by SMS or another app'}", bid)
            flash('Reminder sent.' if how == 'email' else 'Reminder marked as sent.', 'ok')
            return redirect(url_for('platform.business_activity'))
        except RuleError as e:
            return core.fail(e, 'platform.remind', bid=bid)
    lang = 'am' if request.args.get('lang') == 'am' else 'en'
    subject, text = activity.reminder(b, why, lang, request.url_root.rstrip('/') + url_for('auth.login'),
                                      saas.settings().get('company_phone', ''))
    return render_template('platform/remind.html', b=b, last=last, lang=lang, subject=subject, text=text,
                           can_mail=bool('@' in b['email'] and cfg['mail_host'] and cfg['mail_user']))


@bp.route('/payments', methods=['GET', 'POST'])
@platform_required
def payments():
    p = core.get_platform()
    if request.method == 'POST':
        f = request.form
        try:
            pid = int(f.get('pid') or 0)
            if f.get('confirm'):
                inv, end = saas.confirm_payment(pid, int(f.get('months') or 0) or None, g.padmin['username'])
                pay = p.execute('SELECT business_id FROM payments WHERE id=?', (pid,)).fetchone()
                saas.log('payment_confirm', f'{inv} paid to {end.isoformat()}', pay['business_id'])
                flash(f'Payment confirmed: invoice {inv}. Paid until {end:%d %b %Y}.', 'ok')
            elif f.get('reject'):
                pay = p.execute("SELECT * FROM payments WHERE id=? AND status='pending'", (pid,)).fetchone()
                if not pay:
                    raise RuleError('Only a payment waiting for confirmation can be rejected.')
                note = f.get('note', '').strip() or 'Not found in the bank statement'
                p.execute("UPDATE payments SET status='rejected', note=?, confirmed_by=? WHERE id=?",
                          (note, g.padmin['username'], pid))
                saas.log('payment_reject', f"{pay['reference']}: {note}", pay['business_id'])
                flash('Payment rejected. The business sees the reason on its Subscription page.', 'ok')
            else:
                bid = int(f.get('business_id') or 0)
                pid = saas.add_payment(bid, f.get('paid_on', ''), int(f.get('months') or 0), f.get('reference', ''),
                                       f.get('method', 'Bank transfer'), f.get('note', ''), g.padmin['username'])
                inv, end = saas.confirm_payment(pid, admin=g.padmin['username'])
                saas.log('payment', f'{inv} paid to {end.isoformat()}', bid)
                flash(f'Payment recorded: invoice {inv}. Paid until {end:%d %b %Y}.', 'ok')
            return redirect(url_for('platform.payments'))
        except ValueError:
            return core.fail('Enter whole numbers.', 'platform.payments')
        except RuleError as e:
            return core.fail(e, 'platform.payments')
    month = request.args.get('month', '')
    sql = ('SELECT y.*, b.name, b.code FROM payments y JOIN businesses b ON b.id=y.business_id '
           "WHERE y.status <> 'pending'")
    args = []
    if month:
        sql += ' AND y.paid_on LIKE ?'
        args.append(month + '%')
    rows = p.execute(sql + ' ORDER BY y.id DESC LIMIT 500', args).fetchall()
    pending = p.execute("SELECT y.*, b.name, b.code FROM payments y JOIN businesses b ON b.id=y.business_id "
                        "WHERE y.status='pending' ORDER BY y.id").fetchall()
    sums = [sum(r[c] for r in rows if r['status'] == 'confirmed') for c in ('amount', 'vat', 'total')]
    bizs = p.execute('SELECT id, name, code FROM businesses WHERE active=1 ORDER BY name').fetchall()
    return render_template('platform/payments.html', rows=rows, pending=pending, sums=sums, bizs=bizs,
                           month=month, today=date.today().isoformat(), s=saas.settings())


def invoice_response(pay):
    if not pay or pay['status'] != 'confirmed':
        abort(404)
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (pay['business_id'],)).fetchone()
    data = saas.invoice_pdf(pay, b)
    disp = 'attachment' if request.args.get('download') else 'inline'
    return Response(data, mimetype='application/pdf',
                    headers={'Content-Disposition': f'{disp}; filename="{pay["invoice_no"]}.pdf"'})


@bp.route('/invoice/<int:pid>')
@platform_required
def invoice(pid):
    return invoice_response(core.get_platform().execute('SELECT * FROM payments WHERE id=?', (pid,)).fetchone())


# ---------------------------------------------------------------- settings and administrators
@bp.route('/settings', methods=['GET', 'POST'])
@platform_required
def settings():
    p = core.get_platform()
    if request.method == 'POST':
        f, what = request.form, request.form.get('what')
        try:
            if what == 'settings':
                old_days = saas.settings()['trial_days']
                saas.platform_settings_save(f)
                saas.log('settings_change', f"trial {old_days} -> {saas.settings()['trial_days']} days")
                flash('Settings saved.', 'ok')
                if f.get('apply_trial'):  # businesses on trial now get the new length too
                    n = saas.apply_trial_days(p)
                    saas.log('trial_days_applied', f"{saas.settings()['trial_days']} days, {n} businesses")
                    flash(f'New trial length applied to {n} business(es) on trial now.', 'ok')
            elif what == 'mail':
                notify.save(f)
                cfg = notify.mail_settings()
                saas.log('mail_settings', f"on={cfg['mail_on']} to {cfg['mail_to']}")
                flash('E-mail settings saved.', 'ok')
                if f.get('test'):
                    try:
                        notify.send(cfg, 'Mizan test e-mail', 'This is a test from Mizan Platform. '
                                    'E-mails about new business registrations will arrive like this one.\n')
                    except Exception as e:
                        saas.log('mail_failed', f'test: {type(e).__name__}: {e}'[:500])
                        raise RuleError(f'The test e-mail could not be sent: {e}')
                    saas.log('mail_sent', f"test -> {cfg['mail_to']}")
                    flash(f"Test e-mail sent to {cfg['mail_to']}. Check that inbox (and its spam folder).", 'ok')
            elif what == 'admin':
                username, name, pw = f.get('username', '').strip(), f.get('full_name', '').strip(), f.get('password', '')
                if not username or not name or len(pw) < 8:
                    raise RuleError('Username, full name and a password of 8 or more characters are required.')
                if p.execute('SELECT 1 FROM platform_admins WHERE username=?', (username,)).fetchone():
                    raise RuleError('This username is already a platform administrator.')
                p.execute('INSERT INTO platform_admins(username, full_name, password_hash) VALUES (?,?,?)',
                          (username, name, generate_password_hash(pw)))
                saas.log('admin_add', username)
                flash(f'{username} can now log in to Mizan Platform.', 'ok')
            elif what == 'toggle':
                aid = int(f.get('aid') or 0)
                if aid == g.padmin['id']:
                    raise RuleError('You cannot deactivate yourself.')
                p.execute('UPDATE platform_admins SET active=1-active WHERE id=?', (aid,))
                saas.log('admin_toggle', str(aid))
                flash('Administrator updated.', 'ok')
            elif what == 'password':
                cur, new = f.get('current', ''), f.get('new', '')
                if not check_password_hash(g.padmin['password_hash'], cur):
                    raise RuleError('Current password is wrong.')
                if len(new) < 8 or new != f.get('confirm'):
                    raise RuleError('New password must be at least 8 characters and match the confirmation.')
                p.execute('UPDATE platform_admins SET password_hash=? WHERE id=?',
                          (generate_password_hash(new), g.padmin['id']))
                saas.log('password_change')
                flash('Password changed.', 'ok')
            return redirect(url_for('platform.settings'))
        except ValueError:
            return core.fail('Choose an administrator.', 'platform.settings')
        except RuleError as e:
            return core.fail(e, 'platform.settings')
    admins = p.execute('SELECT * FROM platform_admins ORDER BY active DESC, username').fetchall()
    last_mail = p.execute("SELECT * FROM platform_log WHERE action IN ('mail_sent', 'mail_failed') "
                          "ORDER BY id DESC LIMIT 1").fetchone()
    return render_template('platform/settings.html', s=saas.settings(), labels=saas.SETTING_LABELS, admins=admins,
                           m=notify.mail_settings(), security=notify.SECURITY, last_mail=last_mail)
