"""The demo data (demo.py): loads, shows every scenario, opens in the app, and can be removed again."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
import core  # noqa: E402
import demo  # noqa: E402
import reports  # noqa: E402


class DemoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.shop = os.path.join(cls.tmp, 'shop.db')
        cls.app = create_app(cls.shop, testing=True)
        cls.app.config['BACKUP_DIR'] = os.path.join(cls.tmp, 'backups')
        cls.ids = demo.load(cls.app, days=30, log=lambda *_: None)

    def biz(self, bid):
        p = core.connect(self.app.config['PLATFORM_DB'])
        row = p.execute('SELECT * FROM businesses WHERE id=?', (bid,)).fetchone()
        p.close()
        return core.connect(core.business_file(self.app.config['PLATFORM_DB'], row))

    def count(self, con, sql):
        return con.execute(sql).fetchone()[0]

    def login(self, c, user):
        with c.session_transaction() as s:
            s['csrf'] = 'testtoken'
        r = c.post('/login', data={'username': user, 'password': demo.PASSWORD, 'csrf_token': 'testtoken'})
        self.assertEqual(r.status_code, 302, f'login {user} failed')

    def test_every_scenario_is_there(self):
        self.assertEqual(len(self.ids), 3)
        for bid in self.ids:
            con = self.biz(bid)
            n = lambda sql: self.count(con, sql)  # noqa: E731
            self.assertGreaterEqual(n('SELECT COUNT(*) FROM branches'), 2)
            self.assertGreater(n('SELECT COUNT(*) FROM sales WHERE manual=1'), 0)
            self.assertGreater(n("SELECT COUNT(*) FROM sales WHERE status='Cancelled'"), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM sales WHERE discount>0'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM sale_items WHERE price_by IS NOT NULL'), 0)
            self.assertGreater(n("SELECT COUNT(*) FROM sale_payments WHERE reference<>''"), 0)
            self.assertGreater(n("SELECT COUNT(*) FROM sales WHERE status='Completed' AND total-refunded-paid>0"), 0)
            self.assertGreater(n("SELECT COUNT(*) FROM returns WHERE kind='sale'"), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM purchase_returns'), 0)
            self.assertEqual(n("SELECT COUNT(*) FROM purchases WHERE status='Draft'"), 1)
            self.assertEqual(n("SELECT COUNT(*) FROM purchases WHERE status='Cancelled'"), 1)
            self.assertGreater(n("SELECT COUNT(*) FROM purchases WHERE status='Received' AND paid=0"), 0)
            self.assertGreater(n("SELECT COUNT(*) FROM purchases WHERE status='Received' AND paid>0 "
                                 "AND paid<total-returned_value"), 0)
            for st in ('Received', 'In transit', 'Cancelled'):
                self.assertGreater(n(f"SELECT COUNT(*) FROM transfers WHERE status='{st}'"), 0, st)
            for mt in ('damaged', 'lost', 'correction', 'stocktake'):
                self.assertGreater(n(f"SELECT COUNT(*) FROM stock_moves WHERE move_type='{mt}'"), 0, mt)
            self.assertEqual(n("SELECT COUNT(*) FROM stocktakes WHERE status='Open'"), 1)
            self.assertGreater(n('SELECT COUNT(*) FROM expenses WHERE reversal_of IS NOT NULL'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM price_changes'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM serials'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM products p JOIN product_stock s ON s.product_id=p.id '
                                 'WHERE p.min_stock>0 AND s.stock<=p.min_stock'), 0)
            self.assertEqual(n('SELECT COUNT(*) FROM product_stock WHERE stock<0'), 0)
            # projects, proposals in every status (with the reason of each rejection), orders, sales and issues
            for st in ('Draft', 'Pending Approval', 'Approved', 'Accepted', 'Rejected', 'Cancelled'):
                self.assertGreater(n(f"SELECT COUNT(*) FROM proposals WHERE status='{st}'"), 0, st)
            self.assertEqual(n("SELECT COUNT(*) FROM proposals WHERE status IN ('Rejected','Cancelled') AND reason=''"), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM proposals WHERE order_id IS NOT NULL'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM orders WHERE project_id IS NOT NULL'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM orders WHERE project_id IS NULL'), 1)
            self.assertGreater(n('SELECT COUNT(*) FROM sales WHERE order_id IS NOT NULL'), 1)
            self.assertGreater(n('SELECT COUNT(*) FROM sale_services'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM stock_issue_items WHERE returned_qty>0'), 0)
            self.assertGreater(n('SELECT COUNT(*) FROM proposal_log'), 10)
            # history is spread over the days, not stamped with the time of loading
            self.assertGreater(n('SELECT COUNT(DISTINCT date(at)) FROM stock_moves'), 25)
            # stock on the books = what is left in the FIFO batches
            self.assertEqual(n('SELECT COUNT(*) FROM product_stock s WHERE ABS(s.stock - (SELECT COALESCE(SUM(remaining),0) '
                               'FROM stock_batches b WHERE b.product_id=s.product_id AND b.branch_id=s.branch_id))>0.001'), 0)
            con.close()
        con = self.biz(self.ids[0])  # supermarket: expiry dates
        self.assertGreater(self.count(con, "SELECT COUNT(*) FROM stock_moves WHERE move_type='expired'"), 0)
        self.assertGreater(self.count(con, 'SELECT COUNT(*) FROM stock_batches WHERE expiry IS NOT NULL '
                                           'AND remaining>0'), 0)
        con.close()

    def test_real_shop_untouched(self):
        con = core.connect(self.shop)
        self.assertEqual(self.count(con, 'SELECT COUNT(*) FROM sales'), 0)
        self.assertEqual(self.count(con, 'SELECT COUNT(*) FROM products'), 0)
        con.close()

    def test_pages_open(self):
        c = self.app.test_client()
        self.login(c, 'selam.admin')
        pages = ['/', '/sales/', '/sales/pos', '/products/', '/inventory/', '/inventory/movements', '/inventory/batches',
                 '/inventory/transfers', '/purchases/', '/expenses/', '/customers', '/suppliers', '/reports/',
                 '/reports/daily', '/admin/users', '/admin/branches', '/admin/audit', '/projects', '/proposals', '/orders']
        pages += [f'/reports/?r={k}' for _c, _i, _t, _h, items in reports.CATEGORIES for k, _t2, _f in items]
        for url in pages:
            self.assertEqual(c.get(url).status_code, 200, url)
        con = self.biz(self.ids[0])
        for sql, url in (('SELECT id FROM projects', '/projects/{}'), ('SELECT id FROM proposals', '/proposals/{}'),
                         ('SELECT id FROM orders', '/orders/{}'), ('SELECT id FROM stock_issues', '/orders/issues/{}'),
                         ('SELECT id FROM proposals', '/proposals/{}/pdf')):
            for (rid,) in con.execute(sql).fetchall():
                self.assertEqual(c.get(url.format(rid)).status_code, 200, url.format(rid))
        con.close()
        for user in ('abay.cashier', 'tena.pharma', 'selam.viewer', 'abay.account'):
            c = self.app.test_client()
            self.login(c, user)
            self.assertEqual(c.get('/').status_code, 200, user)

    def test_zz_reset_and_remove(self):
        app = create_app(os.path.join(tempfile.mkdtemp(), 'shop.db'), testing=True)
        demo.load(app, days=8, log=lambda *_: None)
        demo.load(app, days=8, log=lambda *_: None)  # reset: the same three businesses, fresh data
        p = core.connect(app.config['PLATFORM_DB'])
        self.assertEqual(len(demo.demo_businesses(p)), 3)
        self.assertEqual(p.execute('SELECT COUNT(*) FROM businesses').fetchone()[0], 4)
        demo.remove(app, log=lambda *_: None)
        self.assertEqual(len(demo.demo_businesses(p)), 0)
        self.assertIsNone(p.execute("SELECT 1 FROM logins WHERE username='selam.admin'").fetchone())
        self.assertIsNotNone(p.execute("SELECT 1 FROM businesses WHERE id=1").fetchone())
        p.close()


if __name__ == '__main__':
    unittest.main()
