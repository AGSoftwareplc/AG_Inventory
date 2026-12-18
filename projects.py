"""Projects, proposals (quotations, with PDF) and orders (SRS v1.3). The rules are in rules_orders.py."""
from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for

import core
from core import RuleError, branch_id, can, claim_once, fail, get_db, parse_money, parse_qty, requires, today, tx
import rules_orders as ro

bp = Blueprint('projects', __name__)


@bp.before_request
def addon_needed():
    """Projects, proposals and orders are a paid add-on, turned on per business in Mizan Platform."""
    if g.get('user') and not core.addon('projects'):
        return render_template('error.html', title='Projects & orders add-on',
                               msg='Projects, proposals and orders are an add-on that is not turned on for this '
                                   'business. Please contact AG Software PLC to add it to your subscription.'), 403
ANY = ('projects', 'proposals', 'proposal_approve', 'orders')


def _customers():
    return get_db().execute('SELECT id, name, phone FROM customers ORDER BY name').fetchall()


def _open_projects(keep=None):
    return get_db().execute("SELECT id, ref_no, name, customer_id FROM projects WHERE branch_id=? AND "
                            "(status IN ('Active', 'On hold') OR id=?) ORDER BY name", (branch_id(), keep or 0)).fetchall()


def _products():
    return get_db().execute('SELECT id, code, name, unit, price, avg_cost, stock, serial_tracked FROM pv WHERE active=1 '
                            'ORDER BY name').fetchall()


def _form_lines():
    """Proposal / order lines from the form (parallel lists kind, pid, desc, unit, qty, cost, price)."""
    f = request.form
    n = len(f.getlist('qty'))
    cols = {k: f.getlist(k) + [''] * n for k in ('kind', 'pid', 'desc', 'unit', 'qty', 'cost', 'price')}
    out = []
    for i in range(n):
        row = {k: cols[k][i].strip() for k in cols}
        if not (row['pid'] or row['desc'] or row['qty']):
            continue  # an empty row
        row['unit'] = core.unit_value(row['unit'])
        core.remember_unit(get_db(), row['unit'])
        out.append({'kind': row['kind'], 'product_id': int(row['pid']) if row['pid'].isdigit() else None,
                    'description': row['desc'], 'unit': row['unit'],
                    'qty': parse_qty(row['qty'], 'Quantity'), 'cost': parse_money(row['cost'], 'Cost'),
                    'price': parse_money(row['price'], 'Selling price')})
    return out


def _typed_lines():
    """The lines as typed, to show them again after an error."""
    f = request.form
    n = len(f.getlist('qty'))
    cols = [f.getlist(k) + [''] * n for k in ('kind', 'pid', 'desc', 'unit', 'qty', 'cost', 'price')]
    return [list(r) for r in zip(*cols) if any(x.strip() for x in r[1:])]


def _money_in(c):
    return core.money_input(c)


# ---------------------------------------------------------------- projects
@bp.route('/projects')
@requires(*ANY)
def projects():
    status, q = request.args.get('status', ''), request.args.get('q', '').strip()
    sql = ('SELECT p.*, c.name AS customer, (SELECT COUNT(*) FROM proposals x WHERE x.project_id=p.id) AS n_prop, '
           "(SELECT COUNT(*) FROM orders o WHERE o.project_id=p.id AND o.status<>'Cancelled') AS n_ord "
           'FROM projects p LEFT JOIN customers c ON c.id=p.customer_id WHERE p.branch_id=?')
    args = [branch_id()]
    if status:
        sql += ' AND p.status=?'
        args.append(status)
    if q:
        sql += ' AND (p.name LIKE ? OR p.ref_no LIKE ? OR c.name LIKE ? OR p.site LIKE ?)'
        args += [f'%{q}%'] * 4
    rows = get_db().execute(sql + ' ORDER BY p.id DESC LIMIT 1000', args).fetchall()
    return render_template('projects/projects.html', rows=rows, status=status, q=q, statuses=ro.PROJECT_STATUSES)


