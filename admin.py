"""Administrator pages: users, role permissions, settings, backup/restore, audit log."""
import os
import sqlite3
import tempfile

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for
from werkzeug.security import generate_password_hash

import core
import saas
from core import (ADMIN, DEFAULT_SETTINGS, PERMS, ROLES, RuleError, admin_required, audit, get_db, tx)

bp = Blueprint('admin', __name__, url_prefix='/admin')


@bp.route('/users')
@admin_required
def users():
    rows = get_db().execute("SELECT u.*, (SELECT GROUP_CONCAT(b.name, ', ') FROM user_branches ub JOIN branches b "
                            "ON b.id=ub.branch_id WHERE ub.user_id=u.id) AS branch_names FROM users u "
                            "ORDER BY u.active DESC, u.username").fetchall()
    return render_template('admin/users.html', rows=rows)


def _is_super(u):
    """True when this user is the Super Admin (the account that manages all businesses)."""
    r = core.get_platform().execute('SELECT is_super FROM logins WHERE username=? AND business_id=?',
                                    (u['username'], g.business['id'])).fetchone()
    return bool(r and r['is_super'])


def _locked(u):
    """Only the Super Admin may change, reset, deactivate or delete the Super Admin account."""
    return bool(u) and not g.is_super and _is_super(u)


SUPER_ONLY = 'Only the Super Admin can change the Super Admin account.'


@bp.route('/users/new', methods=['GET', 'POST'])
@bp.route('/users/<int:uid>', methods=['GET', 'POST'])
@admin_required
def user_edit(uid=None):
    db = get_db()
    u = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone() if uid else None
    if request.method == 'POST':
        f = request.form
        username, name, role = f.get('username', '').strip(), f.get('full_name', '').strip(), f.get('role')
        phone = f.get('phone', '').strip()
        pw = f.get('password', '')
        active = 1 if f.get('active') else 0
        try:
            if _locked(u):
                raise RuleError(SUPER_ONLY)
            if not username or not name or role not in ROLES:
                raise RuleError('Username, full name and role are required.')
            if (not u or pw) and len(pw) < 6:
                raise RuleError('Password must be at least 6 characters.')
            if u and u['id'] == g.user['id'] and (role != ADMIN or not active):
                raise RuleError('You cannot remove your own administrator access.')
            if core.username_taken(username, g.business['id']):  # usernames are unique across businesses
                raise RuleError('This username is already taken.')
            if active and (not u or not u['active']):
                saas.check_limit('users')  # the subscription's maximum users
            branch_ids = [int(b) for b in f.getlist('branch') if b.isdigit()]
            if role != ADMIN and not branch_ids:
                open_ids = [r['id'] for r in db.execute('SELECT id FROM branches WHERE active=1')]
                if len(open_ids) != 1:
                    raise RuleError('Tick at least one branch this user works in.')
                branch_ids = open_ids  # a business with one branch: that branch
            with tx() as db:
                if u:
                    db.execute('UPDATE users SET username=?, full_name=?, phone=?, role=?, active=? WHERE id=?',
                               (username, name, phone, role, active, uid))
                    if pw:
                        db.execute('UPDATE users SET password_hash=? WHERE id=?',
                                   (generate_password_hash(pw), uid))
                else:
                    uid = db.execute('INSERT INTO users(username, full_name, phone, password_hash, role, active) '
                                     'VALUES (?,?,?,?,?,?)', (username, name, phone, generate_password_hash(pw),
                                                              role, active)).lastrowid
                db.execute('DELETE FROM user_branches WHERE user_id=?', (uid,))
                for b in (branch_ids or [1]):
                    db.execute('INSERT OR IGNORE INTO user_branches(user_id, branch_id) SELECT ?, id FROM branches '
                               'WHERE id=?', (uid, b))
                core.register_login(u['username'] if u else None, username, g.business['id'])
                audit('user_save', f'{username} role={role} active={active}', db)
            flash('User saved.', 'ok')
            return redirect(url_for('admin.users'))
        except sqlite3.IntegrityError:
            flash('This username is already taken.', 'error')
        except RuleError as e:
            flash(str(e), 'error')
    branches = db.execute('SELECT * FROM branches ORDER BY active DESC, id').fetchall()
    mine = {r['branch_id'] for r in db.execute('SELECT branch_id FROM user_branches WHERE user_id=?', (uid,))} \
        if uid else {1}
    if request.method == 'POST':
        mine = {int(b) for b in request.form.getlist('branch') if b.isdigit()}
    return render_template('admin/user_edit.html', u=u, roles=ROLES, f=request.form, branches=branches, mine=mine,
                           default_password=core.default_password(), locked=_locked(u))


