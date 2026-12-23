"""Shared helpers: database access, money/quantity parsing, login and permission checks."""
import hashlib
import os
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from markupsafe import Markup, escape

import pgdb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- permissions
PERMS = {
    'pos': 'Sell at POS',
    'sales_view': 'View sales history',
    'discount': 'Give sale discounts',
    'returns': 'Process customer returns',
    'sales_cancel': 'Cancel sales',
    'payments': 'Record customer / supplier payments',
    'credit': 'Sell on credit (unpaid or partly paid sales)',
    'price_change': 'Change the selling price during a sale',
    'manual_sales': 'Record manual sales (sales made outside the app)',
    'customers': 'Manage customers',
    'products': 'Manage products and categories',
    'inventory': 'View stock and movements',
    'adjust': 'Adjust stock, run stocktakes and transfer stock between branches',
    'purchases': 'Create and manage purchases',
    'receive': 'Receive purchases and supplier returns',
    'suppliers': 'Manage suppliers',
    'expenses': 'Manage expenses',
    'reports': 'View reports, profit and dashboard figures',
    'projects': 'Manage projects',
    'proposals': 'Prepare proposals (quotations) and send them for approval',
    'proposal_approve': 'Approve or reject proposals and record the customer\'s decision',
    'orders': 'Create orders, convert accepted proposals and issue stock to orders / projects',
}
# Terms of Service, Privacy Policy and Security Policy (templates/legal/). Change the version when their text
# changes in an important way: every user is then asked to agree again at the next page they open.
LEGAL_VERSION = '2026-12-23.2'
LEGAL_EFFECTIVE = '23 December 2026'
ADMIN = 'Administrator'
ROLES = [ADMIN, 'Manager', 'Sales Attendant', 'Cashier', 'Inventory Manager', 'Purchaser', 'Accountant',
         'Viewer', 'Pharmacist']
DEFAULT_ROLE_PERMS = {
    'Sales Attendant': ['pos', 'sales_view', 'customers', 'inventory', 'payments', 'credit'],
    'Inventory Manager': ['products', 'inventory', 'adjust', 'purchases', 'receive',
                          'suppliers', 'sales_view'],
    # roles added in v1.2 (existing shops get these defaults once; see init_db)
    'Manager': list(PERMS),  # everything in their branches, but not Users, Settings or Backup
    'Cashier': ['pos', 'sales_view', 'customers', 'inventory', 'payments', 'credit'],
    'Purchaser': ['purchases', 'receive', 'suppliers', 'inventory'],
    'Accountant': ['reports', 'sales_view', 'inventory', 'payments', 'expenses'],
    'Viewer': ['reports', 'sales_view', 'inventory'],
    'Pharmacist': ['pos', 'sales_view', 'customers', 'inventory', 'payments', 'credit', 'returns',
                   'products', 'receive'],
}
# v1.3 projects, proposals and orders: who gets the new permissions by default (once, in existing shops too)
PROJECT_PERMS_V13 = {'Manager': ['projects', 'proposals', 'proposal_approve', 'orders'],
                     'Sales Attendant': ['proposals'], 'Inventory Manager': ['orders']}
NEW_ROLES_V12 = ('Manager', 'Cashier', 'Purchaser', 'Accountant', 'Viewer', 'Pharmacist')
DEFAULT_SETTINGS = {
    'shop_name': 'My Shop',
    'shop_address': '',
    'shop_phone': '',
    'shop_email': '',
    'shop_tin': '',
    'logo_file': '',
    'currency': 'ETB',
    'payment_methods': 'Cash,Bank transfer,Mobile banking,telebirr',
    'units': 'pcs,kg,g,litre,ml,metre,box,pack,dozen,carton,bag,bottle,set,roll,hour,day,job',
    'receipt_footer': 'Thank you for shopping with us!',
    'receipt_size': 'A4',    # or '80mm' for thermal roll printers (see RECEIPT_SIZES)
    'allow_negative': '0',
    'proposal_days': '30',   # a new proposal is valid for this many days
    'proposal_terms': 'Prices are in the currency shown and valid until the date above.\n'
                      'Delivery and installation as agreed after written acceptance.\n'
                      'Payment: 50% advance, the balance on completion.',
    'last_backup': '',
}
RECEIPT_SIZES = ('A4', '80mm')
EXPENSE_CATEGORIES = ['Rent', 'Electricity', 'Water', 'Transportation', 'Salary',
                      'Maintenance', 'Other']


class RuleError(Exception):
    """A business rule was broken; the message is shown to the user."""


# ---------------------------------------------------------------- database
def db_path():
    """The database file of the business being worked on (one SQLite file per business)."""
    return g.get('business_db') or current_app.config['DATABASE']


def connect(path):
    """Open a business (or platform) database: an SQLite file, or with AGINV_DATABASE_URL set, its
    PostgreSQL schema (see pgdb.py; the connection then behaves like an sqlite3 one)."""
    if pgdb.enabled():
        return pgdb.connect(path)
    con = sqlite3.connect(path, isolation_level=None, timeout=15)
    con.row_factory = pgdb.data_row  # sqlite3.Row whose text is marked as data (see i18n.py)
    con.execute('PRAGMA foreign_keys = ON')
    con.execute('PRAGMA journal_mode = WAL')
    return con


def get_db():
    if 'db' not in g:
        g.db = connect(db_path())
        add_branch_view(g.db)
    return g.db


def products_select(con, branch_sql):
    """SELECT list for products with stock and average cost of one branch (alias p, stock row s).

    products.stock is the total of all branches; product_stock holds each branch's own stock and cost.
    A branch that never had the product shows 0 stock and the product's last known cost."""
    cols = [r['name'] for r in con.execute('PRAGMA main.table_info(products)') if r['name'] not in ('stock', 'avg_cost')]
    return ('SELECT ' + ', '.join(f'p.{c}' for c in cols) + ', COALESCE(s.stock, 0) AS stock, '
            'COALESCE(s.avg_cost, p.avg_cost) AS avg_cost, p.stock AS total_stock, s.product_id IS NOT NULL AS in_branch '
            'FROM main.products p LEFT JOIN main.product_stock s ON s.product_id=p.id AND s.branch_id=' + branch_sql)


BRANCH_TABLES = ('sales', 'purchases', 'expenses', 'returns', 'stock_moves', 'stocktakes', 'stock_batches',
                 'purchase_returns', 'projects', 'proposals', 'orders', 'stock_issues')
