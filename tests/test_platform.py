"""Mizan Platform (SaaS): subscriptions, states, limits, payments and VAT invoices."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
import core  # noqa: E402
import saas  # noqa: E402


class PlatformTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dbfile = os.path.join(self.tmp, 'test.db')
        self.app = create_app(self.dbfile, testing=True)
        self.app.config['BACKUP_DIR'] = os.path.join(self.tmp, 'backups')
        self.c = self.app.test_client()
        self.plogin('admin', 'admin123')

    def tearDown(self):
        if core.pgdb.enabled():  # each test made its own schemas: remove them
            con = core.connect(self.app.config['PLATFORM_DB'])
            files = [core.business_file(self.app.config['PLATFORM_DB'], b)
                     for b in con.execute('SELECT * FROM businesses').fetchall()]
            con.close()
            for f in files + [self.app.config['PLATFORM_DB']]:
                core.drop_db(f)

    def post(self, url, data=None, **kw):
        with self.c.session_transaction() as s:
            s.setdefault('csrf', 'testtoken')
            tok = s['csrf']
        return self.c.post(url, data=dict(data or {}, csrf_token=tok), **kw)

    def plogin(self, user, pw):
        self.c.get('/platform/logout')
        r = self.post('/platform/login', {'username': user, 'password': pw})
        self.assertEqual(r.status_code, 302, 'platform login failed')

    def platform(self):
        return core.connect(self.app.config['PLATFORM_DB'])

    def biz(self, bid):
        con = self.platform()
        try:
            return con.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
        finally:
            con.close()

    def set_biz(self, bid, **cols):
        con = self.platform()
        try:
            for k, v in cols.items():
                con.execute(f'UPDATE businesses SET {k}=? WHERE id=?', (v, bid))
        finally:
            con.close()

    def new_business(self, trial=True):
        data = {'name': 'Second Shop', 'code': 'sec', 'admin_username': 'owner2', 'admin_name': 'Owner Two',
                'admin_password': 'secret2', 'phone': '0911 223344'}
        if trial:
            data['trial'] = '1'
        r = self.post('/platform/businesses', data)
        self.assertEqual(r.status_code, 302)
        return 2

    def state(self, b):
        with self.app.test_request_context():
            return saas.state(b)

    def shop_login(self, user, pw, ok=True):
        self.c.get('/logout')
        r = self.post('/login', {'username': user, 'password': pw})
        if ok:
            self.assertEqual(r.status_code, 302, 'shop login failed')
        return r

    # ---------------------------------------------------------------- business activity
    def agree(self, bid=2, version=None):
        with self.app.app_context():
            b = self.biz(bid)
            con = core.connect(core.business_file(core.platform_path(), b))
            con.execute('UPDATE users SET agreed_version=?', (version or core.LEGAL_VERSION,))
            con.close()

    def activity_row(self, bid=2):
        import activity
        with self.app.test_request_context():
            b = dict(self.biz(bid), **saas.info(self.biz(bid)))
            a = activity.summary(b)
            return a, activity.suggestions(b, a)

    def test_activity_counts_only_after_agreement(self):
        self.new_business()
        a, tips = self.activity_row()
        self.assertFalse(a['agreed'])
        self.assertEqual((a['logins'], a['used'], tips), (0, [], []))
        self.agree(version='2026-12-23')  # the terms before usage summaries do not count
        self.assertFalse(self.activity_row()[0]['agreed'])
        self.agree()
        self.shop_login('owner2', 'secret2')
        a, tips = self.activity_row()
        self.assertEqual((a['agreed'], a['logins'], a['quiet_days']), (True, 1, 0))
        self.assertIn(('help', 'Has no products yet. Help them add products (Excel import).'), tips)
        self.plogin('admin', 'admin123')
        page = self.c.get('/platform/activity').get_data(as_text=True)
        self.assertIn('Second Shop', page)
        self.assertIn('Help them add products', page)
        self.assertNotIn('owner2', page)  # no names of users
        self.assertNotIn('Second Shop', self.c.get('/platform/activity?show=offer').get_data(as_text=True))

    def test_activity_suggestions(self):
        import activity
        base = {'agreed': True, 'last_login': '2026-01-01 08:00', 'quiet_days': 0, 'sales': 30, 'sales_before': 30,
                'users': 2, 'branches': 1, 'products': 5, 'purchases_ever': 1, 'sales_ever': 60, 'used': []}
        b = {'state': 'Active', 'max_users': 10, 'max_branches': 3, 'addon_projects': 0}
        with self.app.test_request_context():
            tips = lambda **kw: activity.suggestions(b, dict(base, **kw))  # noqa: E731
            self.assertEqual(tips(), [])
            self.assertEqual(tips(quiet_days=6), [])
            self.assertEqual(tips(quiet_days=7), [('help', 'No login for 7 days.')])
            self.assertEqual(tips(sales=0), [('help', 'Logs in, but recorded no sale for 30 days.')])
            self.assertEqual(tips(sales=0, sales_before=0, sales_ever=0),
                             [('help', 'Has products but never recorded a sale.')])
            self.assertEqual(activity.stage(dict(b, state='Read-only'), dict(base, quiet_days=40)), '')
            self.assertEqual(tips(sales=15), [('help', 'Call: sales recorded fell from 30 to 15.')])
            self.assertEqual(tips(users=8), [('offer', 'Near its limit: 8 of 10 users.')])
            self.assertEqual(tips(purchases_ever=0)[0][0], 'help')
            self.assertEqual(tips(used=[('Serial numbers', 3)])[0][0], 'offer')
            self.assertEqual(tips(agreed=False, users=8), [])

    def test_activity_needs_platform_login_and_offers_choice(self):
        self.new_business()
        self.assertEqual(self.biz(2)['offers_ok'], 0)  # never on by itself
        self.shop_login('owner2', 'secret2')
        self.post('/admin/subscription', {'what': 'offers', 'offers': '1'})
        self.assertEqual(self.biz(2)['offers_ok'], 1)
        self.set_biz(2, end_date='2020-01-01', trial=0)  # read-only: they can still withdraw it
        self.post('/admin/subscription', {'what': 'offers'})
        self.assertEqual(self.biz(2)['offers_ok'], 0)
        self.c.get('/platform/logout')
        self.assertEqual(self.c.get('/platform/activity').status_code, 302)

    def test_reminder_to_inactive_business(self):
        import notify
        self.new_business()
        page = lambda: self.c.get('/platform/activity?show=inactive').get_data(as_text=True)  # noqa: E731
        self.assertNotIn('Second Shop', page())  # registered today: give them time
        self.assertEqual(self.c.get('/platform/businesses/2/remind').status_code, 302)
        self.set_biz(2, created_at='2020-01-01 08:00:00', email='shop2@example.com', contact='Owner Two')
        self.assertIn('Write reminder', page())
        text = self.c.get('/platform/businesses/2/remind').get_data(as_text=True)
        self.assertIn('Hello Owner Two', text)
        self.assertIn('nobody has logged in yet', text)
        self.assertIn('sms:', text)
        self.assertIn('ሰላም Owner Two', self.c.get('/platform/businesses/2/remind?lang=am').get_data(as_text=True))
        sent, real = [], notify.send
        notify.send = lambda cfg, subject, body, to=None: sent.append((subject, body, to))
        try:
            data = {'how': 'email', 'subject': 'Hi', 'text': 'Please log in'}
            self.post('/platform/businesses/2/remind', data)
            self.post('/platform/businesses/2/remind', data)  # not twice on one day
        finally:
            notify.send = real
        self.assertEqual(sent, [('Hi', 'Please log in', 'shop2@example.com')])
        self.assertIn('Last reminder:', page())
        # the administrator switches reminders off
        self.shop_login('owner2', 'secret2')
        self.post('/admin/subscription', {'what': 'offers'})
        self.assertEqual(self.biz(2)['reminders_off'], 1)
        self.plogin('admin', 'admin123')
        self.assertEqual(self.c.get('/platform/businesses/2/remind').status_code, 302)

    def test_agree_page_offers_box_only_for_administrators(self):
        self.new_business()
        self.app.config['LEGAL_GATE'] = True
        self.shop_login('owner2', 'secret2')
        self.assertIn(b'name="offers"', self.c.get('/agree').data)
        self.post('/agree', {'agree': '1', 'offers': '1'})
        self.assertEqual(self.biz(2)['offers_ok'], 1)

    # ---------------------------------------------------------------- login
    def test_separate_platform_login(self):
        # the Super Admin of the day became a platform administrator with the same password
        self.assertEqual(self.c.get('/platform/').status_code, 200)
        r = self.c.get('/platform/login')  # already logged in: straight to the platform dashboard
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/platform/'))
        self.c.get('/platform/logout')
        self.assertEqual(self.c.get('/platform/login').status_code, 200)
        self.assertEqual(self.c.get('/platform/').status_code, 302)
        r = self.post('/platform/login', {'username': 'cashier', 'password': 'cashier123'}, follow_redirects=True)
        self.assertIn(b'Wrong username or password', r.data)
        # a shop login does not open the platform
        self.shop_login('admin', 'admin123')
        self.assertEqual(self.c.get('/platform/businesses').status_code, 302)

    def test_existing_businesses_keep_working(self):
        b = self.biz(1)
        self.assertIsNone(b['end_date'])
        self.assertEqual(self.state(b), 'No end date')
        self.assertEqual((b['max_users'], b['max_branches']), (0, 0))  # no limits for what was there before

    # ---------------------------------------------------------------- trial, states, read-only, suspend
    def test_new_business_trial_and_states(self):
        bid = self.new_business()
        b = self.biz(bid)
        self.assertEqual(b['trial'], 1)
        self.assertEqual(b['end_date'], (date.today() + timedelta(days=29)).isoformat())
        with self.app.test_request_context():
            self.assertEqual(saas.state(b), 'Trial')
            row = dict(b, trial=0)
            t = date.today()
            for end, want in ((t + timedelta(days=30), 'Active'), (t + timedelta(days=3), 'Due soon'),
                              (t - timedelta(days=3), 'Grace'), (t - timedelta(days=8), 'Read-only')):
                row['end_date'] = end.isoformat()
                self.assertEqual(saas.state(row), want, end)
            self.assertEqual(saas.state(dict(row, suspended=1)), 'Suspended')
            self.assertEqual(saas.state(dict(row, active=0)), 'Deactivated')
        self.assertIn('Second Shop', self.c.get('/platform/businesses?state=Trial').data.decode())
        self.set_biz(bid, end_date=(date.today() + timedelta(days=5)).isoformat())
        self.assertIn('Second Shop', self.c.get('/platform/').data.decode())  # trial ending soon

    def test_read_only_after_grace(self):
        bid = self.new_business()
        self.set_biz(bid, end_date=(date.today() - timedelta(days=10)).isoformat(), trial=0)
        self.shop_login('owner2', 'secret2')
        html = self.c.get('/').data.decode()
        self.assertIn('Mizan is read-only', html)
        r = self.post('/products/categories', {'name': 'Drinks'}, follow_redirects=True)
        self.assertIn(b'nothing new can be saved', r.data)
        con = core.connect(core.business_file(self.app.config['PLATFORM_DB'], self.biz(bid)))
        self.assertIsNone(con.execute("SELECT 1 FROM categories WHERE name='Drinks'").fetchone())
        con.close()
        self.assertEqual(self.c.get('/admin/subscription').status_code, 200)  # can still see how to pay

    def test_grace_banner_and_suspend(self):
        bid = self.new_business()
        self.set_biz(bid, end_date=(date.today() - timedelta(days=2)).isoformat(), trial=0)
        self.shop_login('owner2', 'secret2')
        self.assertIn('becomes read-only', self.c.get('/').data.decode())
        self.plogin('admin', 'admin123')
        self.post(f'/platform/businesses/{bid}', {'what': 'suspend', 'reason': 'unpaid'})
        r = self.shop_login('owner2', 'secret2', ok=False)
        self.assertIn(b'suspended', r.data)
        self.plogin('admin', 'admin123')
        self.post(f'/platform/businesses/{bid}', {'what': 'unsuspend'})
        self.shop_login('owner2', 'secret2')

    # ---------------------------------------------------------------- limits
    def test_user_and_branch_limits(self):
        bid = self.new_business()
        self.post(f'/platform/businesses/{bid}', {'what': 'limits', 'max_users': '2', 'max_branches': '1',
                                                  'max_storage_mb': ''})
        self.shop_login('owner2', 'secret2')
        user = {'full_name': 'A', 'role': 'Cashier', 'password': 'secret1', 'active': '1', 'branch': ['1'],
                'once': 'a1'}
        self.post('/admin/users/new', dict(user, username='sec.a'))
        r = self.post('/admin/users/new', dict(user, username='sec.b', once='a2'), follow_redirects=True)
        self.assertIn(b'allows up to 2 active users', r.data)
        r = self.post('/admin/branches/new', {'code': 'B2', 'name': 'Bole', 'active': '1'}, follow_redirects=True)
        self.assertIn(b'allows up to 1 active branches', r.data)
        self.assertIn(b'Subscription', self.c.get('/admin/subscription').data)

    # ---------------------------------------------------------------- payments and invoices
    def test_payment_sent_confirmed_and_invoice(self):
        bid = self.new_business()
        trial_end = date.fromisoformat(self.biz(bid)['end_date'])
        self.shop_login('owner2', 'secret2')
        r = self.post('/admin/subscription', {'paid_on': date.today().isoformat(), 'months': '2',
                                              'total': '2,300', 'reference': 'TT-555'}, follow_redirects=True)
        self.assertIn(b'will check the bank', r.data)
        self.plogin('admin', 'admin123')
        html = self.c.get('/platform/payments').data.decode()
        self.assertIn('TT-555', html)
        con = self.platform()
        pid = con.execute("SELECT id FROM payments WHERE reference='TT-555'").fetchone()['id']
        con.close()
        r = self.post('/platform/payments', {'pid': pid, 'confirm': '1', 'months': '2'}, follow_redirects=True)
        self.assertIn(b'INV-000001', r.data)
        con = self.platform()
        pay = con.execute('SELECT * FROM payments WHERE id=?', (pid,)).fetchone()
        con.close()
        # 1,000 a month before VAT, 15% VAT on top; paid during the trial: continues after the trial
        self.assertEqual((pay['amount'], pay['vat'], pay['total']), (200000, 30000, 230000))
        self.assertEqual(pay['period_from'], (trial_end + timedelta(days=1)).isoformat())
        b = self.biz(bid)
        self.assertEqual(b['trial'], 0)
        self.assertEqual(b['end_date'], pay['period_to'])
        pdf = self.c.get(f'/platform/invoice/{pid}')
        self.assertEqual(pdf.mimetype, 'application/pdf')
        self.assertTrue(pdf.data.startswith(b'%PDF'))
        # the business downloads its own invoice, but not another business's
        self.shop_login('owner2', 'secret2')
        self.assertEqual(self.c.get(f'/admin/subscription/invoice/{pid}').status_code, 200)
        self.shop_login('admin', 'admin123')
        self.assertEqual(self.c.get(f'/admin/subscription/invoice/{pid}').status_code, 404)

    def test_record_payment_after_read_only_starts_today(self):
        bid = self.new_business()
        self.set_biz(bid, end_date=(date.today() - timedelta(days=40)).isoformat(), trial=0)
        r = self.post(f'/platform/businesses/{bid}', {'what': 'payment', 'paid_on': date.today().isoformat(),
                                                      'months': '1', 'reference': 'TT-1'}, follow_redirects=True)
        self.assertIn(b'Payment recorded', r.data)
        con = self.platform()
        pay = con.execute("SELECT * FROM payments WHERE reference='TT-1'").fetchone()
        con.close()
        self.assertEqual(pay['period_from'], date.today().isoformat())
        self.assertEqual(self.state(self.biz(bid)), 'Active')
        # rejecting a payment that a business sent
        self.post(f'/platform/businesses/{bid}', {'what': 'extend', 'days': '7'})
        self.assertEqual(self.biz(bid)['end_date'], (date.fromisoformat(pay['period_to']) + timedelta(days=7)).isoformat())

    def test_settings_price_including_vat(self):
        r = self.post('/platform/settings', {'what': 'settings', 'price_month': '1,150', 'price_includes_vat': '1',
                                             'vat_rate': '15', 'trial_days': '30', 'grace_days': '7',
                                             'due_soon_days': '7', 'max_users': '10', 'max_branches': '3',
                                             'max_storage_mb': '500', 'company_name': 'AG Software PLC',
                                             'bank_details': 'CBE 1000123456789'}, follow_redirects=True)
        self.assertIn(b'Settings saved', r.data)
        with self.app.test_request_context():
            self.assertEqual(saas.amounts(115000, 1), (100000, 15000, 115000))
        r = self.post('/platform/settings', {'what': 'admin', 'username': 'abebe', 'full_name': 'Abebe',
                                             'password': 'longpass1'}, follow_redirects=True)
        self.assertIn(b'can now log in', r.data)
        self.plogin('abebe', 'longpass1')

    # ---------------------------------------------------------------- configurable free trial
    def settings(self, **over):
        data = {'what': 'settings', 'price_month': '1,000', 'vat_rate': '15', 'trial_days': '30',
                'trial_grace_days': '0', 'grace_days': '7', 'due_soon_days': '7', 'max_users': '10',
                'max_branches': '3', 'max_storage_mb': '500', 'company_name': 'AG Software PLC'}
        data.update(over)
        return self.post('/platform/settings', data, follow_redirects=True)

    def test_every_new_business_gets_the_configured_trial(self):
        r = self.settings(trial_days='45')
        self.assertIn(b'Settings saved', r.data)
        self.new_business()
        self.assertEqual(self.biz(2)['end_date'], (date.today() + timedelta(days=44)).isoformat())
        # also when the business is added from the old Businesses page in the shop admin
        self.shop_login('admin', 'admin123')
        self.post('/admin/businesses', {'name': 'Third', 'code': 'THR', 'admin_username': 'owner3',
                                        'admin_name': 'Owner Three', 'admin_password': 'secret3', 'phone': '0911223344'})
        b = self.biz(3)
        self.assertEqual((b['trial'], b['end_date']), (1, (date.today() + timedelta(days=44)).isoformat()))
        self.plogin('admin', 'admin123')
        r = self.settings(trial_days='0')
        self.assertIn(b'1 to 365 days', r.data)

    def test_changing_trial_days_for_businesses_on_trial(self):
        self.new_business()
        self.set_biz(2, created_at=(date.today() - timedelta(days=20)).isoformat() + ' 09:00:00')
        before = self.biz(2)['end_date']
        self.settings(trial_days='14')  # new businesses only: the running trial keeps its end date
        self.assertEqual(self.biz(2)['end_date'], before)
        r = self.settings(trial_days='14', apply_trial='1')
        self.assertIn(b'applied to 1 business', r.data)
        end = date.today() - timedelta(days=20) + timedelta(days=13)
        self.assertEqual(self.biz(2)['end_date'], end.isoformat())
        self.assertEqual(self.state(self.biz(2)), 'Read-only')  # 14 days from 20 days ago: already over

    def test_trial_end_is_enforced_automatically(self):
        bid = self.new_business()
        self.set_biz(bid, end_date=(date.today() - timedelta(days=1)).isoformat())
        self.assertEqual(self.state(self.biz(bid)), 'Read-only')  # no extra days after a trial by default
        self.shop_login('owner2', 'secret2')
        self.assertIn('Your free trial ended on', self.c.get('/').data.decode())
        r = self.post('/products/categories', {'name': 'Drinks'}, follow_redirects=True)
        self.assertIn(b'nothing new can be saved', r.data)
        self.plogin('admin', 'admin123')
        self.settings(trial_grace_days='3')  # a few days to decide, if the Super Admin wants
        self.assertEqual(self.state(self.biz(bid)), 'Grace')
        # paying ends the trial: the paid month starts today
        self.post(f'/platform/businesses/{bid}', {'what': 'payment', 'paid_on': date.today().isoformat(),
                                                  'months': '1', 'reference': 'TT-9'})
        b = self.biz(bid)
        self.assertEqual(b['trial'], 0)
        self.assertEqual(self.state(b), 'Active')


    # ---------------------------------------------------------------- edit business registration
    def bset(self, bid, key):
        con = core.connect(core.business_file(self.app.config['PLATFORM_DB'], self.biz(bid)))
        try:
            return con.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()[0]
        finally:
            con.close()

    def test_edit_registration_in_platform(self):
        bid = self.new_business()
        page = self.c.get(f'/platform/businesses/{bid}').data.decode()
        self.assertIn('Business registration', page)
        self.assertIn('#registration', self.c.get('/platform/businesses').data.decode())
        r = self.post(f'/platform/businesses/{bid}', {'what': 'profile', 'name': 'Second Shop PLC', 'code': 'sec2',
                                                     'contact': 'Abe', 'phone': '0922', 'email': 'a@b.et',
                                                     'tin': '0012345678', 'address': 'Bole', 'notes': 'n'})
        self.assertEqual(r.status_code, 302)
        b = self.biz(bid)
        self.assertEqual((b['name'], b['code'], b['tin'], b['address'], b['phone']),
                         ('Second Shop PLC', 'SEC2', '0012345678', 'Bole', '0922'))
        self.assertEqual(self.bset(bid, 'shop_name'), 'Second Shop PLC')  # the business's own profile follows
        self.assertEqual(self.bset(bid, 'shop_tin'), '0012345678')
        # code must stay unique, name is required
        r = self.post(f'/platform/businesses/{bid}', {'what': 'profile', 'name': 'X', 'code': 'MAIN'},
                      follow_redirects=True)
        self.assertIn(b'Another business already uses this code', r.data)
        r = self.post(f'/platform/businesses/{bid}', {'what': 'profile', 'name': ' ', 'code': 'SEC2'},
                      follow_redirects=True)
        self.assertIn(b'name and code are required', r.data)
        self.assertEqual(self.biz(bid)['code'], 'SEC2')

    def test_super_admin_edits_registration_and_profile_syncs_back(self):
        bid = self.new_business()
        self.shop_login('admin', 'admin123')
        self.assertIn(f'/admin/businesses/{bid}/edit', self.c.get('/admin/businesses').data.decode())
        self.assertEqual(self.c.get(f'/admin/businesses/{bid}/edit').status_code, 200)
        r = self.post(f'/admin/businesses/{bid}/edit', {'name': 'Renamed', 'code': 'REN', 'tin': '999'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual((self.biz(bid)['name'], self.biz(bid)['code'], self.biz(bid)['tin']), ('Renamed', 'REN', '999'))
        self.assertEqual(self.biz(bid)['phone'], '0911 223344')  # a field not sent is kept
        # the business's own administrator edits its profile: the registration follows
        self.shop_login('owner2', 'secret2')
        self.assertEqual(self.c.get(f'/admin/businesses/{bid}/edit').status_code, 403)  # not a Super Admin
        self.post('/admin/settings', {'shop_name': 'Own Name', 'shop_phone': '0933', 'shop_email': '',
                                      'shop_tin': '111', 'shop_address': 'Piassa'})
        b = self.biz(bid)
        self.assertEqual((b['name'], b['phone'], b['tin'], b['address']), ('Own Name', '0933', '111', 'Piassa'))

    # ---------------------------------------------------------------- delete a business that was never used
    def bdb(self, bid):
        return core.business_file(self.app.config['PLATFORM_DB'], self.biz(bid))

    def test_delete_empty_business_in_platform(self):
        bid = self.new_business()
        path = self.bdb(bid)
        logos = os.path.join(self.app.config['DATA_DIR'] if core.pgdb.enabled() else
                             os.path.dirname(os.path.abspath(self.app.config['PLATFORM_DB'])), 'logos')
        os.makedirs(logos, exist_ok=True)
        logo = os.path.join(logos, f'business-{bid}.png')
        with open(logo, 'wb') as fh:
            fh.write(b'x')
        page = self.c.get(f'/platform/businesses/{bid}').data.decode()
        self.assertIn('Delete business', page)
        self.assertIn('Type the code SEC to confirm', page)
        # a wrong code deletes nothing
        r = self.post(f'/platform/businesses/{bid}', {'what': 'delete', 'confirm_code': 'MAIN'}, follow_redirects=True)
        self.assertIn(b'Type the business code SEC to confirm', r.data)
        self.assertIsNotNone(self.biz(bid))
        r = self.post(f'/platform/businesses/{bid}', {'what': 'delete', 'confirm_code': 'sec'})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.biz(bid))
        with self.app.app_context():
            self.assertFalse(core.db_exists(path))
        self.assertFalse(os.path.exists(logo))
        con = self.platform()
        try:
            self.assertIsNone(con.execute("SELECT 1 FROM logins WHERE username='owner2'").fetchone())
            log = con.execute("SELECT * FROM platform_log WHERE action='business_delete'").fetchone()
        finally:
            con.close()
        self.assertIn('owner2', log['details'])
        self.shop_login('owner2', 'secret2', ok=False)  # its users are gone
        # code and username are free again; the number of the deleted business is not reused
        self.plogin('admin', 'admin123')
        self.new_business()
        self.assertIsNone(self.biz(bid))
        self.assertEqual(self.biz(bid + 1)['code'], 'SEC')

    def test_business_with_transactions_or_payments_cannot_be_deleted(self):
        bid = self.new_business()
        con = core.connect(self.bdb(bid))
        try:
            con.execute("INSERT INTO expense_categories(id, name) VALUES (99, 'Test costs')")
            con.execute("INSERT INTO expenses(ref_no, category_id, amount, date, method) "
                        "VALUES ('EX-1', 99, 100, '2026-12-01', 'Cash')")
        finally:
            con.close()
        page = self.c.get(f'/platform/businesses/{bid}').data.decode()
        self.assertIn('It has transactions: 1 expenses.', page)
        self.assertNotIn('name="confirm_code"', page)
        r = self.post(f'/platform/businesses/{bid}', {'what': 'delete', 'confirm_code': 'SEC'}, follow_redirects=True)
        self.assertIn(b'It has transactions', r.data)
        self.assertIsNotNone(self.biz(bid))
        # the first business can never be deleted
        r = self.post('/platform/businesses/1', {'what': 'delete', 'confirm_code': 'MAIN'}, follow_redirects=True)
        self.assertIn(b'can never be deleted', r.data)
        self.assertIsNotNone(self.biz(1))
        # a business that paid its subscription keeps its VAT invoices
        con = core.connect(self.app.config['PLATFORM_DB'])
        try:
            con.execute("INSERT INTO businesses(id, code, name, db_file) VALUES (7, 'PAID', 'Paid', 'biz-7.db')")
            con.execute("INSERT INTO payments(business_id, paid_on) VALUES (7, '2026-12-01')")
        finally:
            con.close()
        r = self.post('/platform/businesses/7', {'what': 'delete', 'confirm_code': 'PAID'}, follow_redirects=True)
        self.assertIn(b'subscription payment', r.data)
        self.assertIsNotNone(self.biz(7))

    def test_super_admin_deletes_empty_business_in_admin(self):
        bid = self.new_business()
        self.shop_login('admin', 'admin123')
        self.assertIn('Delete business', self.c.get(f'/admin/businesses/{bid}/edit').data.decode())
        own = self.c.get('/admin/businesses/1/edit').data.decode()
        self.assertNotIn('name="confirm_code"', own)
        r = self.post('/admin/businesses/1/delete', {'confirm_code': 'MAIN'}, follow_redirects=True)
        self.assertIn(b'can never be deleted', r.data)
        self.shop_login('owner2', 'secret2')  # not a Super Admin
        self.assertEqual(self.post(f'/admin/businesses/{bid}/delete', {'confirm_code': 'SEC'}).status_code, 403)
        self.shop_login('admin', 'admin123')
        r = self.post(f'/admin/businesses/{bid}/delete', {'confirm_code': 'SEC'}, follow_redirects=True)
        self.assertIn(b'Business SEC Second Shop deleted', r.data)
        self.assertIsNone(self.biz(bid))
        audit = self.c.get('/admin/audit').data.decode()
        self.assertIn('SEC Second Shop (users freed: owner2)', audit)


if __name__ == '__main__':
    unittest.main()


class SelfRegistrationTest(unittest.TestCase):
    """A business registers itself on the login page and waits for approval."""
    setUp, tearDown, post, plogin, platform, state, shop_login = (
        PlatformTest.setUp, PlatformTest.tearDown, PlatformTest.post, PlatformTest.plogin, PlatformTest.platform,
        PlatformTest.state, PlatformTest.shop_login)

    def biz(self, bid):
        return PlatformTest.biz(self, bid)

    FORM = {'name': 'Selam Shop', 'phone': '0911223344', 'email': 'selam@example.com', 'address': 'Adama',
            'admin_name': 'Selam Owner', 'admin_username': 'selam', 'admin_password': 'Tena#2026yes',
            'confirm': 'Tena#2026yes', 'agree': '1'}

    def register(self, **extra):
        self.c.get('/platform/logout')
        return self.post('/register', dict(self.FORM, **extra))

    def test_register_waits_for_approval_then_logs_in(self):
        self.assertIn(b'Register here', self.c.get('/login').data)
        r = self.register()
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'waiting for approval', r.data)
        b = self.biz(2)
        self.assertEqual((b['name'], b['code'], b['approval'], b['phone'], b['contact']),
                         ('Selam Shop', 'SELAMS', 'pending', '0911223344', 'Selam Owner'))
        self.assertEqual(self.state(b), 'Waiting approval')
        r = self.post('/login', {'username': 'selam', 'password': 'Tena#2026yes'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'waiting for approval', r.data)
        # the platform sees it on the dashboard and approves it
        self.plogin('admin', 'admin123')
        self.assertIn(b'Registrations waiting for approval', self.c.get('/platform/').data)
        self.assertIn(b'Approve', self.c.get('/platform/businesses/2').data)
        self.post('/platform/businesses/2', {'what': 'approve'})
        b = self.biz(2)
        self.assertEqual(b['approval'], '')
        self.assertEqual(self.state(b), 'Trial')
        self.shop_login('selam', 'Tena#2026yes')
        self.assertEqual(self.c.get('/').status_code, 200)

    def test_register_needs_agreement_and_records_it(self):
        r = self.register(agree='')
        self.assertIn(b'agree to the Terms of Service', r.data)
        self.assertIsNone(self.biz(2))
        self.assertIn(b'/legal/terms', self.c.get('/register').data)
        self.register(offers='1')
        self.assertEqual(self.biz(2)['offers_ok'], 1)
        self.plogin('admin', 'admin123')
        self.post('/platform/businesses/2', {'what': 'approve'})
        self.app.config['LEGAL_GATE'] = True
        self.shop_login('selam', 'Tena#2026yes')
        r = self.c.get('/')
        self.assertEqual(r.status_code, 200)  # agreed when registering: not asked again

    def test_reject_and_super_admin_approval(self):
        self.register()
        self.register(name='Selam Shop', admin_username='other', phone='0922334455')
        self.assertEqual(self.biz(3)['code'], 'SELAMS2')  # codes never clash
        self.plogin('admin', 'admin123')
        self.post('/platform/businesses/2', {'what': 'reject'})
        self.assertEqual(self.state(self.biz(2)), 'Rejected')
        r = self.post('/login', {'username': 'selam', 'password': 'Tena#2026yes'})
        self.assertIn(b'not approved', r.data)
        # the Super Admin in the shop can approve too
        self.shop_login('admin', 'admin123')
        page = self.c.get('/admin/businesses').data
        self.assertIn(b'waiting for your approval', page)
        self.post('/admin/businesses', {'approve': '3'})
        self.assertEqual(self.biz(3)['approval'], '')
        self.shop_login('other', 'Tena#2026yes')

    def test_bad_input_robots_and_closed_registration(self):
        r = self.register(phone='12345')
        self.assertIn(b'phone number we can call', r.data)
        r = self.register(confirm='nope')
        self.assertIn(b'not the same', r.data)
        for weak in ('Sh#A1', 'nosymbol2026A', 'NOLOWER#2026', 'Selam#20260x', 'Password1!'.lower() + 'X'):
            r = self.register(admin_password=weak, confirm=weak)
            self.assertIn(b'password is too', r.data, weak)
        self.assertIsNone(self.biz(2))
        r = self.register(website='http://spam')
        self.assertIsNone(self.biz(2))
        self.plogin('admin', 'admin123')
        self.post('/platform/settings', {'what': 'settings', 'trial_days': '30'})  # box left unticked
        self.c.get('/platform/logout')
        self.assertNotIn(b'Register here', self.c.get('/login').data)
        r = self.register()
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.biz(2))


class RegistrationMailTest(unittest.TestCase):
    """Mizan Platform e-mails AG Software when a business registers itself (notify.py)."""
    tearDown, post, plogin, platform = PlatformTest.tearDown, PlatformTest.post, PlatformTest.plogin, PlatformTest.platform

    def setUp(self):
        import app as app_module
        app_module._signups.clear()  # the 5-an-hour limit counts registrations made by other tests
        PlatformTest.setUp(self)
    register = SelfRegistrationTest.register
    FORM = SelfRegistrationTest.FORM
    MAIL = {'what': 'mail', 'mail_on': '1', 'mail_host': 'mail.appmizan.org', 'mail_port': '465',
            'mail_security': 'ssl', 'mail_user': 'noreply@appmizan.org', 'mail_password': 'Secret#1',
            'mail_to': 'info@agsoftware.example'}

    def fake_smtp(self, fail=False):
        sent = []

        class Fake:
            def __init__(self, host, port, timeout=None, context=None):
                if fail:
                    raise OSError('connection refused')
                self.host = host

            def login(self, user, pw):
                sent.append(('login', user, pw))

            def send_message(self, msg):
                sent.append(('msg', msg['To'], msg['Subject'], msg.get_content()))

            def quit(self):
                pass
        from unittest import mock
        p = mock.patch('notify.smtplib.SMTP_SSL', Fake)
        p.start()
        self.addCleanup(p.stop)
        return sent

    def log(self, action):
        con = self.platform()
        try:
            return con.execute('SELECT * FROM platform_log WHERE action=? ORDER BY id DESC', (action,)).fetchone()
        finally:
            con.close()

    def test_settings_test_mail_and_registration_mail(self):
        sent = self.fake_smtp()
        self.post('/platform/settings', self.MAIL)
        page = self.c.get('/platform/settings').data.decode()
        self.assertIn('mail.appmizan.org', page)
        self.assertNotIn('Secret#1', page)  # the password is never shown back
        self.assertIn('saved; leave empty to keep it', page)
        # saving again with the password box empty keeps the password; the test e-mail uses it
        r = self.post('/platform/settings', dict(self.MAIL, mail_password='', test='1'), follow_redirects=True)
        self.assertIn(b'Test e-mail sent', r.data)
        self.assertEqual(sent[0], ('login', 'noreply@appmizan.org', 'Secret#1'))
        self.assertEqual(sent[1][2], 'Mizan test e-mail')
        # a business registers itself: AG Software gets an e-mail with its details and a link
        r = self.register()
        self.assertIn(b'waiting for approval', r.data)
        to, subject, body = sent[-1][1:]
        self.assertEqual((to, subject), ('info@agsoftware.example', 'New Mizan registration: Selam Shop'))
        self.assertIn('0911223344', body)
        self.assertIn('/platform/businesses/2', body)
        self.assertTrue(self.log('mail_sent'))
        # the Dashboard link shows how many wait
        self.plogin('admin', 'admin123')
        self.assertIn(b'1 new</span>', self.c.get('/platform/payments').data)

    def test_mail_failure_never_breaks_registration(self):
        self.post('/platform/settings', self.MAIL)
        self.fake_smtp(fail=True)
        r = self.register()
        self.assertIn(b'waiting for approval', r.data)
        self.assertIn('connection refused', self.log('mail_failed')['details'])
        self.plogin('admin', 'admin123')
        r = self.post('/platform/settings', dict(self.MAIL, test='1'), follow_redirects=True)
        self.assertIn(b'could not be sent', r.data)
        self.assertIn(b'Failed', self.c.get('/platform/settings').data)

    def test_mail_off_or_incomplete(self):
        sent = self.fake_smtp()
        self.register()
        self.assertEqual(sent, [])  # e-mail is off until it is set up
        self.plogin('admin', 'admin123')
        r = self.post('/platform/settings', dict(self.MAIL, mail_to=''), follow_redirects=True)
        self.assertIn(b'fill in the mail server', r.data)
        r = self.post('/platform/settings', dict(self.MAIL, mail_port='abc'), follow_redirects=True)
        self.assertIn(b'mail port', r.data)


class RegistrationCodeTest(RegistrationMailTest):
    """A business that registers itself confirms its e-mail with a 6-digit code; then it is active at once."""
    test_settings_test_mail_and_registration_mail = test_mail_failure_never_breaks_registration = None
    test_mail_off_or_incomplete = None

    def setUp(self):
        RegistrationMailTest.setUp(self)
        self.sent = self.fake_smtp()
        self.post('/platform/settings', dict(self.MAIL, mail_verify='1'))

    def code(self):
        import re
        return re.search(r'\b(\d{6})\b', self.sent[-1][3]).group(1)

    def test_code_then_active_and_owner_told(self):
        r = self.register(email='')
        self.assertIn(b'Type your e-mail address', r.data)
        r = self.register()
        self.assertEqual(r.status_code, 302)
        to, subject, _ = self.sent[-1][1:]
        self.assertEqual(to, 'selam@example.com')
        self.assertTrue(subject.startswith('Your Mizan code'))
        self.assertEqual(self.biz(2)['approval'], 'unverified')
        self.assertEqual(PlatformTest.state(self, self.biz(2)), 'Not verified')
        self.assertIn(b'selam@example.com', self.c.get('/register/verify').data)
        n_owner = sum(1 for m in self.sent if m[0] == 'msg' and m[1] == 'info@agsoftware.example')
        self.assertEqual(n_owner, 0)  # AG Software hears nothing before the e-mail is confirmed
        wrong = '000000' if self.code() != '000000' else '111111'
        r = self.post('/register/verify', {'code': wrong}, follow_redirects=True)
        self.assertIn(b'Wrong code. 4 tries left.', r.data)
        r = self.post('/register/verify', {'code': self.code()})
        self.assertIn(b'registered and active', r.data)
        b = self.biz(2)
        self.assertEqual((b['approval'], b['trial']), ('', 1))
        self.assertEqual(self.sent[-1][1:3], ('info@agsoftware.example', 'New Mizan business: Selam Shop'))
        PlatformTest.shop_login(self, 'selam', 'Tena#2026yes')

    def test_manual_approval_setting_resend_and_login_redirect(self):
        self.post('/platform/settings', {'what': 'settings', 'trial_days': '30', 'self_signup': '1', 'signup_manual': '1'})
        self.register()
        first = self.code()
        r = self.post('/register/verify', {'resend': '1'}, follow_redirects=True)
        self.assertIn(b'Wait a minute', r.data)
        self.set_old_send(2)
        r = self.post('/register/verify', {'resend': '1'}, follow_redirects=True)
        self.assertIn(b'A new code was sent', r.data)
        r = self.post('/register/verify', {'code': first}, follow_redirects=True)  # the old code no longer works
        self.assertIn(b'Wrong code', r.data)
        # logging in before confirming leads back to the code page
        self.c.get('/logout')
        r = self.post('/login', {'username': 'selam', 'password': 'Tena#2026yes'})
        self.assertIn('/register/verify', r.headers['Location'])
        r = self.post('/register/verify', {'code': self.code()})
        self.assertIn(b'waiting for approval', r.data)
        self.assertEqual(self.biz(2)['approval'], 'pending')
        self.assertEqual(self.sent[-1][2], 'New Mizan registration: Selam Shop')

    def test_never_confirmed_is_removed_after_a_day(self):
        self.register()
        con = self.platform()
        con.execute("UPDATE businesses SET created_at='2000-01-01 00:00:00' WHERE id=2")
        con.close()
        self.register(name='Other Shop', admin_username='other', phone='0922334455')
        self.assertIsNone(self.biz(2))
        self.assertEqual(self.biz(3)['approval'], 'unverified')
        self.register()  # the username is free again
        self.assertEqual(self.biz(4)['name'], 'Selam Shop')

    def set_old_send(self, bid):
        con = self.platform()
        con.execute("UPDATE businesses SET verify_sent_at='2000-01-01T00:00:00' WHERE id=?", (bid,))
        con.close()

    def biz(self, bid):
        return PlatformTest.biz(self, bid)