@bp.route('/users/<int:uid>/delete', methods=['POST'])
@admin_required
def user_delete(uid):
    """Delete a user who never did anything (e.g. typed by mistake). A user with history is deactivated instead."""
    db = get_db()
    u = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if not u:
        return core.fail('User not found.', 'admin.users')
    if u['id'] == g.user['id']:
        return core.fail('You cannot delete yourself.', 'admin.user_edit', uid=uid)
    if _locked(u):
        return core.fail(SUPER_ONLY, 'admin.user_edit', uid=uid)
    if core.used_in(db, uid, lambda c: c == 'user_id' or c.endswith('_by'), skip=('user_branches', 'report_use')):
        return core.fail(f"{u['username']} has history (logins, sales or other records) and cannot be deleted. "
                         'Untick Active and save to deactivate instead.', 'admin.user_edit', uid=uid)
    with tx() as db:
        db.execute('DELETE FROM user_branches WHERE user_id=?', (uid,))
        db.execute('DELETE FROM report_use WHERE user_id=?', (uid,))
        db.execute('DELETE FROM users WHERE id=?', (uid,))
        core.get_platform().execute('DELETE FROM logins WHERE username=? AND business_id=?',
                                    (u['username'], g.business['id']))
        audit('user_delete', u['username'], db)
    flash(f"User {u['username']} deleted.", 'ok')
    return redirect(url_for('admin.users'))


@bp.route('/users/<int:uid>/reset-password', methods=['POST'])
@admin_required
def user_reset_password(uid):
    """Set a user's password back to the default; they must choose a new one when they next log in."""
    u = get_db().execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if not u:
        return core.fail('User not found.', 'admin.users')
    if _locked(u):
        return core.fail(SUPER_ONLY, 'admin.user_edit', uid=uid)
    pw = core.default_password()
    with tx() as db:
        db.execute('UPDATE users SET password_hash=?, must_change=1 WHERE id=?', (generate_password_hash(pw), uid))
        audit('password_reset', u['username'], db)
    flash(f"Password of {u['username']} reset to {pw}. "
          'They must choose a new password when they log in.', 'ok')
    return redirect(url_for('admin.user_edit', uid=uid))


# ---------------------------------------------------------------- Super Admin: users of every business
def _super_only():
    if not g.is_super:
        abort(403)


def find_users(q, limit=200):
    """Users of every business whose username, name, phone, role or business contains every typed word."""
    words = q.lower().split()
    out, more = [], False
    p = core.get_platform()
    for b in p.execute('SELECT * FROM businesses ORDER BY id').fetchall():
        try:
            con = core.connect(core.business_file(core.platform_path(), b))
        except Exception:  # a business database that cannot be opened: leave it out
            continue
        try:
            users = con.execute('SELECT id, username, full_name, phone, role, active FROM users '
                                'ORDER BY username').fetchall()
        except Exception:
            users = []
        finally:
            con.close()
        for u in users:
            text = ' '.join(str(x or '') for x in (u['username'], u['full_name'], u['phone'], u['role'],
                                                   b['name'], b['code'])).lower()
            if all(w in text for w in words):
                if len(out) >= limit:
                    more = True
                    break
                out.append({'bid': b['id'], 'business': b['name'], 'code': b['code'], 'uid': u['id'],
                            'username': u['username'], 'full_name': u['full_name'], 'phone': u['phone'],
                            'role': u['role'], 'active': u['active']})
        if more:
            break
    return out, more


