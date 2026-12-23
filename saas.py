"""Mizan as a service (SaaS): subscriptions, limits, payments and VAT invoices for each business.

Everything here lives in the platform database (next to the list of businesses), never in a
business's own data. Mizan Platform (platform.py) is where AG Software manages it; each business
sees its own subscription under Admin -> Subscription.

A business moves through these states (see state()):
    Trial / Active -> Due soon (a few days before the end date) -> Grace (a few days after it)
    -> Read-only (can view, print and export, but not record new work)
Suspended (no login) and Deactivated (customer left) are set by the Super Admin. A business with no
end date (every business that existed before subscriptions) has no limits on time.
"""
import calendar
import os
from datetime import date, timedelta

from flask import g

import core
import pgdb
from core import RuleError

PLATFORM_TABLES = """
CREATE TABLE IF NOT EXISTS platform_admins (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  full_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  last_login TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS platform_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY,
  business_id INTEGER NOT NULL REFERENCES businesses(id),
  status TEXT NOT NULL DEFAULT 'pending',    -- pending (sent by the business), confirmed, rejected
  paid_on TEXT NOT NULL,
  months INTEGER NOT NULL DEFAULT 1,
  amount INTEGER NOT NULL DEFAULT 0,         -- before VAT, in cents
  vat INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,          -- what the business pays
  method TEXT NOT NULL DEFAULT 'Bank transfer',
  reference TEXT NOT NULL DEFAULT '',        -- TT / transaction number
  note TEXT NOT NULL DEFAULT '',
  invoice_no TEXT UNIQUE,                    -- given when the payment is confirmed
  period_from TEXT,
  period_to TEXT,
  sent_by TEXT NOT NULL DEFAULT '',
  confirmed_by TEXT NOT NULL DEFAULT '',
  confirmed_at TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS platform_log (
  id INTEGER PRIMARY KEY,
  admin TEXT NOT NULL DEFAULT '',
  business_id INTEGER,
  action TEXT NOT NULL,
  details TEXT NOT NULL DEFAULT '',
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

# new columns of the businesses table (added once, like core.MIGRATIONS)
BUSINESS_COLUMNS = [
    ('end_date', 'TEXT'),                          # last day of the paid (or trial) period; empty = no end
    ('trial', 'INTEGER NOT NULL DEFAULT 0'),
    ('suspended', 'INTEGER NOT NULL DEFAULT 0'),
    ('price', 'INTEGER'),                          # price per month for this business; empty = default price
    ('max_users', 'INTEGER'),                      # empty = default limit, 0 = no limit
    ('max_branches', 'INTEGER'),
    ('max_storage_mb', 'INTEGER'),
    ('contact', "TEXT NOT NULL DEFAULT ''"),
    ('phone', "TEXT NOT NULL DEFAULT ''"),
    ('email', "TEXT NOT NULL DEFAULT ''"),
    ('tin', "TEXT NOT NULL DEFAULT ''"),
    ('address', "TEXT NOT NULL DEFAULT ''"),
    ('notes', "TEXT NOT NULL DEFAULT ''"),
    ('addon_projects', 'INTEGER NOT NULL DEFAULT 0'),  # paid add-on: projects, proposals and orders (off by default)
    ('offers_ok', 'INTEGER NOT NULL DEFAULT 0'),   # the business agreed to get offers and advice (its own choice)
    ('offers_at', "TEXT NOT NULL DEFAULT ''"),     # when it last chose
    ('reminders_off', 'INTEGER NOT NULL DEFAULT 0'),  # 1 = its administrator wants no reminders to use Mizan
    ('approval', "TEXT NOT NULL DEFAULT ''"),      # self-registered: 'unverified' until the e-mail code is typed,
                                                   # then 'pending' until approved, 'rejected'; '' = approved
    ('verify_hash', "TEXT NOT NULL DEFAULT ''"),   # e-mail check of a self registration: hash of the 6-digit code
    ('verify_sent_at', "TEXT NOT NULL DEFAULT ''"),  # when the last code was sent (ISO time)
    ('verify_tries', 'INTEGER NOT NULL DEFAULT 0'),  # wrong codes typed since the last code was sent
    ('verify_sends', 'INTEGER NOT NULL DEFAULT 0'),  # codes sent so far
]
# paid add-ons a business can have on top of the subscription: key -> (name, setting with its price per month)
ADDONS = {'projects': ('Projects & orders', 'addon_projects_price')}

SETTINGS = {
    'price_month': '100000',        # 1,000.00 ETB a month (cents)
    'price_includes_vat': '0',      # 0 = VAT is added on top of the price
    'addon_projects_price': '0',    # Projects & orders add-on, extra per month (cents); 0 until the price is set
    'vat_rate': '15',
    'trial_days': '30',
    'self_signup': '1',             # 1 = anyone can register a business on the login page
    'signup_manual': '0',           # 1 = each self registration waits for approval; 0 = active once its e-mail code
                                    # is confirmed (without e-mail settings, registrations always wait for approval)
    'trial_grace_days': '0',        # days a business may keep working after its free trial (0 = read-only at once)
    'grace_days': '7',
    'due_soon_days': '7',
    'max_users': '10',              # default limits for new businesses (0 = no limit)
    'max_branches': '3',
    'max_storage_mb': '500',
    'company_name': 'AG Software PLC',
    'company_tin': '',
    'company_vat_no': '',
    'company_address': '',
    'company_phone': '',
    'company_email': '',
    'bank_details': '',
    'invoice_note': 'Thank you for using Mizan Smart Business.',
}
SETTING_LABELS = [
    ('price_month', 'Price per month (ETB)'),
    ('addon_projects_price', 'Projects & orders add-on, extra per month (ETB)'), ('vat_rate', 'VAT rate (%)'), ('trial_days', 'Free trial (days)'),
    ('trial_grace_days', 'Days to keep working after the trial ends (0 = read-only at once)'),
    ('grace_days', 'Grace period after the end date (days)'), ('due_soon_days', 'Warn before the end date (days)'),
    ('max_users', 'Default maximum users (0 = no limit)'), ('max_branches', 'Default maximum branches (0 = no limit)'),
    ('max_storage_mb', 'Default storage (MB, 0 = no limit)'),
    ('company_name', 'Company name on invoices'), ('company_tin', 'Company TIN'),
    ('company_vat_no', 'VAT registration number'), ('company_address', 'Company address'),
    ('company_phone', 'Company phone'), ('company_email', 'Company e-mail'),
]
STATES = ['Not verified', 'Waiting approval', 'Rejected', 'Trial', 'Active', 'Due soon', 'Grace', 'Read-only', 'Suspended', 'Deactivated', 'No end date']
BADGE = {'Not verified': '', 'Waiting approval': 'warn', 'Rejected': 'err', 'Trial': 'manual', 'Active': 'ok', 'No end date': 'ok', 'Due soon': 'warn', 'Grace': 'warn',
         'Read-only': 'err', 'Suspended': 'err', 'Deactivated': ''}
# pages a read-only business can still post to (log out, password, branch, pay, download a backup)
READ_ONLY_ALLOWED = {'auth.login', 'auth.logout', 'auth.password', 'auth.agree', 'auth.switch_branch', 'admin.subscription',
                     'admin.backup'}


def init(pcon, platform=None):
    """Create the subscription tables. Run on every start (safe to repeat)."""
    pcon.executescript(PLATFORM_TABLES)
    have = {r['name'] for r in pcon.execute('PRAGMA table_info(businesses)')}
    added = False
    for col, definition in BUSINESS_COLUMNS:
        if col not in have:
            pcon.execute(f'ALTER TABLE businesses ADD COLUMN {col} {definition}')
            added = added or col not in ('addon_projects', 'approval', 'offers_ok', 'offers_at', 'reminders_off') and not col.startswith('verify_')  # later columns: no reset
    if added:  # businesses that existed before subscriptions keep working as they did: no limits
        pcon.execute('UPDATE businesses SET max_users=0, max_branches=0, max_storage_mb=0 WHERE end_date IS NULL')
    if 'addon_projects' not in have:  # the add-on is new: businesses already using projects or orders keep them
        keep_projects_on(pcon, platform)
    if 'addons' not in {r['name'] for r in pcon.execute('PRAGMA table_info(payments)')}:
        pcon.execute("ALTER TABLE payments ADD COLUMN addons TEXT NOT NULL DEFAULT ''")  # add-ons paid for
    for k, v in SETTINGS.items():
        pcon.execute('INSERT OR IGNORE INTO platform_settings(key, value) VALUES (?, ?)', (k, v))
    # the app is now "Mizan Smart Business": update the invoice note only if nobody changed it
    pcon.execute("UPDATE platform_settings SET value=? WHERE key='invoice_note' AND value='Thank you for using Mizan.'",
                 (SETTINGS['invoice_note'],))


def keep_projects_on(pcon, platform):
    """Turn the Projects & orders add-on on for every business that already has a project, proposal or order."""
    for b in pcon.execute('SELECT * FROM businesses').fetchall():
        try:
            bcon = core.connect(core.business_file(platform, b))
            try:
                used = any(bcon.execute(f'SELECT 1 FROM {t} LIMIT 1').fetchone()
                           for t in ('projects', 'proposals', 'orders'))
            finally:
                bcon.close()
        except Exception:  # a business file that cannot be read: leave it as it is
            continue
        if used:
            pcon.execute('UPDATE businesses SET addon_projects=1 WHERE id=?', (b['id'],))


def first_admins(pcon, platform):
    """The first time: each Super Admin of the businesses can log in to Mizan Platform with the same
    username and password they had that day (a separate account from then on)."""
    if pcon.execute('SELECT 1 FROM platform_admins LIMIT 1').fetchone():
        return
    for lg in pcon.execute('SELECT * FROM logins WHERE is_super=1 ORDER BY business_id').fetchall():
        b = pcon.execute('SELECT * FROM businesses WHERE id=?', (lg['business_id'],)).fetchone()
        if not b:
            continue
        bcon = core.connect(core.business_file(platform, b))
        try:
            u = bcon.execute('SELECT * FROM users WHERE username=?', (lg['username'],)).fetchone()
        finally:
            bcon.close()
        if u:
            pcon.execute('INSERT OR IGNORE INTO platform_admins(username, full_name, password_hash) VALUES (?,?,?)',
                         (u['username'], u['full_name'], u['password_hash']))


# ---------------------------------------------------------------- settings
def settings():
    if 'psettings' not in g:
        s = dict(SETTINGS)
        s.update({r['key']: r['value'] for r in core.get_platform().execute('SELECT * FROM platform_settings')})
        g.psettings = s
    return g.psettings


def num(key, default=0):
    try:
        return int(settings().get(key) or default)
    except ValueError:
        return default


def log(action, details='', business_id=None):
    core.get_platform().execute('INSERT INTO platform_log(admin, business_id, action, details) VALUES (?,?,?,?)',
                                (g.padmin['username'] if g.get('padmin') else '', business_id, action, details))


# ---------------------------------------------------------------- dates and states
def add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def day(text):
    try:
        return date.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


def state(b, today=None):
    if b['approval'] == 'unverified':
        return 'Not verified'
    if b['approval'] == 'pending':
        return 'Waiting approval'
    if b['approval'] == 'rejected':
        return 'Rejected'
    if not b['active']:
        return 'Deactivated'
    if b['suspended']:
        return 'Suspended'
    end = day(b['end_date'])
    if not end:
        return 'No end date'
    t = today or date.today()
    if t <= end:
        if b['trial']:
            return 'Trial'
        return 'Due soon' if (end - t).days < num('due_soon_days', 7) else 'Active'
    return 'Grace' if (t - end).days <= grace_for(b) else 'Read-only'


def grace_for(b):
    """Days a business may keep working after its end date: after a free trial, or after a paid period."""
    return num('trial_grace_days', 0) if b['trial'] else num('grace_days', 7)


def trial_end(start=None):
    """Last day of a free trial that starts today (or on start): the trial length is set in Platform Settings."""
    return (start or date.today()) + timedelta(days=max(num('trial_days', 30), 1) - 1)


def start_trial(pcon, business_id):
    """Every newly registered business starts on the free trial."""
    g.pop('psettings', None)
    pcon.execute('UPDATE businesses SET end_date=?, trial=1 WHERE id=?', (trial_end().isoformat(), business_id))


def login_block(b):
    """Why nobody of this business may log in now (a message), or None."""
    if b['approval'] == 'unverified':
        return 'Confirm your e-mail first: type the code we sent you.'
    if b['approval'] == 'pending':
        return ('Your business registration is waiting for approval by AG Software PLC. '
                'You can log in as soon as it is approved.')
    if b['approval'] == 'rejected':
        return 'Your business registration was not approved. Please contact AG Software PLC.'
    if b['suspended']:
        return 'This business account is suspended. Please contact AG Software PLC.'
    return None


def approve(pcon, business_id):
    """A self-registered business is approved: it can log in and its free trial starts today."""
    pcon.execute("UPDATE businesses SET approval='', active=1 WHERE id=?", (business_id,))
    start_trial(pcon, business_id)


def reject(pcon, business_id):
    """A self-registration is refused: nobody can log in; the record stays in the list."""
    pcon.execute("UPDATE businesses SET approval='rejected' WHERE id=?", (business_id,))


def apply_trial_days(pcon):
    """After the trial length changed: businesses on trial now get the new length, counted from the day they
    started. Returns how many changed."""
    n = 0
    for b in pcon.execute('SELECT * FROM businesses WHERE trial=1 AND active=1').fetchall():
        start = day(b['created_at']) or date.today()
        end = trial_end(start).isoformat()
        if end != b['end_date']:
            pcon.execute('UPDATE businesses SET end_date=? WHERE id=?', (end, b['id']))
            n += 1
    return n


def info(b, today=None):
    """What a page needs to know about a business's subscription."""
    t = today or date.today()
    end = day(b['end_date'])
    st = state(b, t)
    return {'state': st, 'badge': BADGE.get(st, ''), 'end': end, 'trial': bool(b['trial']),
            'days_left': (end - t).days if end else None,
            'read_only_from': end + timedelta(days=grace_for(b) + 1) if end else None,
            'price': price_of(b), 'read_only': st == 'Read-only'}


