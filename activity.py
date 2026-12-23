"""How each business uses Mizan, as counts only, for the Business activity page of Mizan Platform.

It helps AG Software see who needs a call, training or a bigger plan. By design it never reads names of
customers, suppliers, products or users, nor prices or amounts: the Terms of Service and Privacy Policy
promise that. A business whose administrator has not agreed to the terms that describe these counts yet
shows only its last login.

The main use: find the businesses that do not use Mizan actively and send them a friendly reminder with the
next step (stage, reminder). A reminder is help with the service, so it must never contain an offer; an
administrator can switch reminders off in Admin > Subscription.
"""
from datetime import date, datetime, timedelta

import core
import saas

TERMS = '2026-12-23.2'   # the first Terms version that describes usage summaries (see core.LEGAL_VERSION)
START_DAYS = 3           # a new business gets this long to log in the first time
QUIET_DAYS = 7           # no login for this long: not active
FEATURE_DAYS = 90        # a feature counts as used when something was recorded in this many days
# feature -> SQL counting its records since a date (add-on features are only suggested, never "not used")
FEATURES = [
    ('Purchases', "SELECT COUNT(*) FROM purchases WHERE status<>'Cancelled' AND date >= ?"),
    ('Returns', 'SELECT COUNT(*) FROM returns WHERE date >= ?'),
    ('Transfers', "SELECT COUNT(*) FROM transfers WHERE status<>'Cancelled' AND date >= ?"),
    ('Stock counts', 'SELECT COUNT(*) FROM stocktakes WHERE date >= ?'),
    ('Expenses', 'SELECT COUNT(*) FROM expenses WHERE reversal_of IS NULL AND date >= ?'),
    ('Serial numbers', 'SELECT COUNT(*) FROM serials WHERE created_at >= ?'),
]
PROJECTS = ('Projects & orders', 'SELECT (SELECT COUNT(*) FROM projects WHERE created_at >= ?) + '
            '(SELECT COUNT(*) FROM proposals WHERE created_at >= ?) + (SELECT COUNT(*) FROM orders WHERE created_at >= ?)')
WORKING = ('Trial', 'Active', 'Due soon', 'Grace', 'Read-only', 'No end date')  # states in which people can log in


def _days_since(text, today):
    try:
        return max((today - datetime.strptime(text[:10], '%Y-%m-%d').date()).days, 0)
    except (TypeError, ValueError):
        return None


def summary(b, today=None):
    """The counts of one business."""
    from reports import ALL_TITLES
    t = today or date.today()
    out = {'agreed': False, 'last_login': '', 'quiet_days': None, 'logins': 0, 'sales': 0, 'sales_before': 0,
           'change': None, 'users': 0, 'branches': 0, 'products': 0, 'purchases_ever': 0, 'sales_ever': 0, 'used': [], 'unused': [],
           'reports': []}
    path = core.business_file(core.platform_path(), b)
    if not core.db_exists(path):
        return out
    con = core.connect(path)
    try:
        one = lambda sql, *a: con.execute(sql, a).fetchone()[0] or 0  # noqa: E731
        out['last_login'] = one("SELECT MAX(at) FROM audit_log WHERE action='login'") or ''
        out['quiet_days'] = _days_since(out['last_login'] or b['created_at'], t)
        out['agreed'] = bool(one('SELECT COUNT(*) FROM users WHERE active=1 AND role=? AND agreed_version >= ?',
                                 core.ADMIN, TERMS))
        if not out['agreed']:
            return out
        d30, d60 = (t - timedelta(days=29)).isoformat(), (t - timedelta(days=59)).isoformat()
        since = (t - timedelta(days=FEATURE_DAYS - 1)).isoformat()
        sales = "SELECT COUNT(*) FROM sales WHERE status<>'Cancelled' AND date >= ?"
        out.update(logins=one("SELECT COUNT(*) FROM audit_log WHERE action='login' AND at >= ?", d30),
                   sales=one(sales, d30), sales_before=one(sales + ' AND date < ?', d60, d30),
                   users=one('SELECT COUNT(*) FROM users WHERE active=1'),
                   branches=one('SELECT COUNT(*) FROM branches WHERE active=1'),
                   products=one('SELECT COUNT(*) FROM products WHERE active=1'),
                   sales_ever=one("SELECT COUNT(*) FROM sales WHERE status<>'Cancelled'"),
                   purchases_ever=one("SELECT COUNT(*) FROM purchases WHERE status<>'Cancelled'"))
        if out['sales_before']:
            out['change'] = round((out['sales'] - out['sales_before']) * 100 / out['sales_before'])
        for name, sql in FEATURES:
            n = one(sql, since)
            (out['used'].append((name, n)) if n else out['unused'].append(name))
        n = one(PROJECTS[1], since, since, since)
        if n:
            out['used'].append((PROJECTS[0], n))
        titles = dict(ALL_TITLES)
        for r in con.execute('SELECT report_key, SUM(uses) AS n FROM report_use GROUP BY report_key '
                             'HAVING SUM(uses) > 0 ORDER BY SUM(uses) DESC, report_key LIMIT 3'):
            out['reports'].append((titles.get(str(r['report_key']), str(r['report_key'])), r['n']))
    finally:
        con.close()
    return out