@bp.route('/all-users')
@admin_required
def all_users():
    """Super Admin: find any user of any business (search as you type) and reset their password."""
    _super_only()
    q = request.args.get('q', '').strip()
    rows, more = find_users(q)
    tpl = 'admin/_all_users_rows.html' if request.args.get('part') else 'admin/all_users.html'
    return render_template(tpl, rows=rows, more=more, q=q, default_password=core.default_password())


@bp.route('/all-users/<int:bid>/<int:uid>/reset', methods=['POST'])
@admin_required
def all_users_reset(bid, uid):
    _super_only()
    q = request.form.get('q', '')
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        return core.fail('Business not found.', 'admin.all_users', q=q)
    pw = core.default_password()
    con = core.connect(core.business_file(core.platform_path(), b))
    try:
        u = con.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
        if not u:
            return core.fail('User not found.', 'admin.all_users', q=q)
        con.execute('UPDATE users SET password_hash=?, must_change=1 WHERE id=?', (generate_password_hash(pw), uid))
        con.execute('INSERT INTO audit_log(user_id, action, details) VALUES (?,?,?)',
                    (None, 'password_reset', f"{u['username']} (by Super Admin {g.user['username']})"))
    finally:
        con.close()
    with tx() as db:
        audit('password_reset_any', f"{u['username']} of {b['name']} ({b['code']})", db)
    flash(f"Password of {u['username']} ({b['name']}) reset to {pw}. "
          'They must choose a new password when they log in.', 'ok')
    return redirect(url_for('admin.all_users', q=q))


@bp.route('/all-users/default-password', methods=['POST'])
@admin_required
def default_password_save():
    """Super Admin: the password that "Reset to default password" gives, in every business."""
    _super_only()
    pw = request.form.get('default_password', '').strip()
    if len(pw) < 6 or ' ' in pw:
        return core.fail('The default password must be at least 6 characters, without spaces.', 'admin.all_users')
    core.get_platform().execute('INSERT OR REPLACE INTO platform_settings(key, value) VALUES (?, ?)',
                                ('default_password', pw))
    with tx() as db:
        audit('default_password', 'changed', db)
    flash('Default password saved. Resets from now on use it.', 'ok')
    return redirect(url_for('admin.all_users'))


@bp.route('/branches')
@admin_required
def branches():
    rows = get_db().execute("SELECT b.*, (SELECT COUNT(*) FROM user_branches ub WHERE ub.branch_id=b.id) AS users, "
                            "(SELECT COUNT(*) FROM sales s WHERE s.branch_id=b.id) AS sales FROM branches b "
                            "ORDER BY b.active DESC, b.id").fetchall()
    return render_template('admin/branches.html', rows=rows)


@bp.route('/branches/new', methods=['GET', 'POST'])
@bp.route('/branches/<int:bid>', methods=['GET', 'POST'])
@admin_required
def branch_edit(bid=None):
    db = get_db()
    b = db.execute('SELECT * FROM branches WHERE id=?', (bid,)).fetchone() if bid else None
    if bid and not b:
        return core.fail('Branch not found.', 'admin.branches')
    if request.method == 'POST':
        f = request.form
        code, name = f.get('code', '').strip().upper(), f.get('name', '').strip()
        active = 1 if f.get('active') or (b and b['id'] == 1) else 0  # the Main branch stays active
        try:
            if not code or not name:
                raise RuleError('Branch code and name are required.')
            if not code.replace('-', '').isalnum() or len(code) > 10:
                raise RuleError('The branch code must be letters and digits only, up to 10 (it is used in document numbers).')
            if active and (not b or not b['active']):
                saas.check_limit('branches')  # the subscription's maximum branches
            with tx() as db:
                vals = (code, name, f.get('address', '').strip(), f.get('phone', '').strip(), active)
                if b:
                    db.execute('UPDATE branches SET code=?, name=?, address=?, phone=?, active=? WHERE id=?', vals + (bid,))
                else:
                    bid = db.execute('INSERT INTO branches(code, name, address, phone, active) VALUES (?,?,?,?,?)',
                                     vals).lastrowid
                audit('branch_save', f'{code} {name} active={active}', db)
            flash('Branch saved.', 'ok')
            return redirect(url_for('admin.branches'))
        except sqlite3.IntegrityError:
            flash('Another branch already uses this code.', 'error')
        except RuleError as e:
            flash(str(e), 'error')
    return render_template('admin/branch_edit.html', b=b, f=request.form)


