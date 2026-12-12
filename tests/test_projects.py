"""Projects, proposals and orders (SRS v1.3, AC-033 .. AC-042)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import connect  # noqa: E402
import test_app  # noqa: E402  (the module, not the class, so its tests are not run twice)

# the shop test helpers (log in, post forms, add products and purchases), without its tests
Helpers = type('Helpers', (unittest.TestCase,), {k: v for k, v in vars(test_app.ShopTest).items()
                                                  if callable(v) and not k.startswith('test_')})


class ProjectTest(Helpers):
    def setUp(self):
        test_app.ShopTest.setUp(self)
        self.set_addon(1)                                           # a paid add-on: off for a new business
        self.p = self.product('SW1', price='5000')                  # switch, 10 in stock at 4000
        self.purchase(self.p['id'], '10', '4000')
        self.cable = self.product('CB1', price='60')                # cable per metre, 100 at 40
        self.purchase(self.cable['id'], '100', '40')
        self.post('/customers/new', {'name': 'Awash Bank', 'phone': '0911'}, once=False)
        self.cust = self.one('SELECT id FROM customers ORDER BY id DESC')['id']

    def set_addon(self, on):
        p = connect(self.app.config['PLATFORM_DB'])
        p.execute('UPDATE businesses SET addon_projects=? WHERE id=1', (on,))
        p.close()

    def lines(self, rows):
        """rows: (kind, product id or '', description, qty, cost, price)"""
        return {'kind': [r[0] for r in rows], 'pid': [str(r[1]) for r in rows], 'desc': [r[2] for r in rows],
                'unit': ['' for r in rows], 'qty': [r[3] for r in rows], 'cost': [r[4] for r in rows],
                'price': [r[5] for r in rows]}

    def new_project(self):
        self.post('/projects/new', {'name': 'Head office network', 'customer_id': self.cust, 'site': 'Bole',
                                    'status': 'Active'}, once=False)
        return self.one('SELECT * FROM projects ORDER BY id DESC')

    def new_proposal(self, project=None, submit=False, switches='3', cable='80'):
        data = {'customer_id': self.cust, 'project_id': project or '', 'title': 'Network installation',
                'date': '2026-11-29', 'valid_until': '2099-12-31', 'terms': 'Valid 30 days', 'notes': ''}
        data.update(self.lines([('item', self.p['id'], '24-port switch', switches, '4000', '5000'),
                                ('item', self.cable['id'], '', cable, '40', '60'),
                                ('service', '', 'Installation and configuration', '1', '3000', '8000')]))
        if submit:
            data['submit'] = '1'
        self.post('/proposals/new', data)
        return self.one('SELECT * FROM proposals ORDER BY id DESC')

    def status(self, prop, to, reason=''):
        self.post(f"/proposals/{prop['id']}/status", {'to': to, 'reason': reason})
        return self.one('SELECT * FROM proposals WHERE id=?', prop['id'])

    def stock_of(self, pid):
        return self.one('SELECT stock FROM products WHERE id=?', pid)['stock']

    # AC-033, AC-034: a proposal with equipment, quantities, costs, prices, margins and services; no stock change
    def test_proposal_totals_and_pdf(self):
        prj = self.new_project()
        prop = self.new_proposal(prj['id'])
        self.assertEqual((prop['status'], prop['project_id'], prop['valid_until']), ('Draft', prj['id'], '2099-12-31'))
        items = self.db().execute('SELECT * FROM proposal_items WHERE proposal_id=? ORDER BY id', (prop['id'],)).fetchall()
        self.assertEqual([(i['kind'], i['qty'], i['unit_cost'], i['price']) for i in items],
                         [('item', 3, 400000, 500000), ('item', 80, 4000, 6000), ('service', 1, 300000, 800000)])
        self.assertEqual(items[1]['description'], 'Item CB1')  # empty description: the product name
        self.assertEqual(self.stock_of(self.p['id']), 10)
        page = self.c.get(f"/proposals/{prop['id']}").data.decode()
        self.assertIn('27,800.00', page)  # 15,000 + 4,800 + 8,000
        r = self.c.get(f"/proposals/{prop['id']}/pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/pdf')
        self.assertTrue(r.data.startswith(b'%PDF'))
        import zlib
        import re
        text = b''.join(zlib.decompress(m) for m in re.findall(rb'stream\n(.*?)\nendstream', r.data, re.S)
                        if not m.startswith(b'\xff'))
        self.assertIn(b'27,800.00', text)
        self.assertIn(b'DRAFT', text)
        self.assertNotIn(b'4,000.00', text)  # costs are never on the customer's PDF
        # a proposal can also be made without a project
        self.assertIsNone(self.new_proposal()['project_id'])

    # AC-035: internal statuses, reason for rejection, history of every change
    def test_line_units_from_the_list(self):
        data = {'customer_id': self.cust, 'project_id': '', 'title': 'Units', 'date': '2026-11-29',
                'valid_until': '2099-12-31', 'terms': '', 'notes': ''}
        data.update(self.lines([('item', self.p['id'], '', '2', '4000', '5000'),
                                ('service', '', 'Site survey', '3', '0', '500')]))
        data['unit'] = ['PCS', 'trip']
        self.post('/proposals/new', data)
        prop = self.one('SELECT * FROM proposals ORDER BY id DESC')
        units = [r['unit'] for r in self.db().execute('SELECT unit FROM proposal_items WHERE proposal_id=? ORDER BY id',
                                                      (prop['id'],))]
        self.assertEqual(units, ['pcs', 'trip'])  # the list's spelling; a new unit joins the list
        self.assertIn('trip', self.one("SELECT value FROM settings WHERE key='units'")['value'].split(','))
        page = self.c.get('/proposals/new').data.decode()
        self.assertIn('<select name="unit" data-units', page)
        self.assertIn('<option>hour</option>', page)

    def test_status_flow_and_audit(self):
        prop = self.new_proposal(submit=True)
        self.assertEqual(prop['status'], 'Pending Approval')
        self.assertEqual(self.status(prop, 'Rejected')['status'], 'Pending Approval')  # no reason: refused
        self.assertEqual(self.status(prop, 'Accepted')['status'], 'Pending Approval')  # cannot skip approval
        self.assertEqual(self.status(prop, 'Approved')['status'], 'Approved')
        self.assertEqual(self.c.get(f"/proposals/{prop['id']}/edit").status_code, 302)  # not a draft any more
        p2 = self.status(prop, 'Rejected', 'Customer found a cheaper offer')
        self.assertEqual((p2['status'], p2['reason']), ('Rejected', 'Customer found a cheaper offer'))
        self.assertEqual(self.status(prop, 'Approved')['status'], 'Rejected')  # final
        log = [(r['from_status'], r['to_status'], r['reason']) for r in
               self.db().execute('SELECT * FROM proposal_log WHERE proposal_id=? ORDER BY id', (prop['id'],))]
        self.assertEqual(log, [('', 'Draft', 'Created'), ('Draft', 'Pending Approval', ''),
                               ('Pending Approval', 'Approved', ''),
                               ('Approved', 'Rejected', 'Customer found a cheaper offer')])
        # copy as a new draft to offer again
        self.post(f"/proposals/{prop['id']}/copy")
        new = self.one('SELECT * FROM proposals ORDER BY id DESC')
        self.assertEqual((new['status'], new['id'] != prop['id']), ('Draft', True))
        self.assertEqual(self.one('SELECT COUNT(*) n FROM proposal_items WHERE proposal_id=?', new['id'])['n'], 3)
        # AC-037: only an accepted proposal can be converted
        self.post(f"/proposals/{new['id']}/convert")
        self.assertEqual(self.one('SELECT COUNT(*) n FROM orders')['n'], 0)

    def test_permissions(self):  # AC-036
        prop = self.new_proposal(submit=True)
        self.login('cashier', 'cashier123')   # Sales Attendant: may prepare, not approve
        self.assertEqual(self.c.get('/proposals/new').status_code, 200)
        self.assertEqual(self.status(prop, 'Approved')['status'], 'Pending Approval')
        self.login('cashdesk', 'cashdesk123')  # Cashier: nothing here
        self.assertEqual(self.c.get('/proposals').status_code, 403)
        self.login('manager', 'manager123')
        self.assertEqual(self.status(prop, 'Approved')['status'], 'Approved')

    # AC-037..AC-040, AC-042: convert, stock check, no deduction until sale / issue, traceability
    def test_convert_sell_issue_and_trace(self):
        prj = self.new_project()
        prop = self.new_proposal(prj['id'], submit=True, switches='12')   # 12 needed, 10 in stock
        self.status(prop, 'Approved')
        self.status(prop, 'Accepted', 'Confirmed by phone')
        self.assertEqual(self.stock_of(self.p['id']), 10)   # accepting deducts nothing
        r = self.post(f"/proposals/{prop['id']}/convert", follow_redirects=True)
        self.assertIn(b'short 2', r.data)                     # availability warning
        o = self.one('SELECT * FROM orders ORDER BY id DESC')
        self.assertEqual((o['project_id'], o['proposal_id'], o['customer_id']), (prj['id'], prop['id'], self.cust))
        self.assertEqual(self.one('SELECT order_id FROM proposals WHERE id=?', prop['id'])['order_id'], o['id'])
        self.assertEqual(self.stock_of(self.p['id']), 10)   # converting deducts nothing
        self.post(f"/proposals/{prop['id']}/convert")         # only once
        self.assertEqual(self.one('SELECT COUNT(*) n FROM orders')['n'], 1)
        lines = {r['kind'] + str(r['product_id']): r for r in self.db().execute('SELECT * FROM order_items')}
        sw, cb, svc = lines[f"item{self.p['id']}"], lines[f"item{self.cable['id']}"], lines['serviceNone']
        # sell 10 switches + the installation service; more than ordered is refused
        self.post(f"/orders/{o['id']}/sell", {f"q_{sw['id']}": '13', 'tendered': '0'})
        self.assertEqual(self.stock_of(self.p['id']), 10)
        self.post(f"/orders/{o['id']}/sell", {f"q_{sw['id']}": '10', f"q_{svc['id']}": '1', 'tendered': '20000'})
        s = self.one('SELECT * FROM sales ORDER BY id DESC')
        self.assertEqual((s['order_id'], s['total'], s['paid']), (o['id'], 10 * 500000 + 800000, 2000000))
        self.assertEqual(self.stock_of(self.p['id']), 0)    # stock left with the sale (FIFO)
        self.assertEqual(self.one('SELECT order_item_id FROM sale_items WHERE sale_id=?', s['id'])['order_item_id'], sw['id'])
        rec = self.c.get(f"/sales/{s['id']}/receipt").data
        self.assertIn(b'Installation and configuration', rec)
        # issue 50 m of cable to the project: stock out at FIFO cost, no sale
        self.post(f"/orders/{o['id']}/issue", {f"i_{cb['id']}": '50', 'notes': 'to site'})
        iss = self.one('SELECT * FROM stock_issue_items ORDER BY id DESC')
        self.assertEqual((iss['qty'], iss['cost']), (50, 4000))
        self.assertEqual(self.stock_of(self.cable['id']), 50)
        mv = self.one("SELECT * FROM stock_moves WHERE move_type='project_issue'")
        self.assertEqual((mv['qty'], mv['ref_type']), (-50, 'issue'))
        # 5 m come back unused
        self.post(f"/orders/issue-lines/{iss['id']}/return", {'qty': '5', 'reason': 'not used'})
        self.assertEqual(self.stock_of(self.cable['id']), 55)
        # order page: what is left, project costs
        page = self.c.get(f"/orders/{o['id']}").data.decode()
        self.assertIn('In progress', page)
        con = self.db()
        import rules_orders
        sm = rules_orders.project_summary(con, prj['id'])
        con.close()
        self.assertEqual(sm['revenue'], 5800000)
        self.assertEqual(sm['sold_cost'], 10 * 400000)
        self.assertEqual(sm['issued_cost'], 45 * 4000)
        self.assertEqual(self.c.get(f"/projects/{prj['id']}").status_code, 200)
        # the order cannot be cancelled after deliveries, only closed
        self.post(f"/orders/{o['id']}/end", {'to': 'Cancelled', 'reason': 'x'})
        self.assertEqual(self.one('SELECT status FROM orders WHERE id=?', o['id'])['status'], 'Open')
        self.post(f"/orders/{o['id']}/end", {'to': 'Closed', 'reason': 'Customer buys the rest elsewhere'})
        self.assertEqual(self.one('SELECT status FROM orders WHERE id=?', o['id'])['status'], 'Closed')
        # cancelling the sale gives the order lines back (worked out from completed sales)
        self.post(f"/sales/{s['id']}/cancel", {'reason': 'test'})
        self.assertEqual(self.stock_of(self.p['id']), 10)

    # AC-041: standalone orders, no project needed
    def test_standalone_order(self):
        data = {'customer_id': '', 'project_id': '', 'title': 'Phone order', 'date': '2026-11-29', 'notes': ''}
        data.update(self.lines([('item', self.p['id'], '', '2', '', '5200')]))
        self.post('/orders/new', data)
        o = self.one('SELECT * FROM orders ORDER BY id DESC')
        self.assertIsNone(o['project_id'])
        it = self.one('SELECT * FROM order_items WHERE order_id=?', o['id'])
        self.assertEqual((it['est_cost'], it['price']), (400000, 520000))   # cost filled in from today's cost
        self.assertEqual(self.stock_of(self.p['id']), 10)
        self.post(f"/orders/{o['id']}/sell", {f"q_{it['id']}": '2', 'tendered': '5000'})  # walk-in: must pay in full
        self.assertEqual(self.stock_of(self.p['id']), 10)
        self.post(f"/orders/{o['id']}/sell", {f"q_{it['id']}": '2', 'tendered': '10400'})
        self.assertEqual(self.stock_of(self.p['id']), 8)
        s = self.one('SELECT * FROM sale_items ORDER BY id DESC')
        self.assertEqual((s['price'], s['default_price']), (520000, 500000))   # agreed order price
        self.assertIn(b'Completed', self.c.get(f"/orders/{o['id']}").data)
        # nothing delivered yet -> can be cancelled with a reason
        self.post('/orders/new', data)
        o2 = self.one('SELECT * FROM orders ORDER BY id DESC')
        self.post(f"/orders/{o2['id']}/end", {'to': 'Cancelled', 'reason': 'Customer called off'})
        self.assertEqual(self.one('SELECT status FROM orders WHERE id=?', o2['id'])['status'], 'Cancelled')

    def test_serial_numbers_on_issue(self):  # AC-040
        con = self.db()
        con.execute('UPDATE products SET serial_tracked=1 WHERE id=?', (self.p['id'],))
        con.close()
        p = self.product('AP1', price='3000')
        con = self.db()
        con.execute('UPDATE products SET serial_tracked=1 WHERE id=?', (p['id'],))
        con.close()
        self.purchase(p['id'], '2', '2000', serials='AP-1\nAP-2')
        data = {'customer_id': self.cust, 'project_id': '', 'title': 'Wifi', 'date': '2026-11-29', 'notes': ''}
        data.update(self.lines([('item', p['id'], '', '2', '', '3000')]))
        self.post('/orders/new', data)
        o = self.one('SELECT * FROM orders ORDER BY id DESC')
        it = self.one('SELECT * FROM order_items WHERE order_id=?', o['id'])
        self.post(f"/orders/{o['id']}/issue", {f"i_{it['id']}": '1'})           # serial number missing
        self.assertEqual(self.stock_of(p['id']), 2)
        self.post(f"/orders/{o['id']}/issue", {f"i_{it['id']}": '1', f"sn_{it['id']}": 'AP-2'})
        self.assertEqual(self.one("SELECT status FROM serials WHERE serial='AP-2'")['status'], 'Issued')
        iss = self.one('SELECT * FROM stock_issue_items ORDER BY id DESC')
        self.post(f"/orders/issue-lines/{iss['id']}/return", {'qty': '1', 'reason': 'spare', 'serials': 'AP-2'})
        self.assertEqual(self.one("SELECT status FROM serials WHERE serial='AP-2'")['status'], 'In stock')
        self.assertEqual(self.stock_of(p['id']), 2)

    def test_pages_and_report(self):  # AC-042
        prj = self.new_project()
        prop = self.new_proposal(prj['id'], submit=True)
        self.status(prop, 'Approved')
        self.status(prop, 'Accepted')
        self.post(f"/proposals/{prop['id']}/convert")
        for url in ('/projects', '/projects/new', '/proposals', '/proposals/new', '/orders', '/orders/new',
                    '/proposals?status=expired', '/orders?status=Open', f"/projects/{prj['id']}/edit"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        import reports
        cat = next(c for c in reports.CATEGORIES if c[0] == 'projects')
        for k, _t, _f in cat[4]:
            r = self.c.get(f'/reports/?r={k}&start=2000-01-01&end=2099-12-31')
            self.assertEqual(r.status_code, 200, k)
        self.assertIn(b'Accepted', self.c.get('/reports/?r=proposal_log&start=2000-01-01&end=2099-12-31').data)

    def test_addon_off(self):
        """Projects & orders is a paid add-on: off = no menu, pages, reports or help for it; data is kept."""
        prj = self.new_project()
        self.set_addon(0)
        home = self.c.get('/').data.decode()
        self.assertNotIn('/proposals', home)
        self.assertNotIn('gtitle">Projects', home)
        for url in ('/projects', '/proposals', '/orders/new', f"/projects/{prj['id']}"):
            self.assertEqual(self.c.get(url).status_code, 403, url)
        self.assertEqual(self.post('/projects/new', {'name': 'X', 'customer_id': self.cust}, once=False).status_code,
                         403)
        self.assertNotIn(b'Proposals by status', self.c.get('/reports/').data)
        self.assertNotIn(b'Proposals by status', self.c.get('/reports/?r=proposals').data)  # back to the list
        self.assertIn(b'paid add-on', self.c.get('/manual').data)
        self.set_addon(1)                                               # on again: everything is back
        self.assertIn(b'Head office network', self.c.get('/projects').data)

    def test_platform_switch_and_price(self):
        import saas
        self.set_addon(0)
        self.c.get('/platform/logout')
        self.post('/platform/login', {'username': 'admin', 'password': 'admin123'}, once=False)
        self.post('/platform/settings', {'what': 'settings', 'price_month': '1,000', 'addon_projects_price': '500',
                                         'vat_rate': '15', 'trial_days': '30', 'trial_grace_days': '0',
                                         'grace_days': '7', 'due_soon_days': '7', 'max_users': '10',
                                         'max_branches': '3', 'max_storage_mb': '500'}, once=False)
        self.post('/platform/businesses/1', {'what': 'addons', 'addon_projects': '1'}, once=False)
        p = connect(self.app.config['PLATFORM_DB'])
        b = p.execute('SELECT * FROM businesses WHERE id=1').fetchone()
        self.assertEqual(b['addon_projects'], 1)
        self.assertIn('+ Projects', self.c.get('/platform/businesses').data.decode())
        with self.app.test_request_context():
            self.assertEqual(saas.price_of(b), 150000)                  # 1,000 + 500 add-on
        page = self.c.get('/platform/businesses/1').data.decode()
        self.assertIn('Projects &amp; orders 500.00', page)
        self.post('/platform/businesses/1', {'what': 'payment', 'paid_on': '2026-12-01', 'months': '1',
                                             'reference': 'TT1'}, once=False)
        pay = p.execute('SELECT * FROM payments ORDER BY id DESC').fetchone()
        p.close()
        self.assertEqual((pay['amount'], pay['addons']), (150000, 'Projects & orders'))
        self.assertEqual(self.c.get(f"/platform/invoice/{pay['id']}").status_code, 200)
        self.post('/platform/businesses/1', {'what': 'addons'}, once=False)  # box not ticked = off
        self.assertEqual(self.one_platform('SELECT addon_projects FROM businesses WHERE id=1')[0], 0)

    def one_platform(self, sql):
        p = connect(self.app.config['PLATFORM_DB'])
        try:
            return p.execute(sql).fetchone()
        finally:
            p.close()

    def test_existing_users_keep_it(self):
        """Updating a business that already has projects keeps the add-on on (nothing disappears)."""
        self.new_project()
        p = connect(self.app.config['PLATFORM_DB'])
        p.execute('UPDATE businesses SET addon_projects=0')
        p.execute('ALTER TABLE businesses DROP COLUMN addon_projects')  # as before this update
        p.close()
        self.restart_after_update()
        self.assertEqual(self.one_platform('SELECT addon_projects FROM businesses WHERE id=1')[0], 1)


if __name__ == '__main__':
    unittest.main()