def stage(b, a):
    """Why a business is not active, which is also what its reminder is about; '' when it is active."""
    if b['state'] == 'Read-only':  # its subscription ended: a payment matter, not a reminder to use Mizan
        return ''
    if not a['last_login'] and not a['sales_ever']:
        return 'start' if (a['quiet_days'] or 0) >= START_DAYS else ''
    if a['agreed'] and not a['products']:
        return 'products'
    if a['agreed'] and not a['sales_ever']:
        return 'sales'
    if (a['quiet_days'] or 0) >= QUIET_DAYS or a['sales_before'] and not a['sales']:
        return 'back'
    return ''


# the next step of each stage, in the language of the reminder
STEPS = {
    'en': {'start': 'Your account is ready, but nobody has logged in yet. Log in once and add your first 5 products: it takes about 10 minutes.',
           'products': 'Your next step is to add your products. You can type them one by one, or bring them all from an Excel file.',
           'sales': 'Your products are in. Now record your next sale with Sell (POS): the stock goes down by itself and the receipt is ready to print.',
           'back': 'We have not seen new work from you for a while. Record today\'s sales, and your stock, credit and daily report are correct again.'},
    'am': {'start': 'መለያዎ ዝግጁ ነው፤ ነገር ግን እስካሁን ማንም አልገባም። አንድ ጊዜ ገብተው የመጀመሪያዎቹን 5 ምርቶች ያስገቡ፤ 10 ደቂቃ ያህል ይወስዳል።',
           'products': 'ቀጣዩ እርምጃ ምርቶችዎን ማስገባት ነው። አንድ በአንድ መጻፍ ወይም ሁሉንም ከExcel ፋይል ማስገባት ይችላሉ።',
           'sales': 'ምርቶችዎ ገብተዋል። አሁን ቀጣዩን ሽያጭ በሽያጭ (POS) ይመዝግቡ፤ ክምችቱ በራሱ ይቀንሳል፣ ደረሰኙም ለማተም ዝግጁ ይሆናል።',
           'back': 'ለተወሰነ ጊዜ አዲስ ሥራ አላየንም። የዛሬውን ሽያጭ ይመዝግቡ፤ ክምችትዎ፣ ዱቤዎ እና የቀን ሪፖርትዎ እንደገና ትክክል ይሆናሉ።'},
}


def reminder(b, why, lang, link, phone):
    """(subject, text) of the reminder: the next step, where to log in and how to get help. No offers."""
    name, step = b['contact'] or b['name'], STEPS[lang][why]
    if lang == 'am':
        return (f"{b['name']}፡ በሚዛን ቀጣዩ እርምጃዎ",
                f"ሰላም {name}፣\n\n{step}\n\nለመግባት፡ {link}\n" + (f'እርዳታ ይፈልጋሉ? ይደውሉልን፡ {phone}\n' if phone else '') +
                '\nAG Software PLC\nማስታወሻ እንዳይላክልዎ በአስተዳደር → የደንበኝነት ምዝገባ ውስጥ ማጥፋት ይችላሉ።')
    return (f"{b['name']}: your next step in Mizan",
            f"Hello {name},\n\n{step}\n\nLog in: {link}\n" + (f'Need help? Call us: {phone}\n' if phone else '') +
            '\nAG Software PLC\nYou can switch these reminders off in Admin, Subscription.')


def last_reminder(bid):
    return core.get_platform().execute("SELECT MAX(at) FROM platform_log WHERE action='reminder' AND business_id=?",
                                       (bid,)).fetchone()[0] or ''


def suggestions(b, a):
    """What to do for this business: ('help', text) is support, ('offer', text) is marketing (needs their consent)."""
    out = []
    why = stage(b, a)
    if why:
        out.append(('help', {
            'start': 'Never logged in. Help them start.', 'products': 'Has no products yet. Help them add products (Excel import).',
            'sales': 'Has products but never recorded a sale.',
            'back': f"No login for {a['quiet_days']} days." if a['quiet_days'] >= QUIET_DAYS else
                    'Logs in, but recorded no sale for 30 days.'}[why]))
    if not a['agreed']:
        return out
    if a['sales'] and a['sales_before'] >= 10 and a['sales'] * 2 <= a['sales_before']:
        out.append(('help', f"Call: sales recorded fell from {a['sales_before']} to {a['sales']}."))
    if a['sales_ever'] and not a['purchases_ever']:
        out.append(('help', 'Offer training: never recorded a purchase.'))
    for key, word in (('users', 'users'), ('branches', 'branches')):
        top = saas.limit(b, key)
        if top and a[key] >= top * 0.8 and a[key] > 1:
            out.append(('offer', f'Near its limit: {a[key]} of {top} {word}.'))
    if not b['addon_projects'] and any(n == 'Serial numbers' for n, _c in a['used']):
        out.append(('offer', 'May need Projects & orders: it sells serial-numbered items.'))
    return out


def rows(businesses, show=''):
    """The Business activity page: every business that can log in, the ones that are not active first."""
    out = []
    for b in businesses:
        if b['state'] not in WORKING:
            continue
        a = summary(b)
        tips, why = suggestions(b, a), stage(b, a)
        if (show == 'help' and not any(k == 'help' for k, _t in tips)
                or show == 'offer' and not (b['offers_ok'] and any(k == 'offer' for k, _t in tips))
                or show == 'inactive' and not why):
            continue
        out.append(dict(b, a=a, tips=tips, why=why, reminded=last_reminder(b['id'])))
    return sorted(out, key=lambda r: (not r['why'], not r['tips'], r['name'].lower()))