@bp.route('/roles', methods=['GET', 'POST'])
@admin_required
def roles():
    db = get_db()
    others = [r for r in ROLES if r != ADMIN]
    if request.method == 'POST':
        with tx() as db:
            db.execute('DELETE FROM role_permissions')
            for role in others:
                for p in PERMS:
                    if request.form.get(f'{role}|{p}'):
                        db.execute('INSERT INTO role_permissions VALUES (?,?)', (role, p))
            audit('permissions_change', '', db)
        flash('Permissions saved.', 'ok')
        return redirect(url_for('admin.roles'))
    have = {(r['role'], r['perm']) for r in db.execute('SELECT * FROM role_permissions')}
    return render_template('admin/roles.html', roles=others, perms=PERMS, have=have)


@bp.route('/settings', methods=['GET', 'POST'])
@admin_required
def settings():
    if request.method == 'POST':
        logo = request.files.get('logo')
        if logo and logo.filename and os.path.splitext(logo.filename)[1].lower() not in ('.png', '.jpg', '.jpeg'):
            flash('The logo must be a PNG or JPG picture. Nothing was saved.', 'error')
            return redirect(url_for('admin.settings'))
        if logo and logo.filename:
            logo.stream.seek(0, os.SEEK_END)
            too_big = logo.stream.tell() > 1024 * 1024
            logo.stream.seek(0)
            if too_big:
                flash('The logo must be 1 MB or smaller. Nothing was saved.', 'error')
                return redirect(url_for('admin.settings'))
        with tx() as db:
            for k in DEFAULT_SETTINGS:
                if k in ('last_backup', 'logo_file'):
                    continue
                v = request.form.get(k, '')
                if k == 'allow_negative':
                    v = '1' if v else '0'
                if k == 'receipt_size' and v not in core.RECEIPT_SIZES:
                    v = 'A4'
                if k == 'units':  # the managed list: no blanks or repeats, at least one unit
                    v = ','.join(core.split_units(v)) or 'pcs'
                db.execute('INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)', (k, ''))  # new keys
                db.execute('UPDATE settings SET value=? WHERE key=?', (v.strip(), k))
            audit('settings_change', '', db)
            if logo and logo.filename:
                ext = os.path.splitext(logo.filename)[1].lower()
                folder = os.path.join(core.files_dir(), 'logos')
                os.makedirs(folder, exist_ok=True)
                name = f"business-{g.business['id']}{ext}"
                for old_ext in ('.png', '.jpg', '.jpeg'):  # one logo per business
                    old_file = os.path.join(folder, f"business-{g.business['id']}{old_ext}")
                    if os.path.exists(old_file):
                        os.remove(old_file)
                logo.save(os.path.join(folder, name))
                db.execute("UPDATE settings SET value=? WHERE key='logo_file'", (name,))
            elif request.form.get('remove_logo'):
                db.execute("UPDATE settings SET value='' WHERE key='logo_file'")
        g.pop('settings', None)
        f = request.form  # keep the business registration (Super Admin, Mizan Platform) in step
        reg = {k: f.get(key, '').strip() for k, key in core.REG_TO_SETTING.items() if key in f}
        if not reg.get('name', 'x'):
            reg.pop('name')
        if reg:
            core.get_platform().execute(f"UPDATE businesses SET {', '.join(k + '=?' for k in reg)} WHERE id=?",
                                        list(reg.values()) + [g.business['id']])
        flash('Business profile saved.', 'ok')
        return redirect(url_for('admin.settings'))
    bdir = core.current_app.config['BACKUP_DIR']
    backups = sorted((f for f in os.listdir(bdir) if f.endswith('.db')), reverse=True) if os.path.isdir(bdir) else []
    return render_template('admin/settings.html', backups=backups[:30], backup_dir=bdir)