def banner(i, is_admin):
    """(level, text) for the bar at the top of every page of a business, or None."""
    st, end = i['state'], i['end']
    if st == 'Trial' and is_admin:
        return 'warn', f"Free trial: {i['days_left']} day{'s' if i['days_left'] != 1 else ''} left (until {end:%d %b %Y})."
    if st == 'Due soon' and is_admin:
        return 'warn', f"Your Mizan subscription ends on {end:%d %b %Y}. Please renew to keep working without a break."
    if st in ('Grace', 'Read-only') and i['trial']:
        tail = ('Pay for a subscription to continue.' if is_admin else 'Please tell your administrator.')
        if st == 'Grace':
            return 'error', (f"Your free trial ended on {end:%d %b %Y}. From {i['read_only_from']:%d %b %Y} "
                             'Mizan becomes read-only. ' + tail)
        return 'error', (f"Your free trial ended on {end:%d %b %Y}, so Mizan is read-only: you can view, print and "
                         'export, but not record new work. ' + tail)
    if st == 'Grace':
        return 'error', (f"Your Mizan subscription ended on {end:%d %b %Y}. From {i['read_only_from']:%d %b %Y} "
                         'Mizan becomes read-only. ' + ('Please renew.' if is_admin else 'Please tell your administrator.'))
    if st == 'Read-only':
        return 'error', ('Your Mizan subscription has ended, so Mizan is read-only: you can view, print and export, '
                         'but not record new work. ' + ('Renew to continue.' if is_admin else 'Please tell your administrator.'))
    return None


