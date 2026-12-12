"""Demo data: three sample businesses full of realistic records, for showing Mizan to customers.

  python demo.py            load the demo businesses, or reset them to fresh demo data
  python demo.py --remove   delete the demo businesses again
  python demo.py --days 60  a shorter history (default: the last 90 days up to today)

The demo businesses are separate businesses, each with its own data file and logins
(every demo password is demo123). Your own shop's data is never touched.

Everything is recorded through the same business rules the app uses (rules.py), so stock,
FIFO batches, serial numbers, costs, payments and reports all agree with each other.
"""
import argparse
import math
import random
from datetime import date, timedelta

from flask import g
from werkzeug.security import generate_password_hash

import core
import rules
import rules_orders as ro
from core import RuleError, rnd

PASSWORD = 'demo123'
B = 100  # cents per birr

# ---------------------------------------------------------------- the demo businesses
# Product: (code, name, unit, price birr, cost birr, min stock, shelf life in days or 0, flags)
# flags: 's' = serial numbers, 'l' = left to run low near the end, 'h' = also stocked by the hub branch
SUPERMARKET = {
    'code': 'DEMOSM', 'name': 'Selam Supermarket', 'prefix': 'selam',
    'address': 'Bole Road, near Edna Mall, Addis Ababa', 'phone': '+251 911 23 45 67',
    'email': 'info@selam-market.et', 'tin': '0012345678',
    'footer': 'Thank you for shopping at Selam! Open every day 8:00 to 20:00.',
    'units': 'pcs,kg,g,litre,ml,box,pack,dozen,carton,bag,bottle,sack,crate',
    # (code, name, address, phone, kind, sales per day, rent birr): kind shop / hub / shop+hub
    'branches': [('BOLE', 'Bole main shop', 'Bole Road, Addis Ababa', '+251 911 23 45 67', 'shop', 34, 45000),
                 ('PIAS', 'Piassa shop', 'Churchill Avenue, Piassa', '+251 911 76 54 32', 'shop', 22, 30000),
                 ('KALI', 'Kality warehouse', 'Kality industrial zone', '+251 911 11 22 33', 'hub', 0, 25000)],
    'categories': {
        'Food staples': [
            ('FS01', 'Magna white teff', 'kg', 150, 128, 40, 365, 'h'),
            ('FS02', 'Pasta (Alem) 500 g', 'pack', 65, 52, 30, 365, 'h'),
            ('FS03', 'Macaroni (Kaliti) 500 g', 'pack', 62, 50, 30, 365, ''),
            ('FS04', 'Basmati rice 5 kg', 'bag', 1250, 1040, 6, 365, 'h'),
            ('FS05', 'Sugar', 'kg', 135, 118, 50, 0, 'h'),
            ('FS06', 'Wheat flour 10 kg', 'bag', 1100, 950, 8, 240, 'h'),
            ('FS07', 'Red lentils (misir)', 'kg', 210, 175, 20, 365, ''),
            ('FS08', 'Cooking oil 5 L', 'bottle', 1150, 990, 10, 365, 'h'),
            ('FS09', 'Shiro powder', 'kg', 320, 260, 12, 180, 'l'),
            ('FS10', 'Berbere', 'kg', 450, 360, 8, 180, '')],
        'Dairy & eggs': [
            ('DE01', 'Fresh milk 1 L', 'bottle', 95, 78, 24, 10, ''),
            ('DE02', 'Yoghurt 500 ml', 'pcs', 85, 68, 15, 14, ''),
            ('DE03', 'Butter (kibe) 500 g', 'pack', 520, 430, 6, 60, ''),
            ('DE04', 'Eggs, tray of 30', 'pack', 420, 360, 8, 21, '')],
        'Drinks': [
            ('DR01', 'Mineral water 500 ml', 'bottle', 25, 18, 48, 365, 'h'),
            ('DR02', 'Drinking water 2 L', 'bottle', 40, 30, 24, 365, ''),
            ('DR03', 'Cola 350 ml', 'bottle', 35, 27, 48, 180, 'h'),
            ('DR04', 'Orange soda 350 ml', 'bottle', 35, 27, 24, 180, ''),
            ('DR05', 'Roasted coffee beans 500 g', 'pack', 650, 520, 10, 270, ''),
            ('DR06', 'Black tea, 100 bags', 'box', 180, 140, 12, 540, ''),
            ('DR07', 'Orange juice 1 L', 'bottle', 160, 125, 10, 90, '')],
        'Household': [
            ('HH01', 'Laundry powder 1 kg', 'pack', 210, 170, 20, 0, 'h'),
            ('HH02', 'Dish soap 750 ml', 'bottle', 120, 92, 15, 0, ''),
            ('HH03', 'Tissue paper, 10 rolls', 'pack', 260, 205, 12, 0, ''),
            ('HH04', 'Charcoal 25 kg', 'bag', 700, 560, 5, 0, 'l'),
            ('HH05', 'Matches, 10 boxes', 'pack', 30, 22, 20, 0, ''),
            ('HH06', 'Candles, pack of 6', 'pack', 60, 45, 10, 0, ''),
            ('HH07', 'Electric kettle 1.7 L (warranty)', 'pcs', 1450, 1150, 3, 0, 's')],
        'Personal care': [
            ('PC01', 'Toothpaste 140 g', 'pcs', 110, 85, 20, 730, ''),
            ('PC02', 'Bath soap', 'pcs', 45, 33, 30, 0, ''),
            ('PC03', 'Body lotion 400 ml', 'bottle', 280, 220, 8, 0, 'l'),
            ('PC04', 'Shampoo 400 ml', 'bottle', 310, 245, 8, 0, ''),
            ('PC05', 'Sanitary pads', 'pack', 95, 72, 15, 0, '')],
    },
    # supplier per category, in the same order as the categories
    'suppliers': [('Ethio Grain Traders', 'Ato Kebede Alemu', '+251 911 40 10 20', 'Merkato, Addis Ababa'),
                  ('Shola Dairy PLC', 'W/ro Almaz Tadesse', '+251 912 33 44 55', 'Shola, Addis Ababa'),
                  ('Abyssinia Beverages', 'Ato Yared Bekele', '+251 913 21 21 21', 'Akaki, Addis Ababa'),
                  ('Merkato Wholesale', 'Ato Hailu Desta', '+251 914 55 66 77', 'Merkato, Addis Ababa'),
                  ('Addis Cosmetics Import', 'W/rt Saba Girma', '+251 915 80 90 10', 'Kazanchis, Addis Ababa')],
    'customers': [('Hotel Lalibela', '+251 911 60 60 60', 'Bole, Addis Ababa', 'Weekly order, pays by bank transfer'),
                  ('Kidist Cafe', '+251 912 10 20 30', 'Piassa', 'Credit up to 20,000 birr'),
                  ('Abebe Kebede', '+251 911 98 76 54', 'Bole Medhanialem', ''),
                  ('Tigist Haile', '+251 913 45 67 89', 'CMC', ''),
                  ('Dawit Tesfaye', '+251 914 12 34 56', 'Gerji', ''),
                  ('St. Mary School canteen', '+251 115 50 50 50', 'Arat Kilo', 'Pays at month end'),
                  ('Hana Girma', '+251 916 22 33 44', 'Sarbet', ''),
                  ('Yonas Bekele', '+251 917 55 44 33', 'Megenagna', '')],
    'expenses': {'Salary': 38000, 'Electricity': 4200, 'Water': 900, 'Transportation': 1500, 'Maintenance': 2500},
    'cash_share': 0.62, 'price_change': 0.02,
    'project': ('Hotel Lalibela kitchen restocking', 0, 'Hotel Lalibela, Bole',
                [('Delivery to the hotel', 1, 800, 1500), ('Shelving and arranging the store room', 1, 500, 1200)]),
}