@bp.route('/backup', methods=['POST'])
@admin_required
def backup():
    path = core.backup_db()
    audit('backup', os.path.basename(path))
    return send_file(path, as_attachment=True, download_name=os.path.basename(path))


@bp.route('/restore', methods=['POST'])
@admin_required
def restore():
    f = request.files.get('file')
    if not f or not f.filename:
        flash('Choose a backup file.', 'error')
        return redirect(url_for('admin.settings'))
    fd, tmp = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    try:
        f.save(tmp)
        core.restore_db(tmp)
        bcon = core.connect(core.db_path())
        core.sync_logins(core.get_platform(), g.business['id'], bcon)
        bcon.close()
        flash('Backup restored. Please log in again.', 'ok')
        return redirect(url_for('auth.logout'))
    except RuleError as e:
        flash(str(e), 'error')
        return redirect(url_for('admin.settings'))
    finally:
        os.remove(tmp)


@bp.route('/audit')
@admin_required
def audit_log():
    rows = get_db().execute('SELECT a.*, u.username FROM audit_log a LEFT JOIN users u ON u.id=a.user_id '
                            'ORDER BY a.id DESC LIMIT 500').fetchall()
    return render_template('admin/audit.html', rows=rows)


# ---------------------------------------------------------------- businesses (Super Admin only)
@bp.route('/businesses', methods=['GET', 'POST'])
@admin_required
def businesses():
    """Super Admin: every business on this computer, add a new one, open or close one."""
    if not g.is_super:
        abort(403)
    p = core.get_platform()
    if request.method == 'POST':
        f = request.form
        try:
            if f.get('toggle'):
                bid = int(f['toggle'])
                if bid == g.business['id']:
                    raise RuleError('You cannot close your own business.')
                p.execute('UPDATE businesses SET active=1-active WHERE id=?', (bid,))
                audit('business_toggle', str(bid))
                flash('Business updated.', 'ok')
            elif f.get('approve') or f.get('reject'):  # a business that registered itself on the login page
                what = 'approve' if f.get('approve') else 'reject'
                bid = int(f[what])
                b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
                if not b or not b['approval']:
                    raise RuleError('This business is already approved.')
                (saas.approve if what == 'approve' else saas.reject)(p, bid)
                audit('business_' + what, f"{b['code']} {b['name']}")
                flash(f"{b['name']} approved: its administrator can log in now and the free trial has started."
                      if what == 'approve' else f"{b['name']} rejected: nobody can log in to it.", 'ok')
            else:
                if not core.phone_ok(f.get('phone', '')):
                    raise RuleError('Type the business phone number (9 to 15 digits): it is needed to contact them for activation.')
                bid = core.create_business(f.get('name', ''), f.get('code', ''), f.get('admin_username', ''),
                                           f.get('admin_name', ''), f.get('admin_password', ''))
                core.save_registration(bid, {'phone': f.get('phone', ''), 'contact': f.get('admin_name', '')})
                audit('business_create', f"{f.get('code', '').upper()} {f.get('name', '')}")
                flash(f"Business created. Its administrator can now log in as {f.get('admin_username', '').strip()}.", 'ok')
            return redirect(url_for('admin.businesses'))
        except (RuleError, ValueError) as e:
            flash(str(e) if isinstance(e, RuleError) else 'Choose a business.', 'error')
    rows = []
    for b in p.execute('SELECT * FROM businesses ORDER BY id').fetchall():
        info = {'users': 0, 'branches': 0}
        path = core.business_file(core.platform_path(), b)
        if core.db_exists(path):
            con = core.connect(path)
            try:
                info = {'users': con.execute('SELECT COUNT(*) FROM users WHERE active=1').fetchone()[0],
                        'branches': con.execute('SELECT COUNT(*) FROM branches WHERE active=1').fetchone()[0]}
            finally:
                con.close()
        rows.append(dict(b, **info))
    return render_template('admin/businesses.html', rows=rows, f=request.form)