# ---------------------------------------------------------------- prices and limits
def base_price(b):
    return b['price'] if b['price'] is not None else num('price_month', 100000)


def addons_of(b):
    """[(name, price per month)] of the paid add-ons this business has on."""
    keys = b.keys()
    return [(name, num(price_key, 0)) for key, (name, price_key) in ADDONS.items()
            if f'addon_{key}' in keys and b[f'addon_{key}']]


def price_of(b):
    """Price per month: the subscription (default or the business's own) plus its add-ons."""
    return base_price(b) + sum(p for _n, p in addons_of(b))


def amounts(monthly, months):
    """(amount before VAT, VAT, total) for some months at a monthly price."""
    rate = num('vat_rate', 15)
    sub = monthly * months
    if settings().get('price_includes_vat') == '1':
        amount = core.rnd(sub * 100 / (100 + rate))
        return amount, sub - amount, sub
    vat = core.rnd(sub * rate / 100)
    return sub, vat, sub + vat


def limit(b, kind):
    """Maximum users / branches / storage_mb for a business (0 = no limit)."""
    v = b[f'max_{kind}']
    return num(f'max_{kind}', 0) if v is None else v


def check_limit(kind, adding=1):
    """Refuse to add a user or branch above the business's limit (inside a business request)."""
    b = g.get('business')
    if not b:
        return
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (b['id'],)).fetchone()
    top = limit(b, kind)
    if not top:
        return
    table = 'users' if kind == 'users' else 'branches'
    have = core.get_db().execute(f'SELECT COUNT(*) FROM {table} WHERE active=1').fetchone()[0]
    if have + adding > top:
        word = 'active users' if kind == 'users' else 'active branches'
        raise RuleError(f'Your Mizan subscription allows up to {top} {word}, and you have {have}. '
                        'Deactivate one, or contact AG Software PLC to raise the limit.')