BRANCH_CHILDREN = (('sale_items', 'sale_id', 'sales'), ('sale_payments', 'sale_id', 'sales'),
                   ('purchase_items', 'purchase_id', 'purchases'), ('purchase_payments', 'purchase_id', 'purchases'),
                   ('stocktake_items', 'stocktake_id', 'stocktakes'), ('batch_moves', 'move_id', 'stock_moves'),
                   ('sale_services', 'sale_id', 'sales'), ('proposal_items', 'proposal_id', 'proposals'),
                   ('proposal_log', 'proposal_id', 'proposals'), ('order_items', 'order_id', 'orders'),
                   ('stock_issue_items', 'issue_id', 'stock_issues'))


def report_db(branch):
    """A read-only connection for the dashboard and reports that sees one branch, or all when branch is None.

    Views for this connection only take the place of the branch tables (same names), so every report
    query works unchanged for one branch or for the whole business. Never write through it."""
    con = connect(db_path())
    if branch:
        b = int(branch)
        for t in BRANCH_TABLES:
            con.execute(f'CREATE TEMP VIEW {t} AS SELECT * FROM main.{t} WHERE branch_id={b}')
        for t, key, parent in BRANCH_CHILDREN:
            con.execute(f'CREATE TEMP VIEW {t} AS SELECT * FROM main.{t} WHERE {key} IN '
                        f'(SELECT id FROM main.{parent} WHERE branch_id={b})')
        con.execute('CREATE TEMP VIEW products AS ' + products_select(con, str(b)))
    else:  # whole business: stock added up, cost weighted over the branches
        cols = [r['name'] for r in con.execute('PRAGMA main.table_info(products)') if r['name'] not in ('stock', 'avg_cost')]
        con.execute('CREATE TEMP VIEW products AS SELECT ' + ', '.join(f'p.{c}' for c in cols) +
                    ', COALESCE(SUM(s.stock), 0) AS stock, CASE WHEN SUM(s.stock) > 0 THEN SUM(s.stock*s.avg_cost)/SUM(s.stock) '
                    'ELSE p.avg_cost END AS avg_cost, p.stock AS total_stock, COUNT(s.product_id) > 0 AS in_branch '
                    'FROM main.products p LEFT JOIN main.product_stock s ON s.product_id=p.id GROUP BY p.id')
    con.execute('CREATE TEMP VIEW pv AS SELECT * FROM temp.products')
    return con


def _current_branch():
    try:
        return branch_id()
    except RuntimeError:  # outside a request
        return 1


def add_branch_view(con):
    """pv = products as seen from the branch the user is working in (a view for this connection only)."""
    con.create_function('cur_branch', 0, _current_branch)
    con.execute('CREATE TEMP VIEW IF NOT EXISTS pv AS ' + products_select(con, 'cur_branch()'))


def close_db(_exc=None):
    for key in ('db', 'pdb', 'rdb'):
        con = g.pop(key, None)
        if con is not None:
            con.close()


@contextmanager
def tx(db=None):
    """All-or-nothing database transaction (write lock taken at start)."""
    db = db or get_db()
    db.execute('BEGIN IMMEDIATE')
    try:
        yield db
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise


def create_sqlite_tables(con):
    """The tables of a business database, as they are now (also used to write a PostgreSQL backup)."""
    with open(os.path.join(BASE_DIR, 'schema.sql'), encoding='utf-8') as f:
        con.executescript(f.read())
    migrate(con)


def db_exists(path):
    return pgdb.schema_exists(path) if pgdb.enabled() else os.path.exists(path)


def drop_db(path):
    """Delete a business database for good (its file, or its PostgreSQL schema)."""
    if pgdb.enabled():
        pgdb.drop(path)
        return
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)


def files_dir():
    """Folder for files kept next to the data (business logos)."""
    if pgdb.enabled():
        return current_app.config['DATA_DIR']
    return os.path.dirname(os.path.abspath(platform_path()))


def init_db(path, seed_starters=True, backup_dir=None):
    """Create a business database's tables and default data if missing. Safe to run on every start."""
    if not pgdb.enabled():
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    con = connect(path)
    create_sqlite_tables(con)
    for k, v in DEFAULT_SETTINGS.items():
        con.execute('INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)', (k, v))
    if not con.execute('SELECT 1 FROM role_permissions LIMIT 1').fetchone():
        for role, perms in DEFAULT_ROLE_PERMS.items():
            con.executemany('INSERT INTO role_permissions VALUES (?, ?)', [(role, p) for p in perms])
    if not con.execute('SELECT 1 FROM expense_categories LIMIT 1').fetchone():
        con.executemany('INSERT INTO expense_categories(name) VALUES (?)',
                        [(n,) for n in EXPENSE_CATEGORIES])
    if not con.execute('SELECT 1 FROM branches LIMIT 1').fetchone():
        con.execute("INSERT INTO branches(id, code, name) VALUES (1, 'MAIN', 'Main branch')")
    if not con.execute('SELECT 1 FROM product_stock LIMIT 1').fetchone():  # stock from before branches: Main
        con.execute('INSERT INTO product_stock(product_id, branch_id, stock, avg_cost) '
                    'SELECT id, 1, stock, avg_cost FROM products')
    if not con.execute("SELECT 1 FROM settings WHERE key='credit_perm_added'").fetchone():
        # selling on credit became its own permission: roles that could sell keep that right
        con.execute("INSERT OR IGNORE INTO role_permissions SELECT role, 'credit' FROM role_permissions WHERE perm='pos'")
        con.execute("INSERT INTO settings(key, value) VALUES ('credit_perm_added', '1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='roles_v12_added'").fetchone():
        # v1.2 roles: give them their default permissions once (a role the admin already set is left alone)
        for role in NEW_ROLES_V12:
            if not con.execute('SELECT 1 FROM role_permissions WHERE role=?', (role,)).fetchone():
                con.executemany('INSERT INTO role_permissions VALUES (?, ?)',
                                [(role, p) for p in DEFAULT_ROLE_PERMS[role]])
        con.execute("INSERT INTO settings(key, value) VALUES ('roles_v12_added', '1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='project_perms_added'").fetchone():
        for role, perms in PROJECT_PERMS_V13.items():
            con.executemany('INSERT OR IGNORE INTO role_permissions VALUES (?, ?)', [(role, p) for p in perms])
        con.execute("INSERT INTO settings(key, value) VALUES ('project_perms_added', '1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='units_list_v14'").fetchone():
        # units became a managed list: units typed before (products, proposal and order lines) join it,
        # and the service units used on proposals are offered too
        row = con.execute("SELECT value FROM settings WHERE key='units'").fetchone()
        have = split_units(row['value'] if row else DEFAULT_SETTINGS['units'])
        used = [r[0] for r in con.execute("SELECT unit FROM products UNION ALL SELECT unit FROM proposal_items "
                                          "UNION ALL SELECT unit FROM order_items")]
        merged = split_units(','.join(have + used + ['hour', 'day', 'job']))
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('units', ?)", (','.join(merged),))
        con.execute("INSERT INTO settings(key, value) VALUES ('units_list_v14', '1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='telebirr_v15'").fetchone():
        # telebirr joins the payment methods of existing businesses once (an admin can take it off again)
        row = con.execute("SELECT value FROM settings WHERE key='payment_methods'").fetchone()
        if row and 'telebirr' not in row['value'].lower().replace(' ', ''):
            con.execute("UPDATE settings SET value=? WHERE key='payment_methods'",
                        (row['value'].rstrip(', ') + ',telebirr',))
        con.execute("INSERT INTO settings(key, value) VALUES ('telebirr_v15', '1')")
    open_batches(con, path, backup_dir)
    if seed_starters:
        seed_users(con)
    # every user works in at least one branch (users from before branches existed: the Main branch)
    con.execute('INSERT OR IGNORE INTO user_branches(user_id, branch_id) SELECT id, 1 FROM users '
                'WHERE id NOT IN (SELECT user_id FROM user_branches)')
    con.close()