@bp.route('/businesses/<int:bid>/edit', methods=['GET', 'POST'])
@admin_required
def business_edit(bid):
    """Super Admin: edit a business's registration details (name, code, contact, TIN, address...)."""
    if not g.is_super:
        abort(403)
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        abort(404)
    if request.method == 'POST':
        try:
            v = core.save_registration(bid, request.form)
            audit('business_edit', f"{v['code']} {v['name']}")
            flash('Business registration saved.', 'ok')
            return redirect(url_for('admin.businesses'))
        except RuleError as e:
            return core.fail(e, 'admin.business_edit', bid=bid)
    return render_template('admin/business_edit.html', b=b, why=core.business_activity(bid, g.business['id']))


@bp.route('/businesses/<int:bid>/delete', methods=['POST'])
@admin_required
def business_delete(bid):
    """Super Admin: delete a business that has no transactions (typed code confirms it)."""
    if not g.is_super:
        abort(403)
    try:
        d = core.delete_business(bid, request.form.get('confirm_code', ''), g.business['id'])
    except RuleError as e:
        flash(str(e), 'error')
        return redirect(url_for('admin.business_edit', bid=bid))
    details = f"{d['code']} {d['name']} (users freed: {', '.join(d['users']) or 'none'})"
    audit('business_delete', details)
    saas.log('business_delete', f"{details} by {g.user['username']} in Admin", bid)
    flash(f"Business {d['code']} {d['name']} deleted. Its code and usernames can be used again.", 'ok')
    return redirect(url_for('admin.businesses'))


# ---------------------------------------------------------------- subscription (Mizan as a service)
@bp.route('/subscription', methods=['GET', 'POST'])
@admin_required
def subscription():
    """This business's Mizan subscription: status, limits, how to pay, and its payments and invoices."""
    p = core.get_platform()
    bid = g.business['id']
    if request.method == 'POST':  # "We have paid": the platform confirms it after checking the bank
        f = request.form
        try:
            total = core.parse_money(f.get('total', ''), 'Amount paid', allow_zero=False)
            saas.add_payment(bid, f.get('paid_on', ''), int(f.get('months') or 0), f.get('reference', ''),
                             f.get('method', 'Bank transfer'), f.get('note', ''), g.user['username'], total=total)
            audit('subscription_payment_sent', f"{f.get('reference', '').strip()} {core.fmt_money(total)}")
            flash('Thank you. AG Software will check the bank and confirm your payment; '
                  'your invoice appears here when it is confirmed.', 'ok')
            return redirect(url_for('admin.subscription'))
        except ValueError:
            return core.fail('Months must be a whole number.', 'admin.subscription')
        except RuleError as e:
            return core.fail(e, 'admin.subscription')
    b, i = saas.subscription_of(bid)
    lim = {k: saas.limit(b, k) for k in ('users', 'branches', 'storage_mb')}
    pays = p.execute('SELECT * FROM payments WHERE business_id=? ORDER BY id DESC', (bid,)).fetchall()
    return render_template('admin/subscription.html', b=b, i=i, lim=lim, u=saas.usage(b), pays=pays,
                           addons=saas.addons_of(b), s=saas.settings(), due=saas.amounts(saas.price_of(b), 1), today=core.today())


@bp.route('/subscription/invoice/<int:pid>')
@admin_required
def subscription_invoice(pid):
    import mizan_platform
    pay = core.get_platform().execute('SELECT * FROM payments WHERE id=? AND business_id=?',
                                      (pid, g.business['id'])).fetchone()
    return mizan_platform.invoice_response(pay)