ELECTRONICS = {
    'code': 'DEMOEL', 'name': 'Abay Electronics', 'prefix': 'abay',
    'address': 'Merkato, Anwar Mosque area, Addis Ababa', 'phone': '+251 911 50 60 70',
    'email': 'sales@abay-electronics.et', 'tin': '0023456789',
    'footer': 'Phones and laptops: 6 months warranty with this receipt and the serial number.',
    'units': 'pcs,set,box,pack,metre,roll,hour,day,job',
    'branches': [('MERK', 'Merkato shop', 'Merkato, Addis Ababa', '+251 911 50 60 70', 'shop+hub', 9, 60000),
                 ('HAWA', 'Hawassa shop', 'Piassa, Hawassa', '+251 462 20 30 40', 'shop', 6, 28000)],
    'categories': {
        'Phones': [
            ('PH01', 'Samsung Galaxy A15', 'pcs', 18500, 15800, 3, 0, 'sh'),
            ('PH02', 'Tecno Spark 20', 'pcs', 11500, 9600, 4, 0, 'sh'),
            ('PH03', 'iPhone 13 128 GB', 'pcs', 62000, 55000, 1, 0, 'sl'),
            ('PH04', 'Nokia 105 feature phone', 'pcs', 1800, 1350, 5, 0, 'h')],
        'Laptops': [
            ('LP01', 'HP 250 G9 laptop', 'pcs', 52000, 45500, 1, 0, 'sh'),
            ('LP02', 'Lenovo IdeaPad 3', 'pcs', 58000, 50500, 1, 0, 's'),
            ('LP03', 'Dell Latitude 5420 (refurbished)', 'pcs', 38000, 31000, 2, 0, 's')],
        'TV & audio': [
            ('TV01', 'Samsung 43" smart TV', 'pcs', 42000, 36000, 1, 0, 's'),
            ('TV02', 'Hisense 32" LED TV', 'pcs', 21000, 17500, 2, 0, 'sh'),
            ('TV03', 'Bluetooth speaker', 'pcs', 4200, 3300, 3, 0, '')],
        'Accessories': [
            ('AC01', 'USB-C charger 25 W', 'pcs', 850, 520, 10, 0, 'h'),
            ('AC02', 'Power bank 20000 mAh', 'pcs', 2400, 1750, 6, 0, 'l'),
            ('AC03', 'Wired earphones', 'pcs', 350, 190, 15, 0, ''),
            ('AC04', 'Phone case', 'pcs', 450, 220, 20, 0, 'h'),
            ('AC05', 'Screen protector', 'pcs', 250, 90, 25, 0, ''),
            ('AC06', 'HDMI cable 1.5 m', 'pcs', 400, 210, 10, 0, ''),
            ('AC07', 'USB flash disk 64 GB', 'pcs', 900, 620, 10, 0, '')],
    },
    'suppliers': [('Dubai Mobile Trading', 'Ato Samuel Wolde', '+251 911 70 80 90', 'Bole, Addis Ababa'),
                  ('Horizon Computers PLC', 'W/ro Liya Desta', '+251 912 44 55 66', 'Mexico, Addis Ababa'),
                  ('Ethio Electronics Import', 'Ato Henok Ayele', '+251 913 66 77 88', 'Megenagna, Addis Ababa'),
                  ('Merkato Accessories', 'Ato Fikadu Lemma', '+251 914 88 99 00', 'Merkato, Addis Ababa')],
    'customers': [('Awash Bank, Hawassa branch', '+251 462 21 00 00', 'Hawassa', 'Pays by bank transfer'),
                  ('Bethlehem Getachew', '+251 911 31 41 51', 'Hawassa', ''),
                  ('Mekdes Tilahun', '+251 912 61 71 81', 'Kolfe', ''),
                  ('Nile Tech Training Center', '+251 115 54 32 10', 'Arada', 'Buys laptops for students'),
                  ('Biniyam Mulugeta', '+251 913 91 92 93', 'Bole', ''),
                  ('Selamawit Tadesse', '+251 914 14 24 34', 'Hawassa', '')],
    'expenses': {'Salary': 42000, 'Electricity': 3500, 'Water': 400, 'Transportation': 2500, 'Maintenance': 1800},
    'cash_share': 0.45, 'price_change': 0.12,
    'project': ('Nile Tech computer lab setup', 3, 'Nile Tech Training Center, Arada',
                [('Installation and network configuration', 1, 6000, 15000), ('Cabling labour (per point)', 12, 150, 400),
                 ('Maintenance for 6 months', 1, 2000, 6000)]),
}

PHARMACY = {
    'code': 'DEMOPH', 'name': 'Tena Pharmacy', 'prefix': 'tena',
    'address': 'Arat Kilo, near Menelik Hospital, Addis Ababa', 'phone': '+251 911 80 70 60',
    'email': 'tena.pharmacy@example.et', 'tin': '0034567890',
    'footer': 'Get well soon. Keep medicines out of the reach of children.',
    'units': 'pcs,box,strip,bottle,tube,sachet,pack,vial,kg',
    'branches': [('ARAT', 'Arat Kilo pharmacy', 'Arat Kilo, Addis Ababa', '+251 911 80 70 60', 'shop+hub', 26, 35000),
                 ('SARB', 'Sarbet pharmacy', 'Sarbet, Addis Ababa', '+251 911 60 50 40', 'shop', 16, 26000)],
    'categories': {
        'Pain & fever': [
            ('PF01', 'Paracetamol 500 mg, strip of 10', 'pack', 25, 15, 50, 540, 'h'),
            ('PF02', 'Ibuprofen 400 mg, strip of 10', 'pack', 45, 30, 30, 540, ''),
            ('PF03', 'Diclofenac gel 50 g', 'pcs', 180, 130, 10, 365, '')],
        'Antibiotics': [
            ('AB01', 'Amoxicillin 500 mg, strip of 10', 'pack', 90, 62, 30, 365, 'h'),
            ('AB02', 'Ciprofloxacin 500 mg, strip of 10', 'pack', 120, 85, 20, 365, ''),
            ('AB03', 'Azithromycin 500 mg, 3 tablets', 'pack', 210, 150, 15, 115, 'l')],
        'Vitamins & ORS': [
            ('VT01', 'Vitamin C 1000 mg, 30 tablets', 'box', 350, 260, 10, 400, ''),
            ('VT02', 'Multivitamin syrup 200 ml', 'bottle', 280, 200, 8, 100, ''),
            ('VT03', 'ORS sachet', 'pcs', 15, 9, 60, 720, 'h'),
            ('VT04', 'Iron + folic acid, 30 tablets', 'box', 150, 105, 10, 400, '')],
        'First aid & devices': [
            ('FA01', 'Gauze bandage roll', 'pcs', 40, 25, 30, 0, ''),
            ('FA02', 'Plasters, box of 100', 'box', 180, 130, 8, 0, ''),
            ('FA03', 'Antiseptic solution 250 ml', 'bottle', 220, 160, 8, 720, ''),
            ('FA04', 'Disposable gloves, box of 100', 'box', 650, 520, 4, 0, ''),
            ('FA05', 'Digital thermometer', 'pcs', 450, 300, 5, 0, ''),
            ('FA06', 'Blood pressure monitor', 'pcs', 3800, 2900, 2, 0, 's')],
        'Baby care': [
            ('BC01', 'Baby diapers size 3, pack of 40', 'pack', 1250, 1020, 6, 0, ''),
            ('BC02', 'Infant formula 400 g', 'box', 980, 820, 6, 300, '')],
    },
    'suppliers': [('EPSS Addis Ababa hub', 'Ato Abel Mengistu', '+251 115 51 51 51', 'Lideta, Addis Ababa'),
                  ('Ethiopharm Wholesale', 'W/ro Rahel Kassa', '+251 911 52 53 54', 'Kirkos, Addis Ababa'),
                  ('Cadila Pharma Ethiopia', 'Ato Nahom Tefera', '+251 912 62 63 64', 'Bole, Addis Ababa'),
                  ('MedSupply Trading', 'W/rt Eden Worku', '+251 913 72 73 74', 'Kazanchis, Addis Ababa'),
                  ('Baby World Import', 'Ato Robel Assefa', '+251 914 82 83 84', 'Megenagna, Addis Ababa')],
    'customers': [('Menelik II Hospital ward 3', '+251 111 23 23 23', 'Arat Kilo', 'Monthly invoice'),
                  ('Meron Alemu', '+251 911 13 13 13', 'Arat Kilo', ''),
                  ('Kidist Assefa', '+251 912 24 24 24', 'Sarbet', 'Regular: blood pressure medicine'),
                  ('Sarbet Clinic', '+251 113 71 71 71', 'Sarbet', 'Pays by bank transfer'),
                  ('Getachew Wolde', '+251 913 35 35 35', 'Sidist Kilo', '')],
    'expenses': {'Salary': 36000, 'Electricity': 2200, 'Water': 500, 'Transportation': 900, 'Maintenance': 1200},
    'cash_share': 0.6, 'price_change': 0.01,
    'project': ('Sarbet Clinic first-aid kits', 3, 'Sarbet Clinic', [('Assembling and labelling the kits', 10, 50, 150)]),
}