# One starter login per role: (username, full name, role, starter password).
# Created once per database; afterwards the administrator manages them in Users.
# Starter logins. Only add to the END of this list: each database remembers how many it has
# seeded (settings 'seeded_role_users'), so new entries are added to existing shops once.
STARTER_USERS = [
    ('admin', 'Administrator', ADMIN, 'admin123'),
    ('cashier', 'Cashier', 'Sales Attendant', 'cashier123'),
    ('storekeeper', 'Store keeper', 'Inventory Manager', 'store123'),
    ('cashier2', 'Cashier 2', 'Sales Attendant', 'sales222'),
    ('cashier3', 'Cashier 3', 'Sales Attendant', 'sales333'),
    ('manager', 'Branch manager', 'Manager', 'manager123'),
    ('cashdesk', 'Cash desk', 'Cashier', 'cashdesk123'),
    ('purchaser', 'Purchaser', 'Purchaser', 'buyer123'),
    ('accountant', 'Accountant', 'Accountant', 'account123'),
    ('viewer', 'Auditor', 'Viewer', 'viewer123'),
    ('pharmacist', 'Pharmacist', 'Pharmacist', 'pharma123'),
]


def seed_users(con):
    from werkzeug.security import generate_password_hash
    row = con.execute("SELECT value FROM settings WHERE key='seeded_role_users'").fetchone()
    done = 0 if row is None else (3 if row['value'] == '1' else int(row['value']))  # '1' = first 3 (v1.1)
    for username, name, role, pw in STARTER_USERS[done:]:
        con.execute('INSERT OR IGNORE INTO users(username, full_name, password_hash, role) VALUES (?,?,?,?)',
                    (username, name, generate_password_hash(pw), role))
    if done != len(STARTER_USERS):
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('seeded_role_users', ?)",
                    (str(len(STARTER_USERS)),))


_starter_checked = {}  # (username, password hash) -> bool; a new password means a new hash


def uses_starter_password(user):
    """True while a starter login still has its starter password.

    Checking a password hash is slow on purpose (about 0.1 s, more on shared hosting), so the answer is
    remembered for as long as the user's password stays the same."""
    from werkzeug.security import check_password_hash
    key = (user['username'].lower(), user['password_hash'])
    if key not in _starter_checked:
        if len(_starter_checked) > 1000:
            _starter_checked.clear()
        pw = next((pw for username, _n, _r, pw in STARTER_USERS if key[0] == username), None)
        _starter_checked[key] = bool(pw) and check_password_hash(user['password_hash'], pw)
    return _starter_checked[key]