def storage_bytes(path, business_id):
    """Space a business uses: its database (file or PostgreSQL schema) plus its logo."""
    size = 0
    if pgdb.enabled():
        con = core.connect(path)
        try:
            size = con.execute("SELECT COALESCE(SUM(pg_total_relation_size(c.oid)), 0) FROM pg_class c "
                               "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=? AND c.relkind='r'",
                               (pgdb.schema_for(path),)).fetchone()[0]
        finally:
            con.close()
    else:
        for suffix in ('', '-wal'):
            if os.path.exists(path + suffix):
                size += os.path.getsize(path + suffix)
    logos = os.path.join(core.files_dir(), 'logos')
    for ext in ('.png', '.jpg', '.jpeg'):
        f = os.path.join(logos, f'business-{business_id}{ext}')
        if os.path.exists(f):
            size += os.path.getsize(f)
    return int(size or 0)


def set_offers(bid, ok, by=''):
    """The business's choice to receive offers and advice; kept with the time and in the history."""
    p = core.get_platform()
    old = p.execute('SELECT offers_ok, offers_at FROM businesses WHERE id=?', (bid,)).fetchone()
    if bool(old['offers_ok']) == bool(ok) and old['offers_at']:
        return
    p.execute("UPDATE businesses SET offers_ok=?, offers_at=datetime('now','localtime') WHERE id=?",
              (1 if ok else 0, bid))
    log('offers', f"{'agreed to' if ok else 'no'} offers and advice, by {by}", bid)