@bp.route('/projects/new', methods=['GET', 'POST'])
@bp.route('/projects/<int:prj_id>/edit', methods=['GET', 'POST'])
@requires('projects')
def project_edit(prj_id=None):
    db = get_db()
    p = db.execute('SELECT * FROM projects WHERE id=?', (prj_id,)).fetchone() if prj_id else None
    if prj_id and not p:
        return fail('Project not found.', 'projects.projects')
    f = request.form
    if request.method == 'POST':
        try:
            with tx() as db:
                prj_id = ro.save_project(db, prj_id, f.get('name'), f.get('customer_id', type=int), f.get('site'),
                                         f.get('description'), f.get('status') or 'Active', f.get('start_date'),
                                         f.get('end_date'), g.user['id'])
            flash('Project saved.', 'ok')
            return redirect(url_for('projects.project', prj_id=prj_id))
        except RuleError as e:
            flash(str(e), 'error')
    return render_template('projects/project_edit.html', p=p, f=f if request.method == 'POST' else None,
                           customers=_customers(), statuses=ro.PROJECT_STATUSES, today=today())


@bp.route('/projects/<int:prj_id>')
@requires(*ANY)
def project(prj_id):
    db = get_db()
    p = db.execute('SELECT p.*, c.name AS customer, c.phone, u.username FROM projects p LEFT JOIN customers c '
                   'ON c.id=p.customer_id LEFT JOIN users u ON u.id=p.user_id WHERE p.id=?', (prj_id,)).fetchone()
    if not p:
        return fail('Project not found.', 'projects.projects')
    props = db.execute('SELECT x.*, c.name AS customer, (SELECT COALESCE(SUM(qty*price),0) FROM proposal_items i '
                       'WHERE i.proposal_id=x.id) AS total FROM proposals x LEFT JOIN customers c ON c.id=x.customer_id '
                       'WHERE x.project_id=? ORDER BY x.id DESC', (prj_id,)).fetchall()
    orders = [dict(o, shown=ro.state(db, o)) for o in db.execute(
        'SELECT o.*, (SELECT COALESCE(SUM(qty*price),0) FROM order_items i WHERE i.order_id=o.id) AS total '
        'FROM orders o WHERE o.project_id=? ORDER BY o.id DESC', (prj_id,)).fetchall()]
    sales = db.execute("SELECT s.*, o.ref_no AS order_no FROM sales s JOIN orders o ON o.id=s.order_id "
                       "WHERE o.project_id=? ORDER BY s.id DESC", (prj_id,)).fetchall()
    issues = db.execute('SELECT ii.*, i.ref_no, i.date, i.id AS issue_id, p.name, p.unit, o.ref_no AS order_no '
                        'FROM stock_issue_items ii JOIN stock_issues i ON i.id=ii.issue_id JOIN products p '
                        'ON p.id=ii.product_id LEFT JOIN orders o ON o.id=i.order_id WHERE i.project_id=? '
                        'ORDER BY ii.id DESC', (prj_id,)).fetchall()
    return render_template('projects/project.html', p=p, props=props, orders=orders, sales=sales, issues=issues,
                           sm=ro.project_summary(db, prj_id))


# ---------------------------------------------------------------- proposals
@bp.route('/proposals')
@requires(*ANY)
def proposals():
    status, q = request.args.get('status', ''), request.args.get('q', '').strip()
    sql = ('SELECT x.*, c.name AS customer, pj.name AS project, (SELECT COALESCE(SUM(qty*price),0) FROM proposal_items i '
           'WHERE i.proposal_id=x.id) AS total, o.ref_no AS order_no FROM proposals x LEFT JOIN customers c '
           'ON c.id=x.customer_id LEFT JOIN projects pj ON pj.id=x.project_id LEFT JOIN orders o ON o.id=x.order_id '
           'WHERE x.branch_id=?')
    args = [branch_id()]
    if status == 'expired':
        sql += " AND x.status IN ('Draft', 'Pending Approval', 'Approved') AND x.valid_until<?"
        args.append(today())
    elif status:
        sql += ' AND x.status=?'
        args.append(status)
    if q:
        sql += ' AND (x.ref_no LIKE ? OR x.title LIKE ? OR c.name LIKE ? OR pj.name LIKE ?)'
        args += [f'%{q}%'] * 4
    rows = get_db().execute(sql + ' ORDER BY x.id DESC LIMIT 1000', args).fetchall()
    return render_template('projects/proposals.html', rows=rows, status=status, q=q, statuses=ro.STATUSES,
                           today=today())


