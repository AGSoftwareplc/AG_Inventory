"""English / Amharic (i18n.py, lang/am.txt, templates/_help_am.html) and the password eye."""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
import i18n  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LangTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app(os.path.join(self.tmp, 'test.db'), testing=True)
        self.app.config['BACKUP_DIR'] = os.path.join(self.tmp, 'backups')
        self.c = self.app.test_client()

    def login(self):
        with self.c.session_transaction() as s:
            s['csrf'] = 'testtoken'
        r = self.c.post('/login', data={'username': 'admin', 'password': 'admin123', 'csrf_token': 'testtoken'})
        self.assertEqual(r.status_code, 302)

    def amharic(self):
        r = self.c.get('/lang?to=am&next=/login')
        self.assertEqual(r.status_code, 302)
        self.assertIn('lang=am', r.headers.get('Set-Cookie', ''))

    def test_english_is_the_default(self):
        html = self.c.get('/login').get_data(as_text=True)
        self.assertIn('<html lang="en">', html)
        self.assertIn('Log in</button>', html)
        self.assertIn('class="langpick"', html)

    def test_switch_to_amharic_and_back(self):
        self.amharic()
        html = self.c.get('/login').get_data(as_text=True)
        self.assertIn('<html lang="am">', html)
        self.assertIn('ግባ</button>', html)
        self.assertIn('<option value="am" selected>', html)
        self.c.get('/lang?to=en&next=/login')
        self.assertIn('Log in</button>', self.c.get('/login').get_data(as_text=True))

    def test_unknown_language_and_outside_next_are_ignored(self):
        r = self.c.get('/lang?to=xx&next=//evil.example')
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('lang=', r.headers.get('Set-Cookie', ''))
        self.assertTrue(r.headers['Location'].endswith('/login'))

    def test_pages_menu_flash_and_help_in_amharic(self):
        self.amharic()
        self.login()
        html = self.c.get('/').get_data(as_text=True)
        self.assertIn('ዳሽቦርድ', html)
        self.assertIn('የሽያጭ ታሪክ', html)              # menu label built in base.html
        self.assertIn("openHelp()", html)               # scripts are left alone
        src = re.search(r'data-src="([^"]+)"', html).group(1).replace('&amp;', '&')
        self.assertIn('lang=am', src)                   # the Help pop-up fetches the Amharic copy
        help_html = self.c.get(src).get_data(as_text=True)
        self.assertIn('data-title="መጀመሪያ"', help_html)
        self.assertNotIn('data-title="Getting started"', help_html)
        # a saved form still works and its message is translated
        with self.c.session_transaction() as s:
            s['csrf'] = 'testtoken'
        r = self.c.post('/products/categories', data={'name': 'Drinks', 'csrf_token': 'testtoken'},
                        follow_redirects=True)
        self.assertIn('ምድቡ ተቀምጧል።', r.get_data(as_text=True))
        self.assertIn('ሚዛን ስማርት ቢዝነስ፡ የተጠቃሚ መመሪያ', self.c.get('/manual').get_data(as_text=True))

    def test_option_without_value_keeps_sending_english(self):
        self.amharic()
        self.login()
        html = self.c.get('/expenses/').get_data(as_text=True)
        self.assertIn('<option value="Cash">ጥሬ ገንዘብ</option>', html)

    def test_password_boxes_get_the_eye(self):
        js = open(os.path.join(ROOT, 'static', 'forms.js'), encoding='utf-8').read()
        self.assertIn("input[type=password]", js)
        self.assertIn('pweye', js)
        self.login()
        self.assertIn('forms.js', self.c.get('/password').get_data(as_text=True))

    def test_translation_file(self):
        exact, patterns = i18n.table('am')
        self.assertGreater(len(exact), 1000)
        path = os.path.join(ROOT, 'lang', 'am.txt')
        for n, line in enumerate(open(path, encoding='utf-8-sig'), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            sep = ' == ' if ' == ' in line else ' = '
            self.assertIn(sep, line, f'am.txt line {n} has no " = "')
            en, am = line.split(sep, 1)
            self.assertEqual(en.count('{}'), am.count('{}'), f'am.txt line {n}: {{}} count differs')
            self.assertTrue(re.search('[ሀ-፿]', am) or not re.search('[A-Za-z]', am),
                            f'am.txt line {n} has no Amharic')
        self.assertEqual(i18n.text('⚠ 3 products at or below minimum stock.', 'am'),
                         '⚠ 3 ምርቶች በዝቅተኛው የክምችት መጠን ወይም ከዚያ በታች ናቸው።')
        self.assertEqual(i18n.text('Sales history · Mizan Smart Business', 'am'), 'የሽያጭ ታሪክ · ሚዛን ስማርት ቢዝነስ')
        self.assertEqual(i18n.text('Total:', 'am'), 'ጠቅላላ:')

    def test_help_copy_has_every_topic(self):
        en = open(os.path.join(ROOT, 'templates', '_help.html'), encoding='utf-8').read()
        am = open(os.path.join(ROOT, 'templates', '_help_am.html'), encoding='utf-8').read()
        ids = lambda s: re.findall(r'<section id="(help-[a-z]+)"', s)  # noqa: E731
        self.assertEqual(ids(en), ids(am))

    def test_help_shows_no_logins_or_super_admin(self):
        import core, demo
        for name in ('_help.html', '_help_am.html'):
            text = open(os.path.join(ROOT, 'templates', name), encoding='utf-8').read()
            secrets = [u[3] for u in core.STARTER_USERS] + [core.DEFAULT_PASSWORD, demo.PASSWORD]
            for s in secrets + ['Super Admin', 'ሱፐር አስተዳዳሪ', '<code>admin</code>', 'selam.admin']:
                self.assertNotIn(s, text, f'{name} shows {s}')

    def test_database_text_stays_as_typed(self):
        # a user whose full name and role happen to be words in lang/am.txt
        self.amharic()
        self.login()
        html = self.c.get('/admin/users').get_data(as_text=True)
        self.assertNotIn('', html)
        self.assertIn('>Store keeper<', html.replace('\n', ''))  # full name from the database
        self.assertIn('ተጠቃሚዎች', html)                       # template text is still translated
        html = self.c.get('/').get_data(as_text=True)
        self.assertIn('My Shop', html)                            # business name
        self.assertIn('Main branch', html)                        # branch name
        self.assertNotIn('', self.c.get('/admin/settings').get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