def usage(b):
    """Users, branches, products, sales this month, storage and last login of one business."""
    path = core.business_file(core.platform_path(), b)
    out = {'users': 0, 'branches': 0, 'products': 0, 'sales': 0, 'sales_total': 0, 'last_login': '', 'storage': 0}
    if not core.db_exists(path):
        return out
    con = core.connect(path)
    try:
        one = lambda sql, *a: con.execute(sql, a).fetchone()[0]  # noqa: E731
        month = date.today().replace(day=1).isoformat()
        out.update(users=one('SELECT COUNT(*) FROM users WHERE active=1'),
                   branches=one('SELECT COUNT(*) FROM branches WHERE active=1'),
                   products=one('SELECT COUNT(*) FROM products WHERE active=1'),
                   sales=one('SELECT COUNT(*) FROM sales WHERE date >= ?', month),
                   sales_total=one('SELECT COALESCE(SUM(total), 0) FROM sales WHERE date >= ?', month),
                   last_login=one("SELECT MAX(at) FROM audit_log WHERE action='login'") or '')
    finally:
        con.close()
    out['storage'] = storage_bytes(path, b['id'])
    return out


def mb(n):
    return f'{(n or 0) / 1048576:,.1f}'


# ---------------------------------------------------------------- payments
def next_period(b, months, today=None):
    """The period a payment pays for. Paying before the end (or in the grace days) continues from the old
    end date, so a late payment gives no free days; a business that was read-only starts again today."""
    t = today or date.today()
    end = day(b['end_date'])
    if end and (t - end).days <= grace_for(b):
        start = end + timedelta(days=1)
    else:
        start = t
    return start, add_months(start, months) - timedelta(days=1)