@bp.route('/proposals/new', methods=['GET', 'POST'])
@bp.route('/proposals/<int:prop_id>/edit', methods=['GET', 'POST'])
@requires('proposals')
def proposal_edit(prop_id=None):
    db = get_db()
    p = db.execute('SELECT * FROM proposals WHERE id=?', (prop_id,)).fetchone() if prop_id else None
    if prop_id and (not p or p['status'] != 'Draft'):
        return fail('Only a draft proposal can be changed.', 'projects.proposals')
    f = request.form
    lines = []
    if request.method == 'POST':
        try:
            with tx() as db:
                claim_once(db)
                prop_id = ro.save_proposal(db, prop_id, f.get('customer_id', type=int), f.get('project_id', type=int),
                                           f.get('title'), f.get('date'), f.get('valid_until'), f.get('terms'),
                                           f.get('notes'), _form_lines(), g.user['id'])
            if f.get('submit'):
                with tx() as db:
                    ro.set_status(db, prop_id, 'Pending Approval', '', g.user['id'], can)
                flash('Proposal saved and sent for approval.', 'ok')
            else:
                flash('Proposal saved as a draft.', 'ok')
            return redirect(url_for('projects.proposal', prop_id=prop_id))
        except RuleError as e:
            flash(str(e), 'error')
            lines = _typed_lines()
    elif p:
        lines = [[i['kind'], str(i['product_id'] or ''), i['description'], i['unit'], core.fmt_qty(i['qty']).replace(',', ''),
                  _money_in(i['unit_cost']), _money_in(i['price'])]
                 for i in db.execute('SELECT * FROM proposal_items WHERE proposal_id=? ORDER BY id', (prop_id,))]
    t = today()
    defaults = {'customer_id': request.args.get('customer', type=int), 'project_id': request.args.get('project', type=int),
                'date': t, 'valid_until': ro.default_valid_until(t), 'terms': core.setting('proposal_terms')}
    if defaults['project_id'] and not defaults['customer_id']:
        pj = db.execute('SELECT customer_id FROM projects WHERE id=?', (defaults['project_id'],)).fetchone()
        defaults['customer_id'] = pj['customer_id'] if pj else None
    return render_template('projects/proposal_edit.html', p=p, f=f if request.method == 'POST' else None, lines=lines,
                           customers=_customers(), projects=_open_projects(p['project_id'] if p else None),
                           products=_products(), d=defaults)


def _proposal(prop_id):
    db = get_db()
    p = db.execute('SELECT x.*, c.name AS customer, c.phone AS cphone, c.address AS caddress, pj.name AS project, '
                   'pj.ref_no AS project_no, pj.site, u.full_name AS preparer, o.ref_no AS order_no FROM proposals x '
                   'LEFT JOIN customers c ON c.id=x.customer_id LEFT JOIN projects pj ON pj.id=x.project_id '
                   'LEFT JOIN users u ON u.id=x.user_id LEFT JOIN orders o ON o.id=x.order_id WHERE x.id=?',
                   (prop_id,)).fetchone()
    items = db.execute('SELECT i.*, p.code, COALESCE(ps.stock, 0) AS stock FROM proposal_items i LEFT JOIN products p '
                       'ON p.id=i.product_id LEFT JOIN product_stock ps ON ps.product_id=i.product_id AND ps.branch_id=? '
                       'WHERE i.proposal_id=? ORDER BY i.kind, i.id', (p['branch_id'] if p else 1, prop_id)).fetchall()
    return p, items