BUSINESSES = [SUPERMARKET, ELECTRONICS, PHARMACY]
DEMO_CODES = [b['code'] for b in BUSINESSES]

# Users of every demo business: (username suffix, full name, role, branch numbers; None = all branches)
USERS = [
    ('admin', 'Abebe Getachew', 'Administrator', None),
    ('manager', 'Tigist Alemayehu', 'Manager', [0, 1]),
    ('cashier', 'Hana Tesfaye', 'Sales Attendant', [0]),
    ('cashier2', 'Yonas Girma', 'Sales Attendant', [1]),
    ('cashdesk', 'Meron Haile', 'Cashier', [0]),
    ('store', 'Dawit Bekele', 'Inventory Manager', None),
    ('buyer', 'Samuel Kebede', 'Purchaser', None),
    ('account', 'Selamawit Assefa', 'Accountant', None),
    ('viewer', 'Liya Mulugeta', 'Viewer', None),
    ('pharma', 'Dr. Kidist Worku', 'Pharmacist', [0, 1]),
]


def users_for(prof):
    return [u for u in USERS if u[0] != 'pharma' or prof is PHARMACY]


# ---------------------------------------------------------------- load / remove
def demo_businesses(platform_con):
    return platform_con.execute('SELECT * FROM businesses WHERE code IN (%s)' % ','.join('?' * len(DEMO_CODES)),
                                DEMO_CODES).fetchall()


def remove(app, log=print):
    """Delete the demo businesses (their data files and logins). Other businesses are not touched."""
    p = core.connect(app.config['PLATFORM_DB'])
    for b in demo_businesses(p):
        path = core.business_file(app.config['PLATFORM_DB'], b)
        if b['id'] == 1:
            continue  # the first business is always the real shop
        if core.db_exists(path):
            con = core.connect(path)
            flag = con.execute("SELECT value FROM settings WHERE key='demo_data'").fetchone()
            con.close()
            if not flag:
                log(f"Skipped {b['name']} ({b['code']}): it is not a demo business.")
                continue
            core.drop_db(path)
        p.execute('DELETE FROM logins WHERE business_id=?', (b['id'],))
        p.execute('DELETE FROM businesses WHERE id=?', (b['id'],))
        log(f"Removed demo business {b['name']}.")
    p.close()


def load(app, days=90, seed=2026, log=print):
    """(Re)create the demo businesses with `days` of history ending today. Returns their business ids."""
    remove(app, log=lambda *_: None)
    rng = random.Random(seed)
    ids = []
    for prof in BUSINESSES:
        with app.test_request_context():
            ids.append(Builder(prof, rng, date.today(), days, log).run())
    return ids


# ---------------------------------------------------------------- building one business
STAMPS = [('stock_moves', 'at'), ('audit_log', 'at'), ('serial_events', 'at'), ('sales', 'created_at'),
          ('purchases', 'created_at'), ('purchase_returns', 'created_at'), ('stock_batches', 'created_at'),
          ('price_changes', 'at'), ('serials', 'created_at'), ('projects', 'created_at'), ('proposals', 'created_at'),
          ('proposal_log', 'at'), ('orders', 'created_at'), ('stock_issues', 'created_at')]
SALE_RETURN_REASONS = ['Customer changed mind', 'Wrong size or type', 'Faulty item', 'Bought twice by mistake']
SUPPLIER_RETURN_REASONS = ['Damaged on arrival', 'Wrong item delivered', 'Short expiry date']