# Columns added after version 1.0: (table, column, definition). Applied once to older databases.
MIGRATIONS = [
    ('expenses', 'reversal_of', 'INTEGER REFERENCES expenses(id)'),
    # version 2: every branch-level record belongs to a branch (existing data: the Main branch, id 1)
    ('sales', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('purchases', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('stock_moves', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('stocktakes', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('expenses', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('returns', 'branch_id', 'INTEGER NOT NULL DEFAULT 1'),
    ('audit_log', 'branch_id', 'INTEGER'),
    ('users', 'must_change', 'INTEGER NOT NULL DEFAULT 0'),   # 1 = password was reset; choose a new one at login
    ('users', 'phone', "TEXT NOT NULL DEFAULT ''"),       # optional contact phone of the user
    ('users', 'agreed_version', "TEXT NOT NULL DEFAULT ''"),  # Terms/Privacy/Security version the user agreed to
    ('users', 'agreed_at', "TEXT NOT NULL DEFAULT ''"),
    # FIFO batches and payments: the TT number / bank or mobile reference of each payment
    ('sale_payments', 'reference', "TEXT NOT NULL DEFAULT ''"),
    ('purchase_payments', 'reference', "TEXT NOT NULL DEFAULT ''"),
    # requirements update v1.1: serial numbers, flexible selling price, manual sales, purchase returns
    ('products', 'serial_tracked', 'INTEGER NOT NULL DEFAULT 0'),
    ('purchase_items', 'expiry', 'TEXT'),
    ('purchase_items', 'serials', "TEXT NOT NULL DEFAULT ''"),      # serial numbers typed on a draft
    ('sale_items', 'default_price', 'INTEGER'),     # the product's selling price at the time; price = actual
    ('sale_items', 'price_by', 'INTEGER'),          # user who changed the price (NULL = default price)
    ('sales', 'manual', 'INTEGER NOT NULL DEFAULT 0'),     # 1 = sale made outside the app, recorded later
    ('sales', 'entered_by', 'INTEGER'),             # user who recorded it (user_id = the actual seller)
    ('sales', 'no_stock', 'INTEGER NOT NULL DEFAULT 0'),   # 1 = stock was already taken out before recording
    ('sales', 'notes', "TEXT NOT NULL DEFAULT ''"),
    ('returns', 'return_id', 'INTEGER'),            # purchase return document (purchase_returns)
    # warranty (months, 0 = none): to the customer from the sale date, from the supplier from the purchase date
    ('products', 'warranty_months', 'INTEGER NOT NULL DEFAULT 0'),
    ('products', 'supplier_warranty_months', 'INTEGER NOT NULL DEFAULT 0'),
    ('serials', 'warranty_until', 'TEXT'),           # customer warranty end, set when the item is sold
    ('serials', 'supplier_warranty_until', 'TEXT'),  # supplier warranty end, set when the item is purchased
    ('stocktake_items', 'serials', "TEXT NOT NULL DEFAULT ''"),  # serial numbers scanned at the count
    # v1.3 projects, proposals and orders: which order (line) a sale delivers
    ('sales', 'order_id', 'INTEGER'),
    ('sale_items', 'order_item_id', 'INTEGER'),
]
DEFAULT_PASSWORD = '123456'   # what "Reset to default password" sets; the user must change it at next login


def migrate(con):
    for table, col, definition in MIGRATIONS:
        cols = {r['name'] for r in con.execute(f'PRAGMA table_info({table})')}
        if col not in cols:
            con.execute(f'ALTER TABLE {table} ADD COLUMN {col} {definition}')
    # older sales: sold at the default price, recorded by the seller
    con.execute('UPDATE sale_items SET default_price=price WHERE default_price IS NULL')
    con.execute('UPDATE sales SET entered_by=user_id WHERE entered_by IS NULL')


def open_batches(con, path, backup_dir=None):
    """Once, when FIFO batches arrive: the stock each branch already holds becomes one opening batch
    per product at its average cost. A copy of the database is kept first."""
    if con.execute("SELECT 1 FROM settings WHERE key='batches_ready'").fetchone():
        return
    rows = con.execute('SELECT * FROM product_stock WHERE stock > 0.0005').fetchall()
    if rows and not con.execute('SELECT 1 FROM stock_batches LIMIT 1').fetchone():
        dest_dir = backup_dir or os.path.join(BASE_DIR, 'backups')
        os.makedirs(dest_dir, exist_ok=True)
        name = os.path.splitext(os.path.basename(str(path).replace('pg:', '')))[0]
        out = sqlite3.connect(os.path.join(dest_dir, f'{name}-before-batches-{datetime.now():%Y%m%d-%H%M%S}.db'))
        con.backup(out)
        out.close()
        day = date.today().isoformat()
        con.execute('BEGIN IMMEDIATE')
        try:
            for r in rows:
                bid = con.execute("INSERT INTO stock_batches(product_id, branch_id, source, ref_no, received, qty, "
                                  "remaining, unit_cost) VALUES (?,?,'opening','OPENING',?,?,?,?)",
                                  (r['product_id'], r['branch_id'], day, r['stock'], r['stock'], r['avg_cost'])).lastrowid
                mid = con.execute("INSERT INTO stock_moves(product_id, qty, move_type, ref_type, ref_no, unit_cost, "
                                  "balance, reason, branch_id) VALUES (?, 0, 'batch_open', 'batch', 'OPENING', ?, ?, "
                                  "'Stock on hand became an opening batch (FIFO)', ?)",
                                  (r['product_id'], r['avg_cost'], r['stock'], r['branch_id'])).lastrowid
                con.execute('INSERT INTO batch_moves(batch_id, move_id, qty, unit_cost) VALUES (?,?,?,?)',
                            (bid, mid, r['stock'], r['avg_cost']))
            con.execute("INSERT INTO settings(key, value) VALUES ('batches_ready', ?)", (day,))
            con.execute('COMMIT')
        except BaseException:
            con.execute('ROLLBACK')
            raise
    else:
        con.execute("INSERT INTO settings(key, value) VALUES ('batches_ready', ?)", (date.today().isoformat(),))


# ---------------------------------------------------------------- businesses (platform)
# Each business has its own SQLite file, so one business can never read another's data.
# A small platform file lists the businesses and which business each username belongs to.
PLATFORM_SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  db_file TEXT NOT NULL,                 -- relative to the platform file's folder (or absolute)
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS logins (
  username TEXT PRIMARY KEY COLLATE NOCASE,   -- usernames are unique across all businesses
  business_id INTEGER NOT NULL REFERENCES businesses(id),
  is_super INTEGER NOT NULL DEFAULT 0         -- Super Admin: manages the businesses
);
"""


def platform_path():
    return current_app.config['PLATFORM_DB']


def business_file(platform, row):
    if row['db_file'].startswith('pg:'):  # a PostgreSQL schema
        return row['db_file']
    return os.path.join(os.path.dirname(os.path.abspath(platform)), row['db_file'])


def sync_logins(pcon, business_id, bcon):
    """Make every user of a business findable at login (new usernames only)."""
    for u in bcon.execute('SELECT username FROM users'):
        pcon.execute('INSERT OR IGNORE INTO logins(username, business_id) VALUES (?, ?)',
                     (u['username'], business_id))


def code_stamp(pcon):
    """Fingerprint of the code that sets up the databases, and of the list of businesses."""
    h = hashlib.sha256()
    for name in ('schema.sql', 'core.py', 'saas.py', 'pgdb.py'):
        with open(os.path.join(BASE_DIR, name), 'rb') as f:
            h.update(f.read())
    for b in pcon.execute('SELECT id, db_file FROM businesses ORDER BY id'):
        h.update(f'{b["id"]}:{b["db_file"]};'.encode())
    return h.hexdigest()


def _stamp_done(pcon):
    try:
        row = pcon.execute("SELECT value FROM platform_settings WHERE key='setup_stamp'").fetchone()
    except sqlite3.Error:  # first start: no settings table yet
        return False
    return bool(row) and row['value'] == code_stamp(pcon)


def _files_done(pcon, platform, stamp):
    """SQLite: has every business file been set up by this code? Each file carries a mark of the set-up
    that last checked it (PRAGMA user_version), so a file swapped or restored by hand is checked again."""
    mark = int(stamp[:7], 16)
    for b in pcon.execute('SELECT * FROM businesses').fetchall():
        path = business_file(platform, b)
        if not os.path.exists(path):
            return False
        con = sqlite3.connect(path)
        try:
            if con.execute('PRAGMA user_version').fetchone()[0] != mark:
                return False
        finally:
            con.close()
    return True


def init_platform(platform, first_db, backup_dir=None):
    """Create the platform file. The first time, the existing shop becomes business 1 and its
    administrators become Super Admins. Then bring every business database up to date.

    This is skipped when nothing changed since the last start (same code, same businesses, and with SQLite
    the same files): hosts such as cPanel start the app again after every quiet spell, and checking each
    business takes time there."""
    pcon = connect(platform)
    pcon.executescript(PLATFORM_SCHEMA)
    if _stamp_done(pcon) and (pgdb.enabled() or _files_done(pcon, platform, code_stamp(pcon))):
        pcon.close()
        return
    if not pcon.execute('SELECT 1 FROM businesses LIMIT 1').fetchone():
        try:
            rel = (first_db if str(first_db).startswith('pg:') else
                   os.path.relpath(os.path.abspath(first_db), os.path.dirname(os.path.abspath(platform))))
        except ValueError:  # another drive on Windows
            rel = os.path.abspath(first_db)
        init_db(first_db, backup_dir=backup_dir)
        bcon = connect(first_db)
        name = (bcon.execute("SELECT value FROM settings WHERE key='shop_name'").fetchone() or ['My Shop'])[0]
        pcon.execute("INSERT INTO businesses(id, code, name, db_file) VALUES (1, 'MAIN', ?, ?)", (name, rel))
        sync_logins(pcon, 1, bcon)
        for u in bcon.execute('SELECT username FROM users WHERE role=?', (ADMIN,)):
            pcon.execute('UPDATE logins SET is_super=1 WHERE username=?', (u['username'],))
        bcon.close()
    for b in pcon.execute('SELECT * FROM businesses').fetchall():
        path = business_file(platform, b)
        init_db(path, seed_starters=(b['id'] == 1), backup_dir=backup_dir)
        bcon = connect(path)
        sync_logins(pcon, b['id'], bcon)
        bcon.close()
    import saas  # subscriptions, payments and the Mizan Platform administrators
    saas.init(pcon, platform)
    saas.first_admins(pcon, platform)
    stamp = code_stamp(pcon)
    if not pgdb.enabled():
        for b in pcon.execute('SELECT * FROM businesses').fetchall():
            bcon = connect(business_file(platform, b))
            bcon.execute(f'PRAGMA user_version = {int(stamp[:7], 16)}')
            bcon.close()
    pcon.execute("INSERT OR REPLACE INTO platform_settings(key, value) VALUES ('setup_stamp', ?)", (stamp,))
    pcon.close()


def get_platform():
    if 'pdb' not in g:
        g.pdb = connect(platform_path())
    return g.pdb


def phone_ok(text):
    """A phone number someone can call: digits (spaces, dashes, brackets and a leading + allowed), 9 to 15 digits."""
    t = (text or '').strip()
    digits = sum(c.isdigit() for c in t)
    return 9 <= digits <= 15 and all(c.isdigit() or c in ' -()+' for c in t) and '+' not in t[1:]


def create_business(name, code, admin_username, admin_name, admin_password, trial=True):
    """New business with its own database file, a Main branch and its first administrator."""
    from werkzeug.security import generate_password_hash
    name, code, admin_username = name.strip(), code.strip().upper(), admin_username.strip()
    if not name or not code or not admin_username or not admin_name.strip():
        raise RuleError('Business name, code, admin username and admin name are required.')
    if not code.isalnum() or len(code) > 10:
        raise RuleError('The business code must be letters and digits only, up to 10.')
    if len(admin_password) < 6:
        raise RuleError('The admin password must be at least 6 characters.')
    platform = platform_path()
    p = get_platform()
    if p.execute('SELECT 1 FROM businesses WHERE code=?', (code,)).fetchone():
        raise RuleError('Another business already uses this code.')
    if p.execute('SELECT 1 FROM logins WHERE username=?', (admin_username,)).fetchone():
        raise RuleError('This username is already taken.')
    # never reuse the number of a deleted business: its history in Mizan Platform still names it
    bid = max(p.execute('SELECT MAX(id) FROM businesses').fetchone()[0] or 0,
              p.execute('SELECT MAX(business_id) FROM platform_log').fetchone()[0] or 0) + 1
    rel = f'pg:biz_{bid}' if str(platform).startswith('pg:') else f'biz-{bid}.db'
    path = business_file(platform, {'db_file': rel})
    init_db(path, seed_starters=False)
    bcon = connect(path)
    bcon.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('seeded_role_users', ?)",
                 (str(len(STARTER_USERS)),))
    bcon.execute("UPDATE settings SET value=? WHERE key='shop_name'", (name,))
    uid = bcon.execute('INSERT INTO users(username, full_name, password_hash, role) VALUES (?,?,?,?)',
                       (admin_username, admin_name.strip(), generate_password_hash(admin_password), ADMIN)).lastrowid
    bcon.execute('INSERT INTO user_branches(user_id, branch_id) VALUES (?, 1)', (uid,))
    bcon.close()
    p.execute('INSERT INTO businesses(id, code, name, db_file) VALUES (?,?,?,?)', (bid, code, name, rel))
    p.execute('INSERT INTO logins(username, business_id) VALUES (?, ?)', (admin_username, bid))
    if trial:  # a newly registered business starts on the free trial (length set in Mizan Platform)
        import saas
        saas.start_trial(p, bid)
    return bid


REG_FIELDS = ('name', 'code', 'contact', 'phone', 'email', 'tin', 'address', 'notes')
REG_TO_SETTING = {'name': 'shop_name', 'phone': 'shop_phone', 'email': 'shop_email', 'tin': 'shop_tin',
                  'address': 'shop_address'}  # registration fields the business shows on receipts and its profile


def record_agreement(bid, username, ip=''):
    """The person who registered a business ticked "I agree": record it on their user, with the time."""
    b = get_platform().execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    con = connect(business_file(platform_path(), b))
    try:
        con.execute("UPDATE users SET agreed_version=?, agreed_at=datetime('now','localtime') WHERE username=?",
                    (LEGAL_VERSION, username))
        con.execute('INSERT INTO audit_log(action, details) VALUES (?, ?)',
                    ('terms_agreed', f'version {LEGAL_VERSION} at registration from {ip}'))
    finally:
        con.close()


def save_registration(bid, form):
    """Edit a business's registration details (Mizan Platform or Super Admin). The name, phone, e-mail,
    TIN and address are copied to the business's own profile so receipts and the top bar match."""
    p = get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        raise RuleError('Business not found.')
    v = {k: (form.get(k) if form.get(k) is not None else (b[k] or '')).strip() for k in REG_FIELDS}
    v['code'] = v['code'].upper()
    if not v['name'] or not v['code']:
        raise RuleError('The business name and code are required.')
    if not v['code'].isalnum() or len(v['code']) > 10:
        raise RuleError('The business code must be letters and digits only, up to 10.')
    if p.execute('SELECT 1 FROM businesses WHERE code=? AND id<>?', (v['code'], bid)).fetchone():
        raise RuleError('Another business already uses this code.')
    p.execute('UPDATE businesses SET name=?, code=?, contact=?, phone=?, email=?, tin=?, address=?, notes=? '
              'WHERE id=?', tuple(v[k] for k in REG_FIELDS) + (bid,))
    path = business_file(platform_path(), b)
    if db_exists(path):
        con = connect(path)
        try:
            for k, key in REG_TO_SETTING.items():
                con.execute('UPDATE settings SET value=? WHERE key=?', (v[k], key))
        finally:
            con.close()
    if g.get('business') and g.business['id'] == bid:
        g.pop('settings', None)
    return v


# What a business has recorded. Any row here means real use, so the business can no longer be deleted
# (close, suspend or deactivate it instead). Products, customers, suppliers and users are only set-up.
ACTIVITY_TABLES = (('sales', 'sales'), ('sale_payments', 'customer payments'), ('returns', 'returns'),
                   ('purchases', 'purchases'), ('purchase_payments', 'supplier payments'),
                   ('purchase_returns', 'purchase returns'), ('stock_moves', 'stock movements'),
                   ('transfers', 'transfers'), ('stocktakes', 'stock counts'), ('expenses', 'expenses'),
                   ('serials', 'serial numbers'), ('projects', 'projects'), ('proposals', 'proposals'),
                   ('orders', 'orders'), ('stock_issues', 'stock issues'))


def business_activity(bid, own=None):
    """Why a business cannot be deleted: a list of reasons, empty when it may be deleted."""
    p = get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        return ['Business not found.']
    why = []
    if bid == 1:
        why.append('The first business (the one that runs Mizan) can never be deleted.')
    elif bid == own:
        why.append('You cannot delete the business you are logged in to.')
    n = p.execute('SELECT COUNT(*) FROM payments WHERE business_id=?', (bid,)).fetchone()[0]
    if n:
        why.append(f'It has {n} subscription payment(s); their VAT invoices must be kept.')
    path = business_file(platform_path(), b)
    if db_exists(path):
        con = connect(path)
        try:
            used = []
            for table, label in ACTIVITY_TABLES:
                c = con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                if c:
                    used.append(f'{c} {label}')
        finally:
            con.close()
        if used:
            why.append('It has transactions: ' + ', '.join(used) + '.')
    return why


def delete_business(bid, typed_code, own=None):
    """Delete a business that was never used: its data file (or PostgreSQL schema), its logo and its
    usernames, so the code and usernames can be used again. Refused for any business with transactions."""
    p = get_platform()
    b = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
    if not b:
        raise RuleError('Business not found.')
    why = business_activity(bid, own)
    if why:
        raise RuleError(why[0])
    if (typed_code or '').strip().upper() != b['code'].upper():
        raise RuleError(f"Type the business code {b['code']} to confirm the deletion. Nothing was deleted.")
    path = business_file(platform_path(), b)
    if path == business_file(platform_path(), {'db_file': p.execute(
            'SELECT db_file FROM businesses WHERE id=1').fetchone()['db_file']}):
        raise RuleError('This business shares its data with the first business and cannot be deleted.')
    users = [r['username'] for r in p.execute('SELECT username FROM logins WHERE business_id=?', (bid,))]
    if db_exists(path):  # data first: if the file is locked, the business stays as it was
        try:
            drop_db(path)
        except OSError:
            raise RuleError('The business data file is in use. Try again in a minute. Nothing was deleted.')
    p.execute('DELETE FROM logins WHERE business_id=?', (bid,))
    p.execute('DELETE FROM businesses WHERE id=?', (bid,))
    for ext in ('.png', '.jpg', '.jpeg'):
        f = os.path.join(files_dir(), 'logos', f'business-{bid}{ext}')
        if os.path.exists(f):
            os.remove(f)
    return {'code': b['code'], 'name': b['name'], 'users': users}


def logo_path():
    """Absolute path of the current business's logo file, or None."""
    name = setting('logo_file')
    # only this business's own logo file: a value such as '../platform.db' (from a crafted backup)
    # must never let one business read another business's data or the secret key
    b = g.get('business')
    if not b or not name or name not in {f"business-{b['id']}{e}" for e in ('.png', '.jpg', '.jpeg')}:
        return None
    path = os.path.join(files_dir(), 'logos', name)
    return path if os.path.exists(path) else None


def username_taken(username, business_id):
    """True if another business already uses this username."""
    r = get_platform().execute('SELECT business_id FROM logins WHERE username=?', (username,)).fetchone()
    return bool(r) and r['business_id'] != business_id


def register_login(old, new, business_id):
    """Keep the platform's username list in step with a business's users."""
    p = get_platform()
    if old and old.lower() != new.lower():
        p.execute('UPDATE logins SET username=? WHERE username=? AND business_id=?', (new, old, business_id))
    p.execute('INSERT OR IGNORE INTO logins(username, business_id) VALUES (?, ?)', (new, business_id))


def setting(key):
    if 'settings' not in g:
        g.settings = {r['key']: r['value'] for r in get_db().execute('SELECT * FROM settings')}
    return g.settings.get(key, DEFAULT_SETTINGS.get(key, ''))


def split_units(text):
    """A comma separated list of units, cleaned: no blanks, no repeats (case is ignored), order kept."""
    out, seen = [], set()
    for u in str(text or '').split(','):
        u = ' '.join(u.split())[:20]
        if u and u.lower() not in seen:
            seen.add(u.lower())
            out.append(u)
    return out


def units(current=None):
    """Units of measure offered in the unit lists (Admin -> Business profile), plus a record's own unit."""
    out = split_units(setting('units')) or ['pcs']
    if current and current.lower() not in {u.lower() for u in out}:
        out.append(current)
    return out


def unit_value(text):
    """The unit typed or chosen on a form, checked, and spelled as in the business's list if it is there."""
    u = ' '.join(str(text or '').split())
    if ',' in u or len(u) > 20:
        raise RuleError('A unit of measure is one short word (up to 20 letters, no commas).')
    for x in units():
        if x.lower() == u.lower():
            return x
    return u


def remember_unit(db, u):
    """A new unit (added with "+ New unit…" on a form, or found in an Excel import) joins the list."""
    if not u or u.lower() in {x.lower() for x in units()}:
        return
    db.execute("UPDATE settings SET value=? WHERE key='units'", (','.join(units() + [u]),))
    g.pop('settings', None)
    audit('unit_add', u, db)


def payment_methods():
    return [m.strip() for m in setting('payment_methods').split(',') if m.strip()]


def audit(action, details='', db=None):
    (db or get_db()).execute('INSERT INTO audit_log(user_id, action, details, branch_id) VALUES (?,?,?,?)',
                             (g.user['id'] if g.get('user') else None, action, details,
                              g.branch['id'] if g.get('branch') else None))


def _tables():
    """Every business table, in schema.sql order."""
    import re
    with open(os.path.join(BASE_DIR, 'schema.sql'), encoding='utf-8') as f:
        return re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)', f.read())


def used_in(db, rid, columns, skip=()):
    """Safe delete: the first table that still has a row pointing at record `rid` through one of `columns`
    (a set of column names, or a function name -> True), or None when nothing uses it and it may be deleted."""
    match = columns if callable(columns) else columns.__contains__
    for t in _tables():
        if t in skip:
            continue
        for c in db.execute(f'PRAGMA table_info({t})'):
            if match(c['name']) and db.execute(f'SELECT 1 FROM {t} WHERE {c["name"]}=? LIMIT 1', (rid,)).fetchone():
                return t
    return None


def next_no(db, prefix, table, col):
    """Next document number like MAIN-S-000042 (branch code first). Call inside tx() so numbers never collide."""
    if g.get('branch'):
        prefix = f"{g.branch['code']}-{prefix}"
    row = db.execute(f'SELECT MAX(id) AS m FROM {table}').fetchone()
    n = (row['m'] or 0) + 1
    while True:
        no = f'{prefix}-{n:06d}'
        if not db.execute(f'SELECT 1 FROM {table} WHERE {col}=?', (no,)).fetchone():
            return no
        n += 1


def backup_db(dest_dir=None, keep=30):
    """Copy the live database safely to backups/ (SQLite online backup)."""
    dest_dir = dest_dir or current_app.config['BACKUP_DIR']
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, f"shop-{datetime.now():%Y%m%d-%H%M%S}.db")
    src = connect(db_path())
    out = sqlite3.connect(dest)
    src.backup(out)
    out.close()
    src.close()
    files = sorted(f for f in os.listdir(dest_dir) if f.startswith('shop-') and f.endswith('.db'))
    for old in files[:-keep]:
        os.remove(os.path.join(dest_dir, old))
    return dest


def backup_before_upgrade(path, dest_dir):
    """Before the first start of version 2 (businesses and branches), keep a copy of the old data."""
    if pgdb.enabled() or not os.path.exists(path):
        return None
    con = connect(path)
    try:
        old = (con.execute("SELECT 1 FROM sqlite_master WHERE name='products'").fetchone()
               and not con.execute("SELECT 1 FROM sqlite_master WHERE name='branches'").fetchone())
        if not old:
            return None
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, f"shop-before-v2-{datetime.now():%Y%m%d-%H%M%S}.db")
        out = sqlite3.connect(dest)
        con.backup(out)
        out.close()
        return dest
    finally:
        con.close()


def daily_backup():
    today = date.today().isoformat()
    if setting('last_backup') == today:
        return
    backup_db()
    get_db().execute("UPDATE settings SET value=? WHERE key='last_backup'", (today,))
    g.pop('settings', None)


def restore_db(uploaded_path):
    con = sqlite3.connect(uploaded_path)
    try:
        ok = con.execute("SELECT 1 FROM sqlite_master WHERE name='products'").fetchone()
        if not ok:
            raise RuleError('This file is not an Mizan backup.')
    except sqlite3.DatabaseError:
        raise RuleError('This file is not a valid database backup.')
    finally:
        con.close()
    backup_db()  # keep a copy of the current data first
    close_db()
    if pgdb.enabled():  # the backup file's data goes into this business's schema
        con = connect(db_path())
        try:
            con.load_sqlite(uploaded_path)
        finally:
            con.close()
        init_db(db_path(), seed_starters=False)
        return
    shutil.copyfile(uploaded_path, db_path())
    for ext in ('-wal', '-shm'):
        if os.path.exists(db_path() + ext):
            os.remove(db_path() + ext)
    init_db(db_path(), seed_starters=False)  # an older backup gets the newer tables (and opening batches)


# ---------------------------------------------------------------- numbers
def rnd(x):
    """Round a number of cents to a whole cent (half up)."""
    return int(Decimal(str(x)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def parse_money(s, field='Amount', allow_zero=True):
    s = (s or '').replace(',', '').strip() or '0'
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise RuleError(f'{field} must be a number.')
    if d < 0 or (not allow_zero and d == 0):
        raise RuleError(f'{field} must be greater than zero.' if not allow_zero
                        else f'{field} cannot be negative.')
    return int((d * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def parse_qty(s, field='Quantity', allow_zero=False, allow_negative=False):
    s = (s or '').replace(',', '').strip()
    try:
        q = round(float(Decimal(s)), 3)
    except (InvalidOperation, ValueError):
        raise RuleError(f'{field} must be a number.')
    if (q < 0 and not allow_negative) or (q == 0 and not allow_zero):
        raise RuleError(f'{field} must be greater than zero.')
    return q


def fmt_money(cents):
    cents = rnd(cents or 0)
    sign = '-' if cents < 0 else ''
    cents = abs(cents)
    return f'{sign}{cents // 100:,}.{cents % 100:02d}'


def fmt_qty(q):
    q = round(q or 0, 3)
    return f'{q:,.3f}'.rstrip('0').rstrip('.') if q != int(q) else f'{int(q):,}'


def fmt_num(v):
    """A count with thousands commas: 1234567 -> '1,234,567'. Text is returned unchanged."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return '' if v is None else v
    return fmt_qty(v)


def cost_warning(cost, price):
    """Warning text when a cost (cents) is above the selling price (cents), else ''.
    Typical cause: extra zeros, or the cost of a whole crate typed for one bottle. It warns, never blocks."""
    cost, price = rnd(cost or 0), rnd(price or 0)
    if cost <= 0 or cost <= price:
        return ''
    d = fmt_money(cost - price)
    msg = f'Cost {fmt_money(cost)} is above the selling price {fmt_money(price)} by {d}. Each one sold loses {d}.'
    if price > 0 and cost >= 10 * price:
        msg += (f' The cost is {round(cost / price):,} times the selling price: check for extra zeros, '
                'or a whole pack or crate cost typed for one item.')
    return msg


def money_input(cents):
    """Value for an <input> (no thousands separator)."""
    return fmt_money(cents).replace(',', '')


def fmt_signed(cents):
    """Money with a sign and a colour: green +1,000.00 (good), red −1,000.00 (bad), grey 0.00 (neutral)."""
    c = rnd(cents or 0)
    if c > 0:
        return Markup(f'<span class="vpos" title="positive">+{fmt_money(c)}</span>')
    if c < 0:
        return Markup(f'<span class="vneg" title="negative">−{fmt_money(-c)}</span>')
    return Markup(f'<span class="vzero">{fmt_money(0)}</span>')


def today():
    return date.today().isoformat()


def date_range():
    """Read ?start=&end= from the query string (defaults: this month)."""
    t = date.today()
    start = request.args.get('start') or t.replace(day=1).isoformat()
    end = request.args.get('end') or t.isoformat()
    return start, end


# ---------------------------------------------------------------- auth
def keep_form(target):
    """Saving a form failed and the user is sent back to the page `target` (a URL): remember what was typed
    (serial numbers and all), so that page shows it again instead of empty boxes. Read back with kept()."""
    data = {k: (v if len(v) > 1 else v[0]) for k, v in request.form.lists() if k not in ('csrf_token', 'once')}
    data['_for'] = target.split('?')[0]
    session['kept'] = data
    return redirect(target)


def drop_kept():
    """Typed values are only for the page the user is sent back to: forget them anywhere else."""
    k = session.get('kept')
    if k and request.method == 'GET' and k.get('_for') != request.path and not request.path.startswith('/static'):
        session.pop('kept', None)


def kept(name=None, default=''):
    """What the user typed in a form that failed (see keep_form); empty once it has been shown."""
    if '_kept' not in g:
        k = session.get('kept') or {}
        g._kept = session.pop('kept') if k.get('_for') == request.path else {}
    if name is None:
        return g._kept
    v = g._kept.get(name, default)
    return v if v is not None else default


def can(perm):
    u = g.get('user')
    if not u:
        return False
    return u['role'] == ADMIN or perm in g.perms


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.get('user'):
            return redirect(url_for('auth.login', next=request.path))
        return view(*a, **kw)
    return wrapped


def requires(*perms):
    """Allow the view if the user has ANY of the given permissions."""
    def deco(view):
        @wraps(view)
        def wrapped(*a, **kw):
            if not g.get('user'):
                return redirect(url_for('auth.login', next=request.path))
            if not any(can(p) for p in perms):
                abort(403)
            return view(*a, **kw)
        return wrapped
    return deco


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.get('user'):
            return redirect(url_for('auth.login', next=request.path))
        if g.user['role'] != ADMIN:
            abort(403)
        return view(*a, **kw)
    return wrapped


def use_business(bid):
    """Point this request at one business's database. Returns the business row, or None."""
    b = get_platform().execute('SELECT * FROM businesses WHERE id=? AND active=1', (bid,)).fetchone()
    if b:
        if g.get('business_db') != business_file(platform_path(), b):
            db = g.pop('db', None)
            if db is not None:
                db.close()
            g.pop('settings', None)
        g.business, g.business_db = b, business_file(platform_path(), b)
    return b


def addon(key):
    """Is this paid add-on (e.g. 'projects') turned on for the current business? Set in Mizan Platform."""
    b = g.get('business')
    return bool(b and f'addon_{key}' in b.keys() and b[f'addon_{key}'])


def user_branches(user):
    """Branches this user may work in: all active ones for an administrator, else their assigned ones."""
    db = get_db()
    if user['role'] == ADMIN:
        return db.execute('SELECT * FROM branches WHERE active=1 ORDER BY id').fetchall()
    return db.execute('SELECT b.* FROM branches b JOIN user_branches ub ON ub.branch_id=b.id '
                      'WHERE ub.user_id=? AND b.active=1 ORDER BY b.id', (user['id'],)).fetchall()


def load_branch():
    """The branch this user is working in (chosen in the top bar, remembered in the session)."""
    g.branches = user_branches(g.user)
    chosen = session.get('branch')
    g.branch = next((b for b in g.branches if b['id'] == chosen), g.branches[0] if g.branches else None)


def branch_id():
    return g.branch['id'] if g.get('branch') else 1


def roles_of(user, db=None):
    """All roles of a user: the main one (users.role) first, then the extra ones ticked for them.
    A user with several roles may do everything any of their roles may do."""
    extra = [r['role'] for r in (db or get_db()).execute(
        'SELECT role FROM user_roles WHERE user_id=?', (user['id'],)) if r['role'] != user['role']]
    return [user['role']] + sorted(extra, key=lambda r: ROLES.index(r) if r in ROLES else len(ROLES))


def load_user():
    g.user, g.perms, g.business, g.is_super, g.branch, g.branches = None, set(), None, False, None, []
    uid, bid = session.get('uid'), session.get('bid', 1)
    if uid and use_business(bid):
        u = get_db().execute('SELECT * FROM users WHERE id=? AND active=1', (uid,)).fetchone()
        if u and not g.business['suspended'] and not g.business['approval']:
            g.user = u
            g.perms = {r['perm'] for r in get_db().execute(
                'SELECT perm FROM role_permissions WHERE role IN (' + ','.join('?' * len(roles_of(u))) + ')',
                roles_of(u))}
            r = get_platform().execute('SELECT is_super FROM logins WHERE username=? AND business_id=?',
                                       (u['username'], bid)).fetchone()
            g.is_super = bool(r and r['is_super'])
            load_branch()
            return
    if uid:
        session.clear()


# ---------------------------------------------------------------- forms
def csrf_token():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_hex(16)
    return session['csrf']


def csrf_field():
    return Markup(f'<input type="hidden" name="csrf_token" value="{escape(csrf_token())}">')


def once_field():
    """Hidden one-time token: the same form can be processed only once (no double sales)."""
    return Markup(f'<input type="hidden" name="once" value="{secrets.token_hex(16)}">')


def check_csrf():
    if request.method == 'POST':
        sent = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
        if not sent or sent != session.get('csrf'):
            abort(400, 'Form expired. Please go back, reload the page and try again.')


def claim_once(db):
    """Inside tx(): mark this form's one-time token as used, or refuse a repeat."""
    tok = request.form.get('once')
    if not tok:
        return
    try:
        db.execute('INSERT INTO used_tokens(token) VALUES (?)', (tok,))
    except sqlite3.IntegrityError:
        raise RuleError('This form was already submitted. Nothing was recorded twice.')


def fail(err, endpoint=None, **kw):
    flash(str(err), 'error')
    target = url_for(endpoint, **kw) if endpoint else (request.referrer or url_for('dash.index'))
    if request.method == 'POST':  # a form that failed: show what was typed again
        return keep_form(target)
    return redirect(target)