@bp.route('/proposals/<int:prop_id>')
@requires(*ANY)
def proposal(prop_id):
    p, items = _proposal(prop_id)
    if not p:
        return fail('Proposal not found.', 'projects.proposals')
    log = get_db().execute('SELECT l.*, u.full_name, u.username FROM proposal_log l LEFT JOIN users u ON u.id=l.user_id '
                           'WHERE proposal_id=? ORDER BY l.id', (prop_id,)).fetchall()
    steps = [(to, label, needs) for to, (label, perm, needs) in ro.TRANSITIONS.get(p['status'], {}).items()
             if can(perm) and not (to == 'Cancelled' and p['order_id'])]
    return render_template('projects/proposal.html', p=p, items=items, log=log, steps=steps,
                           t=ro.totals(items), margin=ro.margin, today=today())


@bp.route('/proposals/<int:prop_id>/status', methods=['POST'])
@requires('proposals', 'proposal_approve')
def proposal_status(prop_id):
    to = request.form.get('to', '')
    try:
        with tx() as db:
            claim_once(db)
            ro.set_status(db, prop_id, to, request.form.get('reason'), g.user['id'], can)
    except RuleError as e:
        return fail(e, 'projects.proposal', prop_id=prop_id)
    flash(f'Proposal is now {to}.', 'ok')
    return redirect(url_for('projects.proposal', prop_id=prop_id))


@bp.route('/proposals/<int:prop_id>/copy', methods=['POST'])
@requires('proposals')
def proposal_copy(prop_id):
    try:
        with tx() as db:
            claim_once(db)
            new = ro.copy_proposal(db, prop_id, g.user['id'], today())
    except RuleError as e:
        return fail(e, 'projects.proposal', prop_id=prop_id)
    flash('A new draft was made from this proposal. Change it and send it for approval.', 'ok')
    return redirect(url_for('projects.proposal', prop_id=new))


@bp.route('/proposals/<int:prop_id>/convert', methods=['POST'])
@requires('orders')
def proposal_convert(prop_id):
    try:
        with tx() as db:
            claim_once(db)
            oid, warns = ro.convert_proposal(db, prop_id, g.user['id'], today())
    except RuleError as e:
        return fail(e, 'projects.proposal', prop_id=prop_id)
    flash('Order created from the accepted proposal. No stock was deducted: stock leaves when you sell or issue it.',
          'ok')
    if warns:
        flash('Stock check: ' + ' '.join(warns), 'warn')
    return redirect(url_for('projects.order', oid=oid))


@bp.route('/proposals/<int:prop_id>/pdf')
@requires(*ANY)
def proposal_pdf(prop_id):
    p, items = _proposal(prop_id)
    if not p:
        return fail('Proposal not found.', 'projects.proposals')
    data = proposal_pdf_bytes(p, items)
    name = p['ref_no'].replace('/', '-') + '.pdf'
    disp = 'attachment' if request.args.get('download') else 'inline'
    return Response(data, mimetype='application/pdf', headers={'Content-Disposition': f'{disp}; filename="{name}"'})