class Builder:
    def __init__(self, prof, rng, end, days, log):
        self.p, self.rng, self.end, self.days, self.log = prof, rng, end, days, log
        self.start = end - timedelta(days=days)
        self.marks = {t: 0 for t, _c in STAMPS}
        self.minute = 0
        self.day = self.start
        self.npur = 0
        self.serial_no = 0
        self.pay_plan, self.sup_returns, self.transit = [], [], []
        self.credit, self.recent = [], {}

    # ---- helpers
    def when(self):
        m = min(self.minute, 20 * 60 + 59)
        return f'{self.day.isoformat()} {m // 60:02d}:{m % 60:02d}:{self.rng.randint(0, 59):02d}'

    def tick(self, minutes):
        self.minute += minutes

    def stamp(self):
        w = self.when()
        for t, c in STAMPS:
            top = self.db.execute(f'SELECT COALESCE(MAX(id), 0) FROM {t}').fetchone()[0]
            if top > self.marks[t]:
                self.db.execute(f'UPDATE {t} SET {c}=? WHERE id>?', (w, self.marks[t]))
                self.marks[t] = top

    def do(self, branch, user, fn, *a, **kw):
        """Run one operation as `user` in `branch`, like a click in the app. A refused one is skipped."""
        g.branch, g.user = branch, user
        try:
            with core.tx(self.db):
                r = fn(self.db, *a, **kw)
        except RuleError:
            return None
        self.stamp()
        return True if r is None else r

    def user(self, suffix):
        return self.users[suffix]

    def seller(self, bi):
        return self.user('cashier' if bi == 0 else 'cashier2') if bi < 2 else self.user('manager')

    def stock(self, bi, prod):
        r = self.db.execute('SELECT stock FROM product_stock WHERE product_id=? AND branch_id=?',
                            (prod['id'], self.branches[bi]['id'])).fetchone()
        return r['stock'] if r else 0

    def in_stock_serials(self, bi, prod, n):
        rows = rules.serials_in_stock(self.db, prod['id'], self.branches[bi]['id'])
        return [r['serial'] for r in self.rng.sample(list(rows), min(n, len(rows)))]

    def ref(self, method):
        if method == 'Bank transfer':
            return f"FT{self.day:%y%j}{self.rng.randint(10000, 99999)}"
        if method == 'Mobile banking':
            return f"TB{self.rng.randint(10000000, 99999999)}"
        return ''

    def price(self, prod):
        return self.db.execute('SELECT price FROM products WHERE id=?', (prod['id'],)).fetchone()['price']

    # ---- setup
    def run(self):
        p = self.p
        self.log(f"Creating {p['name']} ...")
        bid = core.create_business(p['name'], p['code'], f"{p['prefix']}.admin", USERS[0][1], PASSWORD,
                                   trial=False)  # demo businesses never expire
        core.get_platform().execute('UPDATE businesses SET addon_projects=1 WHERE id=?', (bid,))  # shows projects too
        core.use_business(bid)
        self.db = core.get_db()
        self.db.execute('PRAGMA synchronous = OFF')
        rules.today = lambda: self.day.isoformat()
        try:
            self.setup()
            for i in range(self.days + 1):
                self.simulate_day(i)
            self.finish()
        finally:
            rules.today = core.today
        core.sync_logins(core.get_platform(), bid, self.db)
        n = self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
        self.log(f"  {p['name']}: {n} sales, logins {p['prefix']}.admin ... / {PASSWORD}")
        return bid

    def setup(self):
        p, db, start = self.p, self.db, self.start.isoformat() + ' 08:00:00'
        for k, v in (('shop_address', p['address']), ('shop_phone', p['phone']), ('shop_email', p['email']),
                     ('shop_tin', p['tin']), ('receipt_footer', p['footer']), ('units', p['units'])):
            db.execute('UPDATE settings SET value=? WHERE key=?', (v, k))
        db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('demo_data', '1')")
        g.pop('settings', None)
        for n, (code, name, addr, phone, _k, _s, _r) in enumerate(p['branches']):
            if n == 0:
                db.execute('UPDATE branches SET code=?, name=?, address=?, phone=?, created_at=? WHERE id=1',
                           (code, name, addr, phone, start))
            else:
                db.execute('INSERT INTO branches(code, name, address, phone, created_at) VALUES (?,?,?,?,?)',
                           (code, name, addr, phone, start))
        self.branches = db.execute('SELECT * FROM branches ORDER BY id').fetchall()
        nb = len(self.branches)
        pw = generate_password_hash(PASSWORD)
        for suffix, name, role, where in users_for(p):
            uname = f"{p['prefix']}.{suffix}"
            if suffix == 'admin':
                db.execute('UPDATE users SET full_name=? WHERE username=?', (name, uname))
                uid = db.execute('SELECT id FROM users WHERE username=?', (uname,)).fetchone()['id']
            else:
                uid = db.execute('INSERT INTO users(username, full_name, password_hash, role) VALUES (?,?,?,?)',
                                 (uname, name, pw, role)).lastrowid
            for bi in (range(nb) if where is None else [w for w in where if w < nb]):
                db.execute('INSERT OR IGNORE INTO user_branches(user_id, branch_id) VALUES (?,?)',
                           (uid, self.branches[bi]['id']))
        db.execute('UPDATE users SET created_at=?', (start,))
        self.users = {u['username'].split('.', 1)[1]: u for u in db.execute('SELECT * FROM users')}
        sups = [db.execute('INSERT INTO suppliers(name, contact_person, phone, address) VALUES (?,?,?,?)', s).lastrowid
                for s in p['suppliers']]
        self.customers = [db.execute('INSERT INTO customers(name, phone, address, notes) VALUES (?,?,?,?)', c).lastrowid
                          for c in p['customers']]
        self.prods, barcodes = [], set()
        for ci, (cat, items) in enumerate(p['categories'].items()):
            cid = db.execute('INSERT INTO categories(name) VALUES (?)', (cat,)).lastrowid
            for code, name, unit, price, cost, mn, shelf, flags in items:
                bc = None
                while bc is None or bc in barcodes:
                    bc = '621' + ''.join(str(self.rng.randint(0, 9)) for _ in range(10))
                barcodes.add(bc)
                # serial-numbered items (phones, laptops) carry 6 months warranty to the customer, 12 from the supplier
                pid = db.execute('INSERT INTO products(code, name, category_id, unit, barcode, price, min_stock, '
                                 'serial_tracked, warranty_months, supplier_warranty_months, created_at) '
                                 'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                 (code, name, cid, unit, bc, price * B, mn, 1 if 's' in flags else 0,
                                  6 if 's' in flags else 0, 12 if 's' in flags else 0, start)).lastrowid
                self.prods.append({'id': pid, 'code': code, 'name': name, 'unit': unit, 'cost': cost * B,
                                   'base_price': price * B, 'min': mn, 'shelf': shelf, 'serial': 's' in flags,
                                   'low': 'l' in flags, 'hub': 'h' in flags, 'cat': cid, 'ci': ci,
                                   'supplier': sups[min(ci, len(sups) - 1)],
                                   'weight': 7 if price < 100 else 4 if price < 300 else 2.5 if price < 1000
                                   else 1.2 if price < 5000 else 0.6})
        self.sellers = [bi for bi, b in enumerate(p['branches']) if 'shop' in b[4]]
        self.hub = next((bi for bi, b in enumerate(p['branches']) if 'hub' in b[4]), None)
        # stock level each shop keeps: about 16 days of expected sales plus the minimum
        total_w = sum(x['weight'] for x in self.prods)
        for x in self.prods:
            x['target'] = {}
            for bi in self.sellers:
                per_day = p['branches'][bi][5] * 2.0 * x['weight'] / total_w * self.avg_qty(x)
                x['target'][bi] = max(x['min'] * 2, math.ceil(per_day * 16 + x['min']))
                if x['serial']:
                    x['target'][bi] = max(x['min'] + 3, math.ceil(per_day * 12 + x['min']))

    @staticmethod
    def avg_qty(x):
        if x['serial'] or x['cost'] > 5000 * B:
            return 1
        if x['unit'] == 'kg':
            return 2
        return 1.3 if x['cost'] > 1000 * B else 1.8

    def qty(self, x):
        if x['serial'] or x['cost'] > 5000 * B:
            return 1
        if x['unit'] == 'kg':
            return self.rng.choice([0.5, 1, 1, 1.5, 2, 3, 5])
        if x['cost'] > 1000 * B:
            return self.rng.choice([1, 1, 1, 2])
        return self.rng.choice([1, 1, 1, 2, 2, 3, 4])

    # ---- one simulated day
    def simulate_day(self, i):
        self.day = self.start + timedelta(days=i)
        self.minute = 7 * 60 + 45
        last = i == self.days
        if i == 0:
            for bi in range(len(self.branches)):
                self.restock(bi, initial=True)
        elif i % 7 in (0, 4):  # the buyer checks the shelves twice a week
            for bi in self.sellers:
                self.restock(bi)
        if self.hub is not None and i % 28 == 0 and i and self.p['branches'][self.hub][4] == 'hub':
            self.restock(self.hub, initial=True)
        self.tick(20)
        self.supplier_payments(i)
        self.supplier_returns(i)
        self.transfers(i, last)
        self.expenses(i)
        if i == max(1, self.days // 4):
            self.cancelled_purchase()
        if i == max(1, self.days // 2):
            self.price_rise()
        if i == max(1, self.days - 15):
            self.stocktake(0, post=True)
        if i == max(1, self.days - 4):
            self.short_dated()
        if i % 7 == 3:
            for bi in self.sellers:
                self.adjustments(bi, i)
        if i % 7 == 2 and i < self.days - 3:
            for bi in range(len(self.branches)):
                self.expired(bi)
        self.tick(15)
        for bi in self.sellers:
            self.recent.setdefault(bi, [])
        self.sales(i)
        self.collections(i)
        if i == max(1, self.days - 6):
            self.project_job()
        if last:
            self.more_proposals()
            self.draft_purchase()
            if len(self.sellers) > 1:
                self.stocktake(self.sellers[1], post=False)

    # ---- buying
    def restock(self, bi, initial=False):
        """Buy what a branch is short of, one purchase per supplier."""
        hub_only = self.p['branches'][bi][4] == 'hub'
        need = {}
        for x in self.prods:
            if hub_only:
                if not x['hub']:
                    continue
                want = sum(x['target'].values()) * 2
            else:
                if x['low'] and self.day > self.end - timedelta(days=12):
                    continue
                want = x['target'][bi]
            have = self.stock(bi, x)
            if initial or have < want * 0.7:
                q = math.ceil(want - have)
                if q > 0:
                    need.setdefault(x['supplier'], []).append((x, q))
        for sup, items in need.items():
            self.purchase(bi, sup, items)

    def unit_cost(self, x):
        weeks = (self.day - self.start).days / 7
        c = x['cost'] * (1 + 0.004 * weeks) * self.rng.uniform(0.97, 1.03)
        return max(50, int(round(c / 50)) * 50)

    def new_serials(self, x, q):
        out = []
        for _ in range(int(q)):
            self.serial_no += 1
            out.append(f"{x['code']}-{self.p['code'][-2:]}{self.rng.randint(100, 999)}{self.serial_no:05d}")
        return out

    def purchase_lines(self, items):
        lines = []
        for x, q in items:
            exp = None
            if x['shelf']:
                exp = (self.day + timedelta(days=int(x['shelf'] * self.rng.uniform(0.85, 1.1)))).isoformat()
            lines.append((x['id'], q, self.unit_cost(x), exp, '\n'.join(self.new_serials(x, q)) if x['serial'] else ''))
        return lines

    def purchase(self, bi, sup, items):
        lines = self.purchase_lines(items)
        n = self.npur
        self.npur += 1
        gross = sum(rnd(q * c) for _p, q, c, _e, _s in lines)
        discount = int(gross * 0.02 / (10 * B)) * 10 * B if n % 4 == 3 else 0
        notes = 'Invoice no. ' + str(self.rng.randint(1000, 9999))
        buyer = self.user('buyer')

        def f(db):
            pid = rules.save_purchase(db, None, sup, self.day.isoformat(), discount, notes, lines, buyer['id'])
            rules.confirm_purchase(db, pid, buyer['id'])
            return pid
        pur = self.do(self.branches[bi], buyer, f)
        self.tick(6)
        if not pur:
            return
        total = gross - discount
        now = (self.day - self.start).days
        plan = n % 6  # how this supplier gets paid
        if plan == 0:
            self.pay_plan.append((now, pur, bi, total, 'Cash'))
        elif plan == 1:
            self.pay_plan.append((now, pur, bi, total, 'Bank transfer'))
        elif plan == 2:
            self.pay_plan.append((now, pur, bi, total // 2, 'Bank transfer'))
            self.pay_plan.append((now + 10, pur, bi, None, 'Bank transfer'))
        elif plan == 3:
            self.pay_plan.append((now + 20, pur, bi, None, 'Bank transfer'))   # bought on credit, paid 20 days later
        elif plan == 4:
            self.pay_plan.append((now, pur, bi, total, 'Mobile banking'))
        else:
            self.pay_plan.append((now, pur, bi, int(total * 0.3 / B) * B, 'Cash'))  # rest still owed
        if n % 10 == 5:
            self.sup_returns.append((now + 2, pur, bi))

    def supplier_payments(self, i):
        due = [x for x in self.pay_plan if x[0] <= i]
        self.pay_plan = [x for x in self.pay_plan if x[0] > i]
        acc = self.user('account')
        for _d, pur, bi, amount, method in due:
            row = self.db.execute('SELECT * FROM purchases WHERE id=?', (pur,)).fetchone()
            bal = rules.purchase_balance(row)
            amount = bal if amount is None else min(amount, bal)
            if amount > 0:
                self.do(self.branches[bi], acc, rules.pay_purchase, pur, amount, method, self.day.isoformat(),
                        acc['id'], self.ref(method))
                self.tick(3)

    def supplier_returns(self, i):
        due = [r for r in self.sup_returns if r[0] <= i]
        self.sup_returns = [r for r in self.sup_returns if r[0] > i]
        for _d, pur, bi in due:
            it = self.db.execute('SELECT pi.*, p.serial_tracked FROM purchase_items pi JOIN products p ON '
                                 'p.id=pi.product_id WHERE purchase_id=? ORDER BY RANDOM() LIMIT 1', (pur,)).fetchone()
            q = 1 if it['qty'] >= 2 else 0
            if not q:
                continue
            sers = ''
            if it['serial_tracked']:
                r = self.db.execute("SELECT serial FROM serials WHERE purchase_item_id=? AND status='In stock' LIMIT 1",
                                    (it['id'],)).fetchone()
                if not r:
                    continue
                sers = r['serial']
            reason = self.rng.choice(SUPPLIER_RETURN_REASONS)
            u = self.user('buyer')
            self.do(self.branches[bi], u, rules.purchase_return_doc, pur, [(it['id'], q, reason, sers)], u['id'],
                    self.day.isoformat(), 'Supplier collected the goods')
            self.tick(5)

    def cancelled_purchase(self):
        u = self.user('buyer')
        x = self.rng.choice(self.prods)
        lines = self.purchase_lines([(x, 5)])

        def f(db):
            pid = rules.save_purchase(db, None, x['supplier'], self.day.isoformat(), 0, 'Ordered by phone', lines, u['id'])
            rules.cancel_purchase(db, pid, 'Supplier could not deliver this week', u['id'])
        self.do(self.branches[0], u, f)

    def short_dated(self):
        """Slow sellers bought cheaply with a short expiry date: they show up as expiring soon."""
        slow = sorted((x for x in self.prods if x['shelf'] and not x['serial']), key=lambda x: x['weight'])[:3]
        for x in slow:
            exp = (self.end + timedelta(days=self.rng.randint(8, 25))).isoformat()
            lines = [(x['id'], max(6, x['target'][self.sellers[0]]), int(self.unit_cost(x) * 0.8 / 50) * 50, exp, '')]
            u = self.user('buyer')

            def f(db):
                pid = rules.save_purchase(db, None, x['supplier'], self.day.isoformat(), 0,
                                          'Short-dated stock at a lower price', lines, u['id'])
                rules.confirm_purchase(db, pid, u['id'])
                return pid
            pur = self.do(self.branches[0], u, f)
            if pur:
                self.pay_plan.append(((self.day - self.start).days, pur, 0, None, 'Cash'))

    def draft_purchase(self):
        u = self.user('buyer')
        items = [(x, x['min'] * 2) for x in self.prods if x['low']][:3] or [(self.prods[0], 10)]
        lines = self.purchase_lines(items)
        self.do(self.branches[0], u, rules.save_purchase, None, items[0][0]['supplier'], self.day.isoformat(), 0,
                'Draft: waiting for the supplier price list', lines, u['id'])

    # ---- moving stock
    def transfers(self, i, last):
        store = self.user('store')
        for t in [t for t in self.transit if t[1] <= i]:
            self.transit.remove(t)
            tid, _due, dest, mode = t
            if mode == 'cancel':
                self.do(self.branches[self.hub], store, rules.cancel_transfer, tid,
                        'Truck broke down; goods back in the store', store['id'])
                continue
            got = {}
            if mode == 'short':
                it = self.db.execute('SELECT ti.* FROM transfer_items ti JOIN products p ON p.id=ti.product_id '
                                     'WHERE transfer_id=? AND p.serial_tracked=0 AND ti.qty>=2 LIMIT 1', (tid,)).fetchone()
                if it:
                    got[it['id']] = it['qty'] - 1
            if self.do(self.branches[dest], store, rules.receive_transfer, tid, got, store['id']):
                self.db.execute('UPDATE transfers SET received_at=? WHERE id=?', (self.when(), tid))
        if self.hub is None or not (i % 14 == 4 or last):
            return
        for dest in [b for b in self.sellers if b != self.hub]:
            lines = []
            for x in self.rng.sample([x for x in self.prods if x['hub']], min(4, sum(1 for x in self.prods if x['hub']))):
                have = self.stock(self.hub, x)
                q = 1 if x['serial'] else math.floor(have * 0.25)
                if have < 1 or q < 1:
                    continue
                lines.append((x['id'], q, self.in_stock_serials(self.hub, x, 1) if x['serial'] else ''))
            if not lines:
                continue
            tid = self.do(self.branches[self.hub], store, rules.send_transfer, self.branches[dest]['id'], lines,
                          'Weekly stock for the shop', store['id'], self.day.isoformat())
            if tid:
                self.nsent = getattr(self, 'nsent', 0) + 1
                mode = 'keep' if last else {2: 'cancel', 3: 'short'}.get(self.nsent, 'ok')
                if mode != 'keep':
                    self.transit.append((tid, i + 1, dest, mode))
            self.tick(10)

    def adjustments(self, bi, i):
        store = self.user('store')
        br = self.branches[bi]
        plain = [x for x in self.prods if not x['serial'] and self.stock(bi, x) >= 2]
        if plain:
            x = self.rng.choice(plain)
            self.do(br, store, rules.adjust_stock, x['id'], 'damaged', 1,
                    self.rng.choice(['Broken during shelving', 'Package torn', 'Dropped by a customer']), store['id'])
        week = i // 7
        if plain and week % 3 == 1:
            x = self.rng.choice(plain)
            self.do(br, store, rules.adjust_stock, x['id'], 'lost', 1, 'Missing at shelf count', store['id'])
        if plain and week % 3 == 2:
            x = self.rng.choice(plain)
            self.do(br, store, rules.adjust_stock, x['id'], 'correction', 1, 'Found in the back store', store['id'])
        if week == 2 and bi == 0:
            ser = [x for x in self.prods if x['serial'] and self.stock(bi, x) >= 1]
            if ser:
                x = ser[0]
                self.do(br, store, rules.adjust_stock, x['id'], 'damaged', 1, 'Screen cracked on the display shelf',
                        store['id'], serials=self.in_stock_serials(bi, x, 1))
        self.tick(5)

    def expired(self, bi):
        store = self.user('store')
        rows = self.db.execute("SELECT * FROM stock_batches WHERE branch_id=? AND remaining>0.0005 AND expiry IS NOT NULL "
                               "AND expiry<?", (self.branches[bi]['id'], self.day.isoformat())).fetchall()
        for b in rows:
            self.do(self.branches[bi], store, rules.adjust_stock, b['product_id'], 'expired', b['remaining'],
                    'Expired on the shelf', store['id'], batch_id=b['id'])
        self.tick(5)

    def stocktake(self, bi, post):
        store = self.user('store')
        cat = self.prods[-1]['cat']  # the last category
        st = self.do(self.branches[bi], store, rules.start_stocktake, 'Monthly count' if post else 'Count in progress',
                     cat, store['id'], self.day.isoformat())
        if not st:
            return
        items = self.db.execute('SELECT * FROM stocktake_items WHERE stocktake_id=?', (st,)).fetchall()
        for n, it in enumerate(items):
            if not post and n % 2:
                continue
            diff = {1: -1, 3: 1}.get(n, 0) if it['system_qty'] >= 1 else 0
            self.db.execute('UPDATE stocktake_items SET counted_qty=? WHERE stocktake_id=? AND product_id=?',
                            (it['system_qty'] + diff, st, it['product_id']))
        if post:
            self.tick(90)
            self.do(self.branches[bi], store, rules.post_stocktake, st, store['id'])

    def price_rise(self):
        admin = self.user('admin')
        for x in self.rng.sample([x for x in self.prods if not x['serial']], 4):
            old = self.price(x)
            new = int(round(old * 1.08 / B)) * B

            def f(db):
                db.execute('UPDATE products SET price=? WHERE id=?', (new, x['id']))
                db.execute('INSERT INTO price_changes(product_id, old_price, new_price, user_id) VALUES (?,?,?,?)',
                           (x['id'], old, new, admin['id']))
                core.audit('price_change', f"{x['code']}: {old} -> {new}", db)
            self.do(self.branches[0], admin, f)

    # ---- money out
    def expenses(self, i):
        acc = self.user('account')
        d = self.day
        cats = {r['name']: r['id'] for r in self.db.execute('SELECT * FROM expense_categories')}
        for bi, b in enumerate(self.p['branches']):
            todo = []
            if d.day == 1 or i == 0:
                todo += [('Rent', b[6], 'Bank transfer', f'{d:%B} rent'),
                         ('Salary', int(self.p['expenses']['Salary'] * (0.4 if bi else 1)), 'Bank transfer',
                          f'{d:%B} salaries')]
            if d.day == 10:
                todo.append(('Electricity', int(self.p['expenses']['Electricity'] * self.rng.uniform(0.8, 1.2)),
                             'Mobile banking', 'EEU electricity bill'))
            if d.day == 12:
                todo.append(('Water', self.p['expenses']['Water'], 'Cash', 'Water bill'))
            if d.weekday() == 5:
                todo.append(('Transportation', int(self.p['expenses']['Transportation'] * self.rng.uniform(0.6, 1.3)),
                             'Cash', 'Delivery and taxi'))
            if d.day == 20 and self.rng.random() < 0.6:
                todo.append(('Maintenance', self.p['expenses']['Maintenance'], 'Cash',
                             self.rng.choice(['Fridge repair', 'Door lock', 'Painting', 'Generator service'])))
            if i == max(1, self.days // 3) and bi == 0:
                todo.append(('Electricity', 3100, 'Cash', 'EEU bill (entered twice by mistake)'))
            for cat, amount, method, desc in todo:
                eid = self.do(self.branches[bi], acc, self._expense, cats[cat], desc, amount * B, method, acc['id'])
                if eid and 'twice' in desc:
                    self.do(self.branches[bi], acc, self._reverse, eid, acc['id'])
                self.tick(2)

    def _expense(self, db, cat, desc, amount, method, uid):
        ref = core.next_no(db, 'E', 'expenses', 'ref_no')
        return db.execute('INSERT INTO expenses(ref_no, category_id, description, amount, date, method, user_id, '
                          'branch_id) VALUES (?,?,?,?,?,?,?,?)',
                          (ref, cat, desc, amount, self.day.isoformat(), method, uid, core.branch_id())).lastrowid

    def _reverse(self, db, eid, uid):
        e = db.execute('SELECT * FROM expenses WHERE id=?', (eid,)).fetchone()
        ref = core.next_no(db, 'E', 'expenses', 'ref_no')
        db.execute('INSERT INTO expenses(ref_no, category_id, description, amount, date, method, user_id, reversal_of, '
                   'branch_id) VALUES (?,?,?,?,?,?,?,?,?)',
                   (ref, e['category_id'], f"Reversal of {e['ref_no']}: entered twice", -e['amount'],
                    self.day.isoformat(), e['method'], uid, eid, e['branch_id']))
        core.audit('expense_reverse', f"{e['ref_no']}: entered twice", db)

    # ---- selling
    def sales(self, i):
        growth = 0.8 + 0.4 * i / max(1, self.days)
        weekday = {5: 1.35, 6: 0.8}.get(self.day.weekday(), 1.0)
        plan = []
        for bi in self.sellers:
            n = max(1, int(self.p['branches'][bi][5] * growth * weekday * self.rng.uniform(0.75, 1.25)))
            plan += [(self.rng.randint(8 * 60, 20 * 60 - 10), bi) for _ in range(n)]
        manual_day = i % 10 == 6
        for minute, bi in sorted(plan):
            self.minute = minute
            self.one_sale(bi, i)
            r = self.rng.random()
            if r < 0.012:
                self.customer_return(bi, i)
            elif r < 0.016:
                self.cancel_today(bi, i)
        if i == self.days and not self.db.execute("SELECT 1 FROM sales WHERE status='Cancelled'").fetchone():
            # the random draws gave no cancelled sale: cancel one of today's, so every demo shows one
            for bi in self.sellers:
                self.cancel_today(bi, i)
                if self.db.execute("SELECT 1 FROM sales WHERE status='Cancelled'").fetchone():
                    break
        if manual_day:
            for bi in self.sellers:
                self.minute = 19 * 60 + 30
                self.one_sale(bi, i, manual=True)

    def one_sale(self, bi, i, manual=False):
        br, rng = self.branches[bi], self.rng
        picks = []
        for x in rng.choices(self.prods, [x['weight'] for x in self.prods], k=rng.choices([1, 2, 3, 4, 5],
                                                                                        [35, 30, 18, 10, 7])[0]):
            if x not in picks:
                picks.append(x)
        lines, subtotal = [], 0
        for x in picks:
            have = self.stock(bi, x)
            q = min(self.qty(x), math.floor(have) if x['unit'] != 'kg' else have)
            if q <= 0:
                continue
            price, sers = None, []
            if x['serial']:
                sers = self.in_stock_serials(bi, x, int(q))
                if len(sers) < q:
                    continue
            base = self.price(x)
            if rng.random() < self.p['price_change']:  # the customer bargained
                price = int(round(base * rng.uniform(0.92, 0.98) / (5 * B))) * 5 * B
            lines.append((x['id'], q, price, sers))
            subtotal += rnd(q * (price or base))
        if not lines:
            return
        discount = 0
        if rng.random() < 0.05 and subtotal >= 500 * B:
            discount = max(5 * B, int(subtotal * 0.05 / (5 * B)) * 5 * B)
        total = subtotal - discount
        r, customer, method = rng.random(), None, 'Cash'
        cash = self.p['cash_share']
        if r < cash:
            tendered = total if rng.random() < 0.4 else math.ceil(total / (50 * B)) * 50 * B
            if rng.random() < 0.15:
                customer = rng.choice(self.customers)
        elif r < cash + (1 - cash) * 0.45:
            method, tendered = 'Mobile banking', total
        elif r < cash + (1 - cash) * 0.85:
            method, tendered = 'Bank transfer', total
            customer = rng.choice(self.customers) if rng.random() < 0.4 else None
        else:  # credit: paid nothing or a part now, the rest later
            customer = rng.choice(self.customers)
            tendered = 0 if rng.random() < 0.4 else int(total * rng.uniform(0.2, 0.6) / (100 * B)) * 100 * B
            method = 'Cash' if tendered else 'Bank transfer'
        seller = self.seller(bi)
        kw = dict(allow_discount=True, allow_credit=True, allow_price=True, reference=self.ref(method) if tendered else '')
        if manual:
            mgr = self.user('manager')
            kw.update(manual=True, seller_id=seller['id'], notes='Power cut: written in the paper receipt book')
            sid = self.do(br, mgr, rules.create_sale, lines, discount, tendered, method, customer, mgr['id'],
                          (self.day - timedelta(days=1 if i else 0)).isoformat(), **kw)
        else:
            sid = self.do(br, seller, rules.create_sale, lines, discount, tendered, method, customer, seller['id'],
                          self.day.isoformat(), **kw)
        if sid:
            self.recent[bi].append((sid, i))
            self.recent[bi] = self.recent[bi][-80:]
            if tendered < total:
                self.credit.append((sid, bi, i))

    def customer_return(self, bi, i):
        cands = [s for s, d in self.recent[bi] if 0 < i - d <= 6]
        if not cands:
            return
        sid = self.rng.choice(cands)
        it = self.db.execute('SELECT si.*, p.serial_tracked FROM sale_items si JOIN products p ON p.id=si.product_id '
                             'WHERE sale_id=? AND si.qty-si.returned_qty>=1 ORDER BY RANDOM() LIMIT 1', (sid,)).fetchone()
        if not it:
            return
        sers = ''
        if it['serial_tracked']:
            r = self.db.execute("SELECT serial FROM serials WHERE sale_item_id=? AND status='Sold' LIMIT 1",
                                (it['id'],)).fetchone()
            sers = r['serial'] if r else ''
        mgr = self.user('manager')
        self.do(self.branches[bi], mgr, rules.sale_return, sid, it['id'], 1, self.rng.choice(SALE_RETURN_REASONS),
                mgr['id'], self.day.isoformat(), sers)

    def cancel_today(self, bi, i):
        today_sales = [s for s, d in self.recent[bi] if d == i]
        if not today_sales:
            return
        sid = today_sales[-1]
        mgr = self.user('manager')
        if self.do(self.branches[bi], mgr, rules.cancel_sale, sid, 'Entered by mistake; customer left', mgr['id']):
            self.recent[bi] = [(s, d) for s, d in self.recent[bi] if s != sid]
            self.credit = [c for c in self.credit if c[0] != sid]

    def collections(self, i):
        """Customers who bought on credit come back and pay, in parts or in full."""
        keep = []
        for sid, bi, d in self.credit:
            s = self.db.execute('SELECT * FROM sales WHERE id=?', (sid,)).fetchone()
            bal = rules.sale_balance(s)
            if s['status'] != 'Completed' or bal <= 0:
                continue
            if i - d >= 4 and self.rng.random() < 0.1:
                amount = bal if self.rng.random() < 0.55 or bal < 200 * B else int(bal / 2 / B) * B
                method = self.rng.choice(['Cash', 'Bank transfer', 'Mobile banking'])
                u = self.user('cashdesk') if bi == 0 else self.seller(bi)
                self.minute = self.rng.randint(9 * 60, 18 * 60)
                self.do(self.branches[bi], u, rules.pay_sale, sid, amount, method, self.day.isoformat(), u['id'],
                        self.ref(method))
                if amount < bal:
                    keep.append((sid, bi, d))
            else:
                keep.append((sid, bi, d))
        self.credit = keep

    # ---- projects, proposals and orders (v1.3)
    def job_items(self, n, serial=False):
        """n products the main shop has plenty of (the dearest first), for proposal and order lines."""
        out = [x for x in sorted(self.prods, key=lambda x: -x['base_price'])
               if x['serial'] == serial and self.stock(0, x) >= (3 if serial else 6)]
        return out[:n]

    def lines(self, picks, services=()):
        out = []
        for x, q in picks:
            cost = rnd(self.db.execute('SELECT avg_cost FROM product_stock WHERE product_id=? AND branch_id=?',
                                       (x['id'], self.branches[0]['id'])).fetchone()['avg_cost'])
            out.append({'kind': 'item', 'product_id': x['id'], 'qty': q, 'cost': cost, 'price': self.price(x)})
        for desc, q, cost, price in services:
            out.append({'kind': 'service', 'description': desc, 'qty': q, 'cost': cost * B, 'price': price * B})
        return out

    def proposal(self, user, customer, project, title, lines, steps):
        """A proposal taken through steps [(status, reason, user suffix)]."""
        br, day = self.branches[0], self.day.isoformat()
        pid = self.do(br, user, ro.save_proposal, None, customer, project, title, day, ro.default_valid_until(day),
                      core.setting('proposal_terms'), '', lines, user['id'])
        for to, reason, who in steps:
            self.tick(25)
            u = self.user(who)
            self.do(br, u, ro.set_status, pid, to, reason, u['id'])
        return pid

    def project_job(self):
        """A project with an accepted proposal converted to an order, partly sold and issued, and a rejected one."""
        name, ci, site, services = self.p['project']
        br, mgr, cust = self.branches[0], self.user('manager'), self.customers[ci]
        self.minute = 9 * 60
        prj = self.do(br, mgr, ro.save_project, None, name, cust, site, 'Equipment, delivery and installation.',
                      'Active', self.day.isoformat(), None, mgr['id'])
        items = self.job_items(3)
        picks = [(x, 4 if x['unit'] != 'kg' else 10) for x in items]
        serial = self.job_items(1, serial=True)
        picks += [(x, 2) for x in serial]
        ok = [('Pending Approval', '', 'manager'), ('Approved', 'Margins checked', 'admin'),
              ('Accepted', 'Customer confirmed by phone', 'manager')]
        pa = self.proposal(mgr, cust, prj, name, self.lines(picks, services), ok)
        self.tick(30)
        oid = self.do(br, mgr, ro.convert_proposal, pa, mgr['id'], self.day.isoformat())
        if not oid:
            return
        oid = oid[0]
        lines = ro.order_lines(self.db, oid)
        sell = {}
        for l in lines:
            if l['kind'] == 'service':
                sell[l['id']] = (1 if l['qty'] == 1 else l['qty'] / 2, '')
            elif l['serial_tracked']:
                sns = self.in_stock_serials(0, {'id': l['product_id']}, 2)
                sell[l['id']] = (len(sns), ', '.join(sns))
            elif l is lines[0]:
                sell[l['id']] = (l['qty'] / 2, '')
        total = sum(rnd(q * next(x['price'] for x in lines if x['id'] == k)) for k, (q, _s) in sell.items())
        self.tick(40)
        self.do(br, mgr, ro.sell_order, oid, sell, int(total / 2 / (100 * B)) * 100 * B, 'Bank transfer',
                self.ref('Bank transfer'), mgr['id'], self.day.isoformat())
        store = self.user('store')
        issue = {l['id']: (2, '') for l in lines[1:3] if l['kind'] == 'item' and not l['serial_tracked']}
        self.tick(60)
        iid = self.do(br, store, ro.issue_order, oid, issue, 'Taken to the site', store['id'], self.day.isoformat())
        if iid:
            line = self.db.execute('SELECT id FROM stock_issue_items WHERE issue_id=? ORDER BY id LIMIT 1',
                                   (iid,)).fetchone()
            self.tick(90)
            self.do(br, store, ro.return_issue, line['id'], 1, 'Not used at the site', store['id'])
        # a second offer for the same project that the customer turned down
        self.minute = 15 * 60
        self.proposal(mgr, cust, prj, name + ' (extra items)', self.lines([(x, 2) for x in items[:2]]),
                      [('Pending Approval', '', 'manager'), ('Approved', '', 'admin'),
                       ('Rejected', 'Customer said the price is too high; chose another supplier', 'manager')])
        # an approved proposal without a project, waiting for the customer's answer
        other = self.customers[(ci + 1) % len(self.customers)]
        self.proposal(mgr, other, None, 'Supply offer', self.lines([(x, 3) for x in items[1:]]),
                      [('Pending Approval', '', 'manager'), ('Approved', '', 'admin')])

    def more_proposals(self):
        """Last day: proposals in every other status, and standalone orders (one short of stock)."""
        br, mgr, cashier = self.branches[0], self.user('manager'), self.user('cashier')
        items = self.job_items(3)
        self.minute = 10 * 60
        c = self.customers
        self.proposal(cashier, c[2 % len(c)], None, 'Quotation requested by phone', self.lines([(items[0], 2)]),
                      [('Pending Approval', '', 'cashier')])
        self.proposal(cashier, c[4 % len(c)], None, 'Price list for a regular customer',
                      self.lines([(x, 1) for x in items]), [])
        self.proposal(mgr, c[1], None, 'Offer for an event', self.lines([(items[1], 5)]),
                      [('Pending Approval', '', 'manager'), ('Cancelled', 'Customer postponed the event', 'manager')])
        # standalone orders: one taken by phone and delivered, one larger than the stock (shortage warning)
        x = items[2]
        oid = self.do(br, mgr, ro.save_order, None, c[1], None, 'Phone order', self.day.isoformat(),
                      'Customer called; collects in the afternoon', self.lines([(x, 2)]), mgr['id'])
        if oid:
            line = ro.order_lines(self.db, oid)[0]
            self.tick(120)
            self.do(br, mgr, ro.sell_order, oid, {line['id']: (2, '')}, rnd(2 * line['price']), 'Cash', '', mgr['id'],
                    self.day.isoformat())
        big = math.ceil(self.stock(0, items[0])) + 5
        self.do(br, mgr, ro.save_order, None, c[0], None, 'Large order, waiting for stock', self.day.isoformat(), '',
                self.lines([(items[0], big)]), mgr['id'])

    # ---- the end: low stock to show, pinned reports
    def finish(self):
        db = self.db
        for x in self.prods:
            if x['low']:
                lowest = min(self.stock(bi, x) for bi in self.sellers)
                db.execute('UPDATE products SET min_stock=? WHERE id=?', (max(x['min'], math.floor(lowest) + 2), x['id']))
        for suffix, keys in (('admin', ['profit', 'sales_period', 'low']), ('account', ['profit', 'customer_balances']),
                             ('manager', ['sales_product', 'low'])):
            for k in keys:
                db.execute('INSERT OR IGNORE INTO report_use(user_id, report_key, uses, pinned, last_used) '
                           'VALUES (?,?,?,?,?)', (self.users[suffix]['id'], k, 5, 1, self.when()))


def main():
    ap = argparse.ArgumentParser(description='Load (or reset) or remove the Mizan demo businesses.')
    ap.add_argument('--remove', action='store_true', help='delete the demo businesses')
    ap.add_argument('--days', type=int, default=90, help='days of history to create (default 90)')
    a = ap.parse_args()
    from app import create_app
    app = create_app()
    if a.remove:
        remove(app)
        print('Done. Your own business data was not changed.')
        return
    load(app, days=max(7, a.days))
    print()
    print('Demo data is ready. Log in with one of these (password for all: demo123):')
    for b in BUSINESSES:
        print(f"  {b['name']:<20} " + ', '.join(f"{b['prefix']}.{u[0]}" for u in users_for(b)))
    print('Run  python demo.py  again to reset the demo data, or  python demo.py --remove  to delete it.')


if __name__ == '__main__':
    main()