def confirm_payment(pid, months=None, admin=''):
    """Confirm a payment: it gets the next invoice number and the business's end date moves forward."""
    p = core.get_platform()
    with core.tx(p):
        pay = p.execute('SELECT * FROM payments WHERE id=?', (pid,)).fetchone()
        if not pay or pay['status'] == 'confirmed':
            raise RuleError('This payment is already confirmed.' if pay else 'Payment not found.')
        b = p.execute('SELECT * FROM businesses WHERE id=?', (pay['business_id'],)).fetchone()
        months = months or pay['months']
        if months < 1 or months > 36:
            raise RuleError('Months must be between 1 and 36.')
        amount, vat, total = amounts(price_of(b), months)
        start, end = next_period(b, months)
        n = (p.execute('SELECT COUNT(*) FROM payments WHERE invoice_no IS NOT NULL').fetchone()[0] or 0) + 1
        while p.execute('SELECT 1 FROM payments WHERE invoice_no=?', (f'INV-{n:06d}',)).fetchone():
            n += 1
        p.execute("UPDATE payments SET status='confirmed', months=?, amount=?, vat=?, total=?, invoice_no=?, "
                  "period_from=?, period_to=?, confirmed_by=?, confirmed_at=datetime('now','localtime'), addons=? "
                  "WHERE id=?",
                  (months, amount, vat, total, f'INV-{n:06d}', start.isoformat(), end.isoformat(), admin,
                   ', '.join(nm for nm, _p in addons_of(b)), pid))
        p.execute('UPDATE businesses SET end_date=?, trial=0 WHERE id=?', (end.isoformat(), b['id']))
    return f'INV-{n:06d}', end


def add_payment(business_id, paid_on, months, reference, method='Bank transfer', note='', sent_by='',
                total=None):
    """A payment told by the business (pending) or typed by the Super Admin (then confirmed at once)."""
    if not day(paid_on):
        raise RuleError('Enter the date of the payment.')
    if months < 1 or months > 36:
        raise RuleError('Months must be between 1 and 36.')
    if not reference.strip():
        raise RuleError('Enter the bank TT / transaction number.')
    p = core.get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (business_id,)).fetchone()
    if not b:
        raise RuleError('Choose a business.')
    amount, vat, due = amounts(price_of(b), months)
    return p.execute('INSERT INTO payments(business_id, paid_on, months, amount, vat, total, method, reference, note, '
                     'sent_by) VALUES (?,?,?,?,?,?,?,?,?,?)',
                     (business_id, paid_on, months, amount, vat, due if total is None else total, method,
                      reference.strip(), note.strip(), sent_by)).lastrowid