def proposal_pdf_bytes(p, items):
    """The proposal as the customer sees it: prices only (no costs or margins)."""
    import pdfout
    from core import fmt_money, fmt_qty, setting
    cur = setting('currency')
    doc = pdfout.PDF(f"Proposal {p['ref_no']}")
    L, R = 42, doc.W - 42
    grey, dark, blue = (0.42, 0.45, 0.5), (0.1, 0.12, 0.16), (0.12, 0.3, 0.62)
    y = 42
    logo = core.logo_path()
    lw = 0
    if logo:
        with open(logo, 'rb') as fh:
            lw = doc.image(fh.read(), L, y, 110, 56)
    x0 = L + (lw + 12 if lw else 0)
    doc.text(x0, y + 14, setting('shop_name'), 15, True, color=dark)
    yy = y + 28
    for line in [setting('shop_address'), ' · '.join(v for v in (setting('shop_phone'), setting('shop_email')) if v),
                 ('TIN: ' + setting('shop_tin')) if setting('shop_tin') else '']:
        if line:
            doc.text(x0, yy, line, 9, color=grey)
            yy += 12
    status_word = {'Approved': '', 'Accepted': 'ACCEPTED'}.get(p['status'], p['status'].upper())
    doc.text(R, y + 14, 'PROPOSAL / QUOTATION', 14, True, 'right', blue)
    doc.text(R, y + 30, p['ref_no'], 10, True, 'right', dark)
    if status_word:
        doc.text(R, y + 44, status_word, 9, True, 'right', (0.7, 0.2, 0.15) if p['status'] in
                 ('Draft', 'Pending Approval', 'Rejected', 'Cancelled') else (0.1, 0.45, 0.25))
    y = max(yy, y + 60) + 10
    doc.line(L, y, R, y, 1, (0.12, 0.3, 0.62))
    y += 18
    # customer and proposal details, two columns
    left = [('To', p['customer'] or ''), ('Phone', p['cphone'] or ''), ('Address', p['caddress'] or '')]
    right = [('Date', p['date']), ('Valid until', p['valid_until']), ('Project', p['project'] or ''),
             ('Site', p['site'] or '')]
    ly = ry = y
    for k, v in left:
        if v:
            doc.text(L, ly, k, 8, color=grey)
            for t in pdfout.wrap(v, 10, 230, bold=(k == 'To')):
                doc.text(L + 52, ly, t, 10, k == 'To', color=dark)
                ly += 13
    for k, v in right:
        if v:
            doc.text(R - 230, ry, k, 8, color=grey)
            for t in pdfout.wrap(v, 10, 160):
                doc.text(R - 160, ry, t, 10, color=dark)
                ry += 13
    y = max(ly, ry) + 8
    for t in pdfout.wrap(p['title'], 12, R - L, True):
        doc.text(L, y, t, 12, True, color=dark)
        y += 15
    y += 6
    cols = [(L + 4, 'No.', 'left'), (L + 28, 'Description', 'left'), (R - 190, 'Qty', 'right'),
            (R - 150, 'Unit', 'left'), (R - 72, 'Unit price', 'right'), (R - 4, 'Amount', 'right')]

    def head(y):
        doc.rect(L, y, R - L, 18, (0.92, 0.94, 0.98))
        for x, label, al in cols:
            doc.text(x, y + 12.5, label, 8.5, True, al, dark)
        return y + 18

    def room(y, need):
        if y + need > doc.H - 60:
            doc.add_page()
            doc.text(R, 30, f"{p['ref_no']} (continued)", 8, align='right', color=grey)
            return head(48)
        return y

    t = ro.totals(items)
    n = 0
    for kind, label, short, sub in (('item', 'Equipment and materials', 'equipment and materials', t['items_price']),
                                    ('service', 'Installation, maintenance and other services', 'services',
                                     t['services_price'])):
        rows = [i for i in items if i['kind'] == kind]
        if not rows:
            continue
        y = room(y, 60)
        doc.text(L, y + 12, label, 10, True, color=blue)
        y = head(y + 18)
        for i in rows:
            n += 1
            desc = pdfout.wrap(i['description'], 9, R - 200 - (L + 28))
            h = 6 + 12 * len(desc)
            y = room(y, h)
            doc.text(cols[0][0], y + 12, str(n), 9, color=dark)
            for k, line in enumerate(desc):
                doc.text(cols[1][0], y + 12 + 12 * k, line, 9, color=dark)
            doc.text(cols[2][0], y + 12, fmt_qty(i['qty']), 9, align='right', color=dark)
            doc.text(cols[3][0], y + 12, i['unit'] or '', 9, color=dark)
            doc.text(cols[4][0], y + 12, fmt_money(i['price']), 9, align='right', color=dark)
            doc.text(cols[5][0], y + 12, fmt_money(core.rnd(i['qty'] * i['price'])), 9, align='right', color=dark)
            y += h
            doc.line(L, y, R, y, 0.4, (0.85, 0.86, 0.88))
        doc.text(R - 90, y + 13, f'Subtotal: {short}', 9, align='right', color=grey)
        doc.text(R - 4, y + 13, fmt_money(sub), 9, True, 'right', dark)
        y += 24
    y = room(y, 40)
    doc.rect(R - 250, y, 250, 24, (0.12, 0.3, 0.62))
    doc.text(R - 240, y + 16, f'TOTAL ({cur})', 11, True, color=(1, 1, 1))
    doc.text(R - 8, y + 16, fmt_money(t['total']), 12, True, 'right', (1, 1, 1))
    y += 40
    if p['terms']:
        lines = pdfout.wrap(p['terms'], 9, R - L)
        y = room(y, 20 + 12 * min(len(lines), 4))
        doc.text(L, y, 'Terms and conditions', 10, True, color=dark)
        y += 14
        for line in lines:
            y = room(y, 12)
            doc.text(L, y, line, 9, color=dark)
            y += 12
    y = room(y + 16, 50)
    doc.text(L, y, f"Prepared by: {p['preparer'] or ''}", 9, color=dark)
    doc.text(R - 220, y, 'Customer acceptance (name, signature, date):', 9, color=dark)
    doc.line(R - 220, y + 32, R, y + 32, 0.6, (0.4, 0.4, 0.4))
    for k in range(len(doc.pages)):
        doc.cur = doc.pages[k]
        doc.text(doc.W / 2, doc.H - 24, f"{setting('shop_name')} · {p['ref_no']} · page {k + 1} of {len(doc.pages)}",
                 7.5, align='center', color=grey)
    return doc.output()


