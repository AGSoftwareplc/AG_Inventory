"""PostgreSQL support (pgdb.py). The SQL translation checks always run; with AGINV_DATABASE_URL set, the
whole test suite runs on PostgreSQL and the move from SQLite files is tested too."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pgdb  # noqa: E402


def tr(sql, params=True):
    return pgdb.translate(sql, 'shop', params)


class TranslateTest(unittest.TestCase):
    def test_placeholders_and_literals(self):
        sql, _ = tr("SELECT * FROM t WHERE a=? AND b='?%' AND c LIKE ?")
        self.assertEqual(sql, "SELECT * FROM t WHERE a=%s AND b='?%%' AND c ILIKE %s")
        self.assertEqual(tr("SELECT '50%'", False)[0], "SELECT '50%'")

    def test_sqlite_functions(self):
        self.assertIn('GREATEST(a,b)', tr('SELECT max(a,b), MAX(c) FROM t')[0])
        self.assertIn('MAX(c)', tr('SELECT max(a,b), MAX(c) FROM t')[0])
        self.assertIn("string_agg(CAST(serial AS TEXT),  ', ')", tr("SELECT group_concat(serial, ', ') FROM s")[0])
        self.assertIn('left(CAST(m.at AS TEXT), 10)', tr('SELECT date(m.at) FROM m')[0])
        self.assertIn("mz_date(CAST(sa.date AS TEXT)", tr("SELECT date(sa.date, '+' || n || ' months')")[0])
        self.assertIn("mz_datetime(CAST('now' AS TEXT)", tr("SELECT datetime('now','localtime')", False)[0])
        self.assertIn('COALESCE(a,0)', tr('SELECT ifnull(a,0)')[0])
        self.assertEqual(tr('SELECT s.date, x.max FROM s')[0], 'SELECT s.date, x.max FROM s')

    def test_insert_or_ignore_and_schema(self):
        sql, suffix = tr('INSERT OR IGNORE INTO logins(username, business_id) VALUES (?, ?)')
        self.assertTrue(sql.startswith('INSERT INTO logins'))
        self.assertEqual(suffix, ' ON CONFLICT DO NOTHING')
        self.assertEqual(tr('INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)')[1][0], 'REPLACE')
        ddl, _ = tr('CREATE TABLE IF NOT EXISTS x (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE COLLATE NOCASE, '
                    'qty REAL NOT NULL DEFAULT 0, p INTEGER REFERENCES products(id))', False)
        self.assertIn('id BIGSERIAL PRIMARY KEY', ddl)
        self.assertIn('code CITEXT NOT NULL UNIQUE', ddl)
        self.assertIn('qty DOUBLE PRECISION', ddl)
        self.assertIn('REFERENCES products(id) DEFERRABLE', ddl)
        self.assertIn('FROM "shop".products', tr('SELECT * FROM main.products', False)[0])

    def test_schema_names(self):
        self.assertEqual(pgdb.schema_for('pg:biz_2'), 'biz_2')
        a = pgdb.schema_for(os.path.join('one', 'shop.db'))
        self.assertNotEqual(a, pgdb.schema_for(os.path.join('two', 'shop.db')))
        self.assertTrue(a.endswith('_shop'))
        with self.assertRaises(ValueError):
            pgdb.schema_for('pg:bad name')


@unittest.skipUnless(pgdb.enabled(), 'set AGINV_DATABASE_URL to test with PostgreSQL')
class MoveTest(unittest.TestCase):
    def test_move_sqlite_install_to_postgres(self):
        tmp = tempfile.mkdtemp()
        env = dict(os.environ)
        env.pop('AGINV_DATABASE_URL')
        make = ("import sys; sys.path.insert(0, sys.argv[1]); from app import create_app; import demo; "
                "demo.load(create_app(sys.argv[2], testing=True), days=5, log=lambda *a: None)")
        subprocess.run([sys.executable, '-c', make, ROOT, os.path.join(tmp, 'shop.db')], env=env, check=True)
        script = os.path.join(ROOT, 'move_to_postgres.py')
        r = subprocess.run([sys.executable, script, tmp, '--force'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        src = sqlite3.connect(os.path.join(tmp, 'biz-3.db'))
        want = src.execute('SELECT COUNT(*), SUM(total) FROM sales').fetchone()
        src.close()
        import core
        con = core.connect('pg:biz_3')
        self.assertEqual(tuple(con.execute('SELECT COUNT(*), SUM(total) FROM sales').fetchone()), want)
        con.close()
        p = core.connect('pg:platform')
        self.assertEqual(p.execute('SELECT db_file FROM businesses WHERE id=3').fetchone()[0], 'pg:biz_3')
        p.close()
        r = subprocess.run([sys.executable, script, tmp], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)  # already there: refused without --force


if __name__ == '__main__':
    unittest.main()