def invoice_pdf(pay, b):
    """A4 VAT invoice and receipt for a confirmed payment."""
    import pdfout
    s = settings()
    fm = core.fmt_money
    doc = pdfout.PDF(f"Invoice {pay['invoice_no']}")
    L, R = 42, doc.W - 42
    grey, dark, blue = (0.42, 0.45, 0.5), (0.1, 0.12, 0.16), (0.12, 0.3, 0.62)
    y = 42
    with open(os.path.join(core.BASE_DIR, 'static', 'ag-mark.png'), 'rb') as fh:
        lw = doc.image(fh.read(), L, y, 56, 56)
    x0 = L + (lw + 12 if lw else 0)
    doc.text(x0, y + 14, s['company_name'], 15, True, color=dark)
    yy = y + 28
    for line in [s['company_address'], ' · '.join(v for v in (s['company_phone'], s['company_email']) if v),
                 ' · '.join(v for v in (('TIN: ' + s['company_tin']) if s['company_tin'] else '',
                                        ('VAT reg. no: ' + s['company_vat_no']) if s['company_vat_no'] else '') if v)]:
        if line:
            doc.text(x0, yy, line, 9, color=grey)
            yy += 12
    doc.text(R, y + 14, 'TAX INVOICE / RECEIPT', 14, True, 'right', blue)
    doc.text(R, y + 30, pay['invoice_no'], 10, True, 'right', dark)
    doc.text(R, y + 44, 'PAID', 9, True, 'right', (0.1, 0.45, 0.25))
    y = max(yy, y + 60) + 10
    doc.line(L, y, R, y, 1, blue)
    y += 18
    left = [('Customer', b['name']), ('TIN', b['tin']), ('Address', b['address']), ('Phone', b['phone'])]
    right = [('Invoice date', (pay['confirmed_at'] or '')[:10]), ('Paid on', pay['paid_on']),
             ('Method', pay['method']), ('Reference', pay['reference'])]
    ly = ry = y
    for k, v in left:
        if v:
            doc.text(L, ly, k, 8, color=grey)
            for t in pdfout.wrap(v, 10, 220, bold=(k == 'Customer')):
                doc.text(L + 58, ly, t, 10, k == 'Customer', color=dark)
                ly += 13
    for k, v in right:
        if v:
            doc.text(R - 220, ry, k, 8, color=grey)
            doc.text(R - 150, ry, v, 10, color=dark)
            ry += 13
    y = max(ly, ry) + 14
    doc.rect(L, y, R - L, 18, (0.92, 0.94, 0.98))
    for x, label, al in ((L + 4, 'Description', 'left'), (R - 200, 'Months', 'right'),
                         (R - 100, 'Price / month', 'right'), (R - 4, 'Amount', 'right')):
        doc.text(x, y + 12.5, label, 8.5, True, al, dark)
    y += 18
    monthly = core.rnd(pay['amount'] / pay['months']) if pay['months'] else pay['amount']
    with_addons = f" with {pay['addons']} add-on" if 'addons' in pay.keys() and pay['addons'] else ''
    desc = pdfout.wrap(f"Mizan Smart Business subscription{with_addons}, {pay['period_from']} to {pay['period_to']}",
                       9.5, R - 230 - L)
    for k, t in enumerate(desc):
        doc.text(L + 4, y + 13 + 12 * k, t, 9.5, color=dark)
    doc.text(R - 200, y + 13, str(pay['months']), 9.5, align='right', color=dark)
    doc.text(R - 100, y + 13, fm(monthly), 9.5, align='right', color=dark)
    doc.text(R - 4, y + 13, fm(pay['amount']), 9.5, align='right', color=dark)
    y += 22 + 12 * (len(desc) - 1)
    doc.line(L, y, R, y, 0.4, (0.85, 0.86, 0.88))
    y += 16
    for label, v in (('Subtotal (before VAT)', pay['amount']), (f"VAT {s['vat_rate']}%", pay['vat'])):
        doc.text(R - 100, y, label, 9.5, align='right', color=grey)
        doc.text(R - 4, y, fm(v), 9.5, True, 'right', dark)
        y += 15
    doc.rect(R - 250, y, 250, 24, blue)
    doc.text(R - 240, y + 16, 'TOTAL PAID (ETB)', 11, True, color=(1, 1, 1))
    doc.text(R - 8, y + 16, fm(pay['total']), 12, True, 'right', (1, 1, 1))
    y += 44
    for text in (s['bank_details'], s['invoice_note']):
        for line in pdfout.wrap(text or '', 9, R - L):
            if line:
                doc.text(L, y, line, 9, color=dark)
            y += 12
        y += 6
    doc.text(doc.W / 2, doc.H - 24, f"{s['company_name']} · {pay['invoice_no']}", 7.5, align='center', color=grey)
    return doc.output()


def platform_settings_save(form):
    p = core.get_platform()
    for k in SETTINGS:
        if k not in form and k not in ('price_includes_vat', 'self_signup', 'signup_manual'):
            continue
        v = form.get(k, '').strip()
        if k == 'price_month':
            v = str(core.parse_money(v, 'Price per month', allow_zero=False))
        elif k == 'addon_projects_price':
            v = str(core.parse_money(v or '0', 'Projects & orders add-on price'))
        elif k in ('price_includes_vat', 'self_signup', 'signup_manual'):
            v = '1' if v else '0'
        elif k == 'trial_days' and (not v.isdigit() or not 1 <= int(v) <= 365):
            raise RuleError('The free trial must be 1 to 365 days.')
        elif k in ('vat_rate', 'trial_grace_days', 'grace_days', 'due_soon_days', 'max_users', 'max_branches',
                   'max_storage_mb'):
            if not v.isdigit():
                raise RuleError('Numbers of days, limits and the VAT rate must be whole numbers (0 or more).')
        p.execute('INSERT OR REPLACE INTO platform_settings(key, value) VALUES (?, ?)', (k, v))
    g.pop('psettings', None)


def subscription_of(business_id):
    """The current business's row with its subscription information (for its own pages)."""
    b = core.get_platform().execute('SELECT * FROM businesses WHERE id=?', (business_id,)).fetchone()
    return b, (info(b) if b else None)