# ---------------------------------------------------------------- orders
@bp.route('/orders')
@requires(*ANY)
def orders():
    status, q = request.args.get('status', ''), request.args.get('q', '').strip()
    kind = request.args.get('kind', '')
    sql = ('SELECT o.*, c.name AS customer, pj.name AS project, x.ref_no AS proposal_no, (SELECT COALESCE(SUM(qty*price),0) '
           'FROM order_items i WHERE i.order_id=o.id) AS total FROM orders o LEFT JOIN customers c ON c.id=o.customer_id '
           'LEFT JOIN projects pj ON pj.id=o.project_id LEFT JOIN proposals x ON x.id=o.proposal_id WHERE o.branch_id=?')
    args = [branch_id()]
    if kind == 'project':
        sql += ' AND o.project_id IS NOT NULL'
    elif kind == 'standalone':
        sql += ' AND o.project_id IS NULL'
    if q:
        sql += ' AND (o.ref_no LIKE ? OR o.title LIKE ? OR c.name LIKE ? OR pj.name LIKE ?)'
        args += [f'%{q}%'] * 4
    db = get_db()
    rows = [dict(o, shown=ro.state(db, o)) for o in db.execute(sql + ' ORDER BY o.id DESC LIMIT 1000', args)]
    if status:
        rows = [r for r in rows if r['shown'] == status]
    return render_template('projects/orders.html', rows=rows, status=status, q=q, kind=kind)


@bp.route('/orders/new', methods=['GET', 'POST'])
@bp.route('/orders/<int:oid>/edit', methods=['GET', 'POST'])
@requires('orders')
def order_edit(oid=None):
    db = get_db()
    o = db.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone() if oid else None
    if oid and (not o or o['status'] != 'Open' or o['proposal_id'] or ro.delivered_any(db, oid)):
        return fail('This order cannot be changed any more.', 'projects.orders')
    f = request.form
    lines = []
    if request.method == 'POST':
        try:
            with tx() as db:
                claim_once(db)
                oid = ro.save_order(db, oid, f.get('customer_id', type=int), f.get('project_id', type=int),
                                    f.get('title'), f.get('date'), f.get('notes'), _form_lines(), g.user['id'])
                warns = ro.stock_warnings(db, oid)
            flash('Order saved. No stock was deducted: stock leaves when you sell or issue it.', 'ok')
            if warns:
                flash('Stock check: ' + ' '.join(warns), 'warn')
            return redirect(url_for('projects.order', oid=oid))
        except RuleError as e:
            flash(str(e), 'error')
            lines = _typed_lines()
    elif o:
        lines = [[i['kind'], str(i['product_id'] or ''), i['description'], i['unit'], core.fmt_qty(i['qty']).replace(',', ''),
                  _money_in(i['est_cost']), _money_in(i['price'])]
                 for i in db.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY id', (oid,))]
    d = {'customer_id': request.args.get('customer', type=int), 'project_id': request.args.get('project', type=int),
         'date': today()}
    if d['project_id'] and not d['customer_id']:
        pj = db.execute('SELECT customer_id FROM projects WHERE id=?', (d['project_id'],)).fetchone()
        d['customer_id'] = pj['customer_id'] if pj else None
    return render_template('projects/order_edit.html', o=o, f=f if request.method == 'POST' else None, lines=lines,
                           customers=_customers(), projects=_open_projects(o['project_id'] if o else None),
                           products=_products(), d=d)


@bp.route('/orders/<int:oid>')
@requires(*ANY)
def order(oid):
    db = get_db()
    o = db.execute('SELECT o.*, c.name AS customer, c.phone, pj.name AS project, pj.ref_no AS project_no, '
                   'x.ref_no AS proposal_no, u.username, b.name AS branch FROM orders o LEFT JOIN customers c '
                   'ON c.id=o.customer_id LEFT JOIN projects pj ON pj.id=o.project_id LEFT JOIN proposals x '
                   'ON x.id=o.proposal_id LEFT JOIN users u ON u.id=o.user_id LEFT JOIN branches b ON b.id=o.branch_id '
                   'WHERE o.id=?', (oid,)).fetchone()
    if not o:
        return fail('Order not found.', 'projects.orders')
    lines = ro.order_lines(db, oid)
    sales = db.execute('SELECT s.*, u.username FROM sales s LEFT JOIN users u ON u.id=s.user_id WHERE s.order_id=? '
                       'ORDER BY s.id', (oid,)).fetchall()
    issues = db.execute('SELECT ii.*, i.ref_no, i.date, i.id AS issue_id, p.name, p.unit, u.username FROM stock_issue_items ii '
                        'JOIN stock_issues i ON i.id=ii.issue_id JOIN products p ON p.id=ii.product_id LEFT JOIN users u '
                        'ON u.id=i.user_id WHERE i.order_id=? ORDER BY ii.id', (oid,)).fetchall()
    est = ro.totals([dict(l, unit_cost=l['est_cost']) for l in lines])
    actual_cost = sum(l['actual_cost'] for l in lines)
    revenue = sum(s['total'] - s['refunded'] for s in sales if s['status'] == 'Completed')
    serials = {}
    for l in lines:
        if l['kind'] == 'item' and l['serial_tracked']:
            serials[l['id']] = [r['serial'] for r in db.execute(
                "SELECT serial FROM serials WHERE product_id=? AND branch_id=? AND status='In stock' ORDER BY serial "
                'LIMIT 200', (l['product_id'], o['branch_id']))]
    return render_template('projects/order.html', o=o, lines=lines, sales=sales, issues=issues, est=est,
                           actual_cost=actual_cost, revenue=revenue, shown=ro.state(db, o, lines),
                           warns=ro.stock_warnings(db, oid), here=o['branch_id'] == branch_id(), serials=serials,
                           methods=core.payment_methods(), today=today(), allow_credit=can('credit'))


def _picks(prefix):
    f = request.form
    out = {}
    for k in f:
        if k.startswith(prefix) and k[len(prefix):].isdigit():
            v = f.get(k, '').strip()
            if v:
                out[int(k[len(prefix):])] = (parse_qty(v, 'Quantity', allow_zero=True), f.get('sn_' + k[len(prefix):], ''))
    return out


@bp.route('/orders/<int:oid>/sell', methods=['POST'])
@requires('pos')
def order_sell(oid):
    f = request.form
    try:
        picks = _picks('q_')
        tendered = parse_money(f.get('tendered'), 'Amount paid')
        with tx() as db:
            claim_once(db)
            sid = ro.sell_order(db, oid, picks, tendered, f.get('method') or 'Cash', f.get('reference', ''),
                                g.user['id'], today(), allow_credit=can('credit'))
    except RuleError as e:
        return fail(e, 'projects.order', oid=oid)
    flash('Sale recorded for this order. Stock was deducted (FIFO).', 'ok')
    return redirect(url_for('sales.receipt', sid=sid, new=1))


@bp.route('/orders/<int:oid>/issue', methods=['POST'])
@requires('orders')
def order_issue(oid):
    try:
        picks = _picks('i_')
        with tx() as db:
            claim_once(db)
            iid = ro.issue_order(db, oid, picks, request.form.get('notes'), g.user['id'], today())
    except RuleError as e:
        return fail(e, 'projects.order', oid=oid)
    flash('Stock issued to the order. It left stock at its FIFO cost.', 'ok')
    return redirect(url_for('projects.issue', iid=iid))


@bp.route('/orders/<int:oid>/end', methods=['POST'])
@requires('orders')
def order_end(oid):
    to = request.form.get('to', '')
    try:
        with tx() as db:
            claim_once(db)
            ro.end_order(db, oid, to, request.form.get('reason'), g.user['id'])
    except RuleError as e:
        return fail(e, 'projects.order', oid=oid)
    flash(f'Order {to.lower()}.', 'ok')
    return redirect(url_for('projects.order', oid=oid))


@bp.route('/orders/issues/<int:iid>')
@requires(*ANY)
def issue(iid):
    db = get_db()
    i = db.execute('SELECT i.*, o.ref_no AS order_no, pj.name AS project, u.full_name FROM stock_issues i '
                   'LEFT JOIN orders o ON o.id=i.order_id LEFT JOIN projects pj ON pj.id=i.project_id '
                   'LEFT JOIN users u ON u.id=i.user_id WHERE i.id=?', (iid,)).fetchone()
    if not i:
        return fail('Stock issue not found.', 'projects.orders')
    items = db.execute("SELECT ii.*, p.name, p.code, p.unit, p.serial_tracked, (SELECT group_concat(s.serial, ', ') FROM "
                       "serials s WHERE s.status='Issued' AND s.product_id=ii.product_id AND EXISTS (SELECT 1 FROM "
                       "serial_events e WHERE e.serial_id=s.id AND e.ref_type='issue' AND e.ref_id=ii.issue_id)) AS serials "
                       'FROM stock_issue_items ii JOIN products p ON p.id=ii.product_id WHERE ii.issue_id=? ORDER BY ii.id',
                       (iid,)).fetchall()
    return render_template('projects/issue.html', i=i, items=items)


@bp.route('/orders/issue-lines/<int:lid>/return', methods=['POST'])
@requires('orders')
def issue_return(lid):
    row = get_db().execute('SELECT issue_id FROM stock_issue_items WHERE id=?', (lid,)).fetchone()
    if not row:
        return fail('Issued line not found.', 'projects.orders')
    try:
        qty = parse_qty(request.form.get('qty'))
        with tx() as db:
            claim_once(db)
            ro.return_issue(db, lid, qty, request.form.get('reason'), g.user['id'], request.form.get('serials', ''))
    except RuleError as e:
        return fail(e, 'projects.issue', iid=row['issue_id'])
    flash('Items are back in stock.', 'ok')
    return redirect(url_for('projects.issue', iid=row['issue_id']))
