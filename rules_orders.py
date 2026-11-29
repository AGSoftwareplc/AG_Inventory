"""Business rules for projects, proposals (quotations) and orders (SRS v1.3).

- A proposal is prepared with or without a project. Its status is managed inside the shop only:
  Draft -> Pending Approval -> Approved -> Accepted / Rejected, or Cancelled. The customer's answer
  comes by phone, e-mail, etc. and is recorded by an authorized user. Every change is logged.
- Only an Accepted proposal can become an order. Orders can also be made without a proposal or project.
- Nothing here takes stock out except a completed sale (rules.create_sale) or a stock issue for an order,
  both through rules.move_stock (FIFO batches, serial numbers).

All functions expect to run inside core.tx(). Money is in integer cents.
"""
from datetime import date as _date, timedelta

from core import RuleError, audit, branch_id, fmt_qty, next_no, rnd, setting
import rules
from rules import EPS, _q

STATUSES = ['Draft', 'Pending Approval', 'Approved', 'Accepted', 'Rejected', 'Cancelled']
# from status -> {to status: (button label, permission needed, reason required)}
TRANSITIONS = {
    'Draft': {'Pending Approval': ('Send for approval', 'proposals', False),
              'Cancelled': ('Cancel proposal', 'proposals', True)},
    'Pending Approval': {'Approved': ('Approve', 'proposal_approve', False),
                         'Rejected': ('Reject', 'proposal_approve', True),
                         'Draft': ('Send back for changes', 'proposals', False),
                         'Cancelled': ('Cancel proposal', 'proposals', True)},
    'Approved': {'Accepted': ('Customer accepted', 'proposal_approve', False),
                 'Rejected': ('Customer rejected', 'proposal_approve', True),
                 'Draft': ('Reopen for changes', 'proposal_approve', False),
                 'Cancelled': ('Cancel proposal', 'proposal_approve', True)},
    'Accepted': {'Cancelled': ('Cancel proposal', 'proposal_approve', True)},
    'Rejected': {},
    'Cancelled': {},
}
PROJECT_STATUSES = ['Active', 'On hold', 'Completed', 'Cancelled']


# ---------------------------------------------------------------- lines (shared by proposals and orders)
def check_lines(db, lines):
    """lines = [{'kind', 'product_id', 'description', 'unit', 'qty', 'cost', 'price'}] (money in cents).
    Item lines need a product (one line per product); service lines need a description."""
    out, seen = [], set()
    for l in lines:
        kind = 'service' if l.get('kind') == 'service' else 'item'
        qty = _q(l.get('qty') or 0)
        if qty <= EPS:
            raise RuleError('Every line needs a quantity greater than zero.')
        cost, price = int(l.get('cost') or 0), int(l.get('price') or 0)
        if cost < 0 or price < 0:
            raise RuleError('Costs and prices cannot be negative.')
        desc, unit = (l.get('description') or '').strip(), (l.get('unit') or '').strip()
        pid = None
        if kind == 'item':
            p = db.execute('SELECT * FROM products WHERE id=?', (l.get('product_id'),)).fetchone()
            if not p:
                raise RuleError('Choose a product on every equipment / material line.')
            if p['id'] in seen:
                raise RuleError(f"{p['name']} is on two lines. Put the whole quantity on one line.")
            if p['serial_tracked'] and abs(qty - round(qty)) > EPS:
                raise RuleError(f"{p['name']} has serial numbers: the quantity must be a whole number.")
            seen.add(p['id'])
            pid, desc, unit = p['id'], desc or p['name'], unit or p['unit']
        elif not desc:
            raise RuleError('Describe every service line (e.g. Installation, Cabling labour).')
        out.append({'kind': kind, 'product_id': pid, 'description': desc, 'unit': unit, 'qty': qty,
                    'cost': cost, 'price': price})
    if not out:
        raise RuleError('Add at least one line.')
    return out


def totals(items, cost_key='unit_cost'):
    """Money summary of proposal or order lines: costs, prices, profit and margin."""
    t = {'items_cost': 0, 'items_price': 0, 'services_cost': 0, 'services_price': 0}
    for i in items:
        k = 'services' if i['kind'] == 'service' else 'items'
        t[k + '_cost'] += rnd(i['qty'] * i[cost_key])
        t[k + '_price'] += rnd(i['qty'] * i['price'])
    t['cost'] = t['items_cost'] + t['services_cost']
    t['total'] = t['items_price'] + t['services_price']
    t['profit'] = t['total'] - t['cost']
    t['margin'] = round(t['profit'] * 100.0 / t['total'], 1) if t['total'] else 0
    t['markup'] = round(t['profit'] * 100.0 / t['cost'], 1) if t['cost'] else 0
    return t


def margin(cost, price):
    """Profit margin of one line, % of the selling price (None when there is no price)."""
    return round((price - cost) * 100.0 / price, 1) if price else None


# ---------------------------------------------------------------- projects
def save_project(db, prj_id, name, customer_id, site, description, status, start_date, end_date, uid):
    name = (name or '').strip()
    if not name:
        raise RuleError('Give the project a name.')
    if status not in PROJECT_STATUSES:
        raise RuleError('Unknown project status.')
    if customer_id and not db.execute('SELECT 1 FROM customers WHERE id=?', (customer_id,)).fetchone():
        raise RuleError('Customer not found.')
    if start_date and end_date and end_date < start_date:
        raise RuleError('The end date is before the start date.')
    vals = (name, customer_id or None, (site or '').strip(), (description or '').strip(), status,
            start_date or None, end_date or None)
    if prj_id:
        old = project(db, prj_id)
        db.execute('UPDATE projects SET name=?, customer_id=?, site=?, description=?, status=?, start_date=?, '
                   'end_date=? WHERE id=?', vals + (prj_id,))
        if old['status'] != status:
            audit('project_status', f"{old['ref_no']}: {old['status']} -> {status}", db)
        return prj_id
    ref = next_no(db, 'PJ', 'projects', 'ref_no')
    prj_id = db.execute('INSERT INTO projects(ref_no, name, customer_id, site, description, status, start_date, '
                        'end_date, branch_id, user_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (ref,) + vals + (branch_id(), uid)).lastrowid
    audit('project_new', f'{ref} {name}', db)
    return prj_id


def project(db, prj_id):
    p = db.execute('SELECT * FROM projects WHERE id=?', (prj_id,)).fetchone()
    if not p:
        raise RuleError('Project not found.')
    return p


def _project_ok(db, project_id, customer_id=None):
    if not project_id:
        return None
    p = project(db, project_id)
    if p['status'] in ('Completed', 'Cancelled'):
        raise RuleError(f"Project {p['name']} is {p['status'].lower()}.")
    return p['id']


def project_summary(db, prj_id):
    """What a project has cost and earned so far: sales and stock issued through its orders."""
    sales = db.execute("SELECT COALESCE(SUM(s.total - s.refunded), 0) AS rev, COUNT(*) AS n FROM sales s "
                       "JOIN orders o ON o.id=s.order_id WHERE o.project_id=? AND s.status='Completed'",
                       (prj_id,)).fetchone()
    cogs = db.execute("SELECT COALESCE(SUM((si.qty - si.returned_qty) * si.cost), 0) FROM sale_items si "
                      "JOIN sales s ON s.id=si.sale_id JOIN orders o ON o.id=s.order_id "
                      "WHERE o.project_id=? AND s.status='Completed'", (prj_id,)).fetchone()[0]
    issued = db.execute("SELECT COALESCE(SUM((ii.qty - ii.returned_qty) * ii.cost), 0) FROM stock_issue_items ii "
                        "JOIN stock_issues i ON i.id=ii.issue_id WHERE i.project_id=?", (prj_id,)).fetchone()[0]
    quoted = db.execute("SELECT COALESCE(SUM(pi.qty * pi.price), 0) FROM proposal_items pi JOIN proposals p "
                        "ON p.id=pi.proposal_id WHERE p.project_id=? AND p.status='Accepted'", (prj_id,)).fetchone()[0]
    ordered = db.execute("SELECT COALESCE(SUM(oi.qty * oi.price), 0) FROM order_items oi JOIN orders o "
                         "ON o.id=oi.order_id WHERE o.project_id=? AND o.status<>'Cancelled'", (prj_id,)).fetchone()[0]
    cost = rnd(cogs + issued)
    return {'quoted': rnd(quoted), 'ordered': rnd(ordered), 'revenue': sales['rev'], 'sales': sales['n'],
            'sold_cost': rnd(cogs), 'issued_cost': rnd(issued), 'cost': cost, 'profit': sales['rev'] - cost}


# ---------------------------------------------------------------- proposals
def proposal(db, prop_id):
    p = db.execute('SELECT * FROM proposals WHERE id=?', (prop_id,)).fetchone()
    if not p:
        raise RuleError('Proposal not found.')
    return p


def log_status(db, prop_id, frm, to, reason, uid):
    db.execute('INSERT INTO proposal_log(proposal_id, from_status, to_status, reason, user_id) VALUES (?,?,?,?,?)',
               (prop_id, frm, to, (reason or '').strip(), uid))


def default_valid_until(day):
    try:
        days = int(setting('proposal_days') or 30)
    except ValueError:
        days = 30
    return (_date.fromisoformat(day) + timedelta(days=max(1, days))).isoformat()


def save_proposal(db, prop_id, customer_id, project_id, title, day, valid_until, terms, notes, lines, uid):
    """Create a proposal (status Draft) or change a draft. Stock is never touched."""
    if not customer_id or not db.execute('SELECT 1 FROM customers WHERE id=?', (customer_id,)).fetchone():
        raise RuleError('Choose the customer the proposal is for.')
    title = (title or '').strip()
    if not title:
        raise RuleError('Give the proposal a title (e.g. Office network installation).')
    if not day:
        raise RuleError('Enter the proposal date.')
    valid_until = valid_until or default_valid_until(day)
    if valid_until < day:
        raise RuleError('"Valid until" cannot be before the proposal date.')
    project_id = _project_ok(db, project_id)
    lines = check_lines(db, lines)
    vals = (project_id, customer_id, title, day, valid_until, (terms or '').strip(), (notes or '').strip())
    if prop_id:
        p = proposal(db, prop_id)
        if p['status'] != 'Draft':
            raise RuleError('Only a draft can be changed. Reopen it for changes first.')
        db.execute('UPDATE proposals SET project_id=?, customer_id=?, title=?, date=?, valid_until=?, terms=?, '
                   'notes=? WHERE id=?', vals + (prop_id,))
        db.execute('DELETE FROM proposal_items WHERE proposal_id=?', (prop_id,))
        audit('proposal_edit', p['ref_no'], db)
    else:
        ref = next_no(db, 'QT', 'proposals', 'ref_no')
        prop_id = db.execute('INSERT INTO proposals(project_id, customer_id, title, date, valid_until, terms, notes, '
                             'ref_no, branch_id, user_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                             vals + (ref, branch_id(), uid)).lastrowid
        log_status(db, prop_id, '', 'Draft', 'Created', uid)
        audit('proposal_new', ref, db)
    for l in lines:
        db.execute('INSERT INTO proposal_items(proposal_id, kind, product_id, description, unit, qty, unit_cost, price) '
                   'VALUES (?,?,?,?,?,?,?,?)', (prop_id, l['kind'], l['product_id'], l['description'], l['unit'],
                                                l['qty'], l['cost'], l['price']))
    return prop_id


def set_status(db, prop_id, to, reason, uid, allowed=lambda perm: True, day=None):
    """Move a proposal to another status (internal decision). allowed(perm) says what the user may do.
    A rejection or cancellation needs a reason. Everything is written to the proposal log."""
    p = proposal(db, prop_id)
    step = TRANSITIONS.get(p['status'], {}).get(to)
    if not step:
        raise RuleError(f"A proposal that is {p['status']} cannot become {to}.")
    _label, perm, needs_reason = step
    if not allowed(perm):
        raise RuleError('Your role is not allowed to do this.')
    reason = (reason or '').strip()
    if needs_reason and not reason:
        raise RuleError('Give the reason (it is kept in the proposal history).')
    if to == 'Cancelled' and p['order_id']:
        raise RuleError('This proposal is already an order. Cancel the order instead.')
    if to == 'Accepted' and (day or rules.today()) > p['valid_until']:
        reason = (reason + ' ' if reason else '') + f"(accepted after the validity date {p['valid_until']})"
    if to == 'Pending Approval' and not db.execute('SELECT 1 FROM proposal_items WHERE proposal_id=?',
                                                   (prop_id,)).fetchone():
        raise RuleError('Add at least one line first.')
    db.execute('UPDATE proposals SET status=?, reason=? WHERE id=?',
               (to, reason if to in ('Rejected', 'Cancelled') else p['reason'], prop_id))
    log_status(db, prop_id, p['status'], to, reason, uid)
    audit('proposal_status', f"{p['ref_no']}: {p['status']} -> {to}" + (f': {reason}' if reason else ''), db)


def copy_proposal(db, prop_id, uid, day):
    """A new draft with the same customer, project and lines (e.g. after a rejection, to offer again)."""
    p = proposal(db, prop_id)
    items = db.execute('SELECT * FROM proposal_items WHERE proposal_id=? ORDER BY id', (prop_id,)).fetchall()
    project_id = p['project_id']
    if project_id and project(db, project_id)['status'] in ('Completed', 'Cancelled'):
        project_id = None
    new = save_proposal(db, None, p['customer_id'], project_id, p['title'], day, default_valid_until(day),
                        p['terms'], p['notes'],
                        [{'kind': i['kind'], 'product_id': i['product_id'], 'description': i['description'],
                          'unit': i['unit'], 'qty': i['qty'], 'cost': i['unit_cost'], 'price': i['price']}
                         for i in items], uid)
    db.execute("UPDATE proposal_log SET reason=? WHERE proposal_id=? AND to_status='Draft'",
               (f"Copied from {p['ref_no']}", new))
    return new


def convert_proposal(db, prop_id, uid, day):
    """An Accepted proposal becomes an order (once). Stock is not deducted here; the order shows what is
    available and what is short. Returns (order id, stock warnings)."""
    p = proposal(db, prop_id)
    if p['status'] != 'Accepted':
        raise RuleError('Only a proposal the customer accepted can be converted to an order.')
    if p['order_id']:
        raise RuleError('This proposal is already an order.')
    if p['branch_id'] != branch_id():
        raise RuleError('Switch to the branch of this proposal to convert it.')
    items = db.execute('SELECT * FROM proposal_items WHERE proposal_id=? ORDER BY id', (prop_id,)).fetchall()
    ref = next_no(db, 'OR', 'orders', 'ref_no')
    oid = db.execute('INSERT INTO orders(ref_no, project_id, customer_id, proposal_id, title, date, notes, branch_id, '
                     'user_id) VALUES (?,?,?,?,?,?,?,?,?)',
                     (ref, p['project_id'], p['customer_id'], prop_id, p['title'], day,
                      f"From proposal {p['ref_no']}", branch_id(), uid)).lastrowid
    for i in items:
        db.execute('INSERT INTO order_items(order_id, kind, product_id, description, unit, qty, est_cost, price) '
                   'VALUES (?,?,?,?,?,?,?,?)', (oid, i['kind'], i['product_id'], i['description'], i['unit'],
                                                i['qty'], i['unit_cost'], i['price']))
    db.execute('UPDATE proposals SET order_id=? WHERE id=?', (oid, prop_id))
    log_status(db, prop_id, 'Accepted', 'Accepted', f'Converted to order {ref}', uid)
    audit('proposal_convert', f"{p['ref_no']} -> {ref}", db)
    return oid, stock_warnings(db, oid)


# ---------------------------------------------------------------- orders
def order(db, oid):
    o = db.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone()
    if not o:
        raise RuleError('Order not found.')
    return o


def save_order(db, oid, customer_id, project_id, title, day, notes, lines, uid):
    """A standalone order (no proposal needed; project optional), or a change to one nothing was delivered on."""
    if customer_id and not db.execute('SELECT 1 FROM customers WHERE id=?', (customer_id,)).fetchone():
        raise RuleError('Customer not found.')
    if not day:
        raise RuleError('Enter the order date.')
    project_id = _project_ok(db, project_id)
    lines = check_lines(db, lines)
    for l in lines:  # a new order line remembers today's cost as its estimate unless one was typed
        if l['kind'] == 'item' and not l['cost']:
            l['cost'] = rnd(rules.product(db, l['product_id'])['avg_cost'])
    vals = (project_id, customer_id or None, (title or '').strip(), day, (notes or '').strip())
    if oid:
        o = order(db, oid)
        if o['status'] != 'Open' or delivered_any(db, oid):
            raise RuleError('Only an open order with nothing sold or issued yet can be changed.')
        if o['proposal_id']:
            raise RuleError('This order comes from an accepted proposal; its lines cannot be changed.')
        db.execute('UPDATE orders SET project_id=?, customer_id=?, title=?, date=?, notes=? WHERE id=?', vals + (oid,))
        db.execute('DELETE FROM order_items WHERE order_id=?', (oid,))
        audit('order_edit', o['ref_no'], db)
    else:
        ref = next_no(db, 'OR', 'orders', 'ref_no')
        oid = db.execute('INSERT INTO orders(project_id, customer_id, title, date, notes, ref_no, branch_id, user_id) '
                         'VALUES (?,?,?,?,?,?,?,?)', vals + (ref, branch_id(), uid)).lastrowid
        audit('order_new', ref, db)
    for l in lines:
        db.execute('INSERT INTO order_items(order_id, kind, product_id, description, unit, qty, est_cost, price) '
                   'VALUES (?,?,?,?,?,?,?,?)', (oid, l['kind'], l['product_id'], l['description'], l['unit'],
                                                l['qty'], l['cost'], l['price']))
    return oid


OPEN_NEED = ("SELECT COALESCE(SUM(oi.qty - {done}), 0) FROM order_items oi JOIN orders o ON o.id=oi.order_id "
             "WHERE o.status='Open' AND o.branch_id=? AND oi.product_id=? AND o.id<>?")
SOLD = ("(SELECT COALESCE(SUM(si.qty - si.returned_qty), 0) FROM sale_items si JOIN sales s ON s.id=si.sale_id "
        "WHERE si.order_item_id=oi.id AND s.status='Completed')")
ISSUED = "(SELECT COALESCE(SUM(ii.qty - ii.returned_qty), 0) FROM stock_issue_items ii WHERE ii.order_item_id=oi.id)"
BILLED = ("(SELECT COALESCE(SUM(ss.qty), 0) FROM sale_services ss JOIN sales s ON s.id=ss.sale_id "
          "WHERE ss.order_item_id=oi.id AND s.status='Completed')")


def order_lines(db, oid):
    """Order lines with what was sold, issued or billed so far, what is left, the stock in the order's branch,
    and how much other open orders of the branch also still need (allocated to them, not yet deducted)."""
    o = order(db, oid)
    rows = db.execute(f'SELECT oi.*, p.code, p.serial_tracked, p.active, {SOLD} AS sold, {ISSUED} AS issued, '
                      f'{BILLED} AS billed, COALESCE(ps.stock, 0) AS stock, COALESCE(ps.avg_cost, p.avg_cost) AS avg_cost, '
                      '(SELECT COALESCE(SUM((si.qty - si.returned_qty) * si.cost), 0) FROM sale_items si JOIN sales s '
                      "ON s.id=si.sale_id WHERE si.order_item_id=oi.id AND s.status='Completed') + "
                      '(SELECT COALESCE(SUM((ii.qty - ii.returned_qty) * ii.cost), 0) FROM stock_issue_items ii '
                      'WHERE ii.order_item_id=oi.id) AS actual_cost '
                      'FROM order_items oi LEFT JOIN products p ON p.id=oi.product_id LEFT JOIN product_stock ps '
                      'ON ps.product_id=oi.product_id AND ps.branch_id=? WHERE oi.order_id=? ORDER BY oi.id',
                      (o['branch_id'], oid)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['done'] = _q(d['billed'] if d['kind'] == 'service' else d['sold'] + d['issued'])
        d['left'] = max(0.0, _q(d['qty'] - d['done']))
        d['other'] = 0.0
        if d['kind'] == 'item':
            d['other'] = max(0.0, _q(db.execute(OPEN_NEED.format(done=f'{SOLD} - {ISSUED}'),
                                                (o['branch_id'], d['product_id'], oid)).fetchone()[0]))
        d['free'] = _q(d['stock'] - d['other'])
        d['short'] = max(0.0, _q(d['left'] - d['stock'])) if d['kind'] == 'item' else 0.0
        d['short_free'] = max(0.0, _q(d['left'] - max(0.0, d['free']))) if d['kind'] == 'item' else 0.0
        out.append(d)
    return out


def delivered_any(db, oid):
    return any(l['done'] > EPS for l in order_lines(db, oid))


def stock_warnings(db, oid):
    """Messages for order lines the branch cannot fully deliver from stock (checked, never deducted)."""
    out = []
    o = order(db, oid)
    if o['status'] != 'Open':
        return out
    for l in order_lines(db, oid):
        if l['kind'] != 'item' or l['left'] <= EPS:
            continue
        if l['short'] > EPS:
            out.append(f"{l['description']}: {fmt_qty(l['left'])} {l['unit']} still needed, only "
                       f"{fmt_qty(max(0.0, l['stock']))} in stock (short {fmt_qty(l['short'])}).")
        elif l['short_free'] > EPS:
            out.append(f"{l['description']}: {fmt_qty(l['stock'])} {l['unit']} in stock, but other open orders "
                       f"also need {fmt_qty(l['other'])}; short {fmt_qty(l['short_free'])} if they are delivered first.")
        if not l['active']:
            out.append(f"{l['description']}: the product is no longer active.")
    return out


def state(db, o, lines=None):
    """Status to show: Cancelled / Closed as recorded, otherwise worked out from the lines."""
    if o['status'] != 'Open':
        return o['status']
    lines = lines if lines is not None else order_lines(db, o['id'])
    if lines and all(l['left'] <= EPS for l in lines):
        return 'Completed'
    return 'In progress' if any(l['done'] > EPS for l in lines) else 'Open'


def _open_here(db, oid):
    o = order(db, oid)
    if o['status'] != 'Open':
        raise RuleError(f"This order is {o['status'].lower()}.")
    if o['branch_id'] != branch_id():
        raise RuleError('Switch to the branch of this order first.')
    return o


def _picked(db, oid, picks, kinds):
    """picks = {order_item_id: (qty, serials text)}; only lines with a quantity, never more than is left."""
    lines = {l['id']: l for l in order_lines(db, oid)}
    out = []
    for oi_id, (qty, sers) in picks.items():
        if qty is None or qty <= EPS:
            continue
        l = lines.get(oi_id)
        if not l or l['kind'] not in kinds:
            raise RuleError('Order line not found.')
        if qty > l['left'] + EPS:
            raise RuleError(f"{l['description']}: only {fmt_qty(l['left'])} {l['unit']} left on this order.")
        out.append((l, qty, sers))
    if not out:
        raise RuleError('Enter a quantity on at least one line.')
    return out


def sell_order(db, oid, picks, tendered, method, reference, uid, day, allow_credit=True, allow_discount=False,
               discount=0):
    """Sell (deliver and invoice) order lines: a normal sale at the order's prices. Stock leaves here (FIFO),
    serial-numbered items need their serial numbers. Returns the sale id."""
    o = _open_here(db, oid)
    chosen = _picked(db, oid, picks, ('item', 'service'))
    lines = [(l['product_id'], q, l['price'], sers) for l, q, sers in chosen if l['kind'] == 'item']
    services = [(l['description'], q, l['price'], l['id']) for l, q, _s in chosen if l['kind'] == 'service']
    # the order's agreed prices were approved with the order, so no price permission is needed here
    sid = rules.create_sale(db, lines, discount, tendered, method, o['customer_id'], uid, day,
                            allow_discount=allow_discount, allow_credit=allow_credit, reference=reference,
                            allow_price=True, services=services, order_id=oid,
                            notes=f"Order {o['ref_no']}")
    for l, _q2, _s in chosen:
        if l['kind'] == 'item':
            db.execute('UPDATE sale_items SET order_item_id=? WHERE sale_id=? AND product_id=?',
                       (l['id'], sid, l['product_id']))
    audit('order_sale', f"{o['ref_no']} sale {sid}", db)
    return sid


def issue_order(db, oid, picks, notes, uid, day):
    """Issue stock to the order / its project (materials used on the job): stock leaves at its FIFO cost,
    no invoice. Serial-numbered items need their serial numbers. Returns the issue id."""
    o = _open_here(db, oid)
    chosen = _picked(db, oid, picks, ('item',))
    ref = next_no(db, 'IS', 'stock_issues', 'ref_no')
    iid = db.execute('INSERT INTO stock_issues(ref_no, order_id, project_id, date, notes, user_id, branch_id) '
                     'VALUES (?,?,?,?,?,?,?)', (ref, oid, o['project_id'], day, (notes or '').strip(), uid,
                                                branch_id())).lastrowid
    for l, qty, sers in chosen:
        p = rules.product(db, l['product_id'])
        line = db.execute('INSERT INTO stock_issue_items(issue_id, order_item_id, product_id, qty) VALUES (?,?,?,?)',
                          (iid, l['id'], p['id'], qty)).lastrowid
        rules.serials_out(db, p, qty, rules.parse_serials(sers), 'Issued', 'Issued to order / project', uid, 'issue',
                          iid, ref, strict=True)
        m = rules.move_stock(db, p['id'], -qty, 'project_issue', uid, 'issue', iid, ref,
                             reason=f"Order {o['ref_no']}")
        db.execute('UPDATE stock_issue_items SET cost=? WHERE id=?', (m.cost, line))
    audit('stock_issue', f"{ref} for order {o['ref_no']}", db)
    return iid


def return_issue(db, line_id, qty, reason, uid, serials=''):
    """Unused items issued to an order come back into stock, into the batches they left, at their cost."""
    it = db.execute('SELECT ii.*, i.ref_no, i.branch_id, i.order_id FROM stock_issue_items ii JOIN stock_issues i '
                    'ON i.id=ii.issue_id WHERE ii.id=?', (line_id,)).fetchone()
    if not it:
        raise RuleError('Issued line not found.')
    if not (reason or '').strip():
        raise RuleError('A reason is required to bring items back.')
    if it['branch_id'] != branch_id():
        raise RuleError('Switch to the branch the items were issued from.')
    left = _q(it['qty'] - it['returned_qty'])
    if qty <= EPS or qty > left + EPS:
        raise RuleError(f'Between 0 and {fmt_qty(left)} can come back on this line.')
    p = rules.product(db, it['product_id'])
    back = []
    if p['serial_tracked']:
        names = rules.parse_serials(serials)
        if len(names) != round(qty):
            raise RuleError(f'Enter the serial number of each item that comes back ({fmt_qty(qty)} needed).')
        for n in names:
            r = db.execute("SELECT s.* FROM serials s WHERE s.serial=? AND s.status='Issued' AND s.product_id=? AND "
                           "EXISTS (SELECT 1 FROM serial_events e WHERE e.serial_id=s.id AND e.ref_type='issue' "
                           "AND e.ref_id=?)", (n, p['id'], it['issue_id'])).fetchone()
            if not r:
                raise RuleError(f'Serial number {n} was not issued on {it["ref_no"]}.')
            back.append(r)
    rules.move_stock(db, p['id'], qty, 'issue_return', uid, 'issue', it['issue_id'], it['ref_no'],
                     reason=reason.strip(), in_cost=it['cost'],
                     restore=rules.doc_moves(db, 'issue', it['issue_id'], p['id'], 'project_issue'))
    rules.serials_back(db, back, uid, 'Back from order / project', it['branch_id'], 'issue', it['issue_id'],
                       it['ref_no'])
    db.execute('UPDATE stock_issue_items SET returned_qty=returned_qty+? WHERE id=?', (qty, line_id))
    audit('issue_return', f"{it['ref_no']} line {line_id} qty {qty}: {reason}", db)


def end_order(db, oid, to, reason, uid):
    """Close an order early (the rest is not needed) or cancel it (only when nothing was delivered)."""
    o = order(db, oid)
    if o['status'] != 'Open':
        raise RuleError(f"This order is already {o['status'].lower()}.")
    if not (reason or '').strip():
        raise RuleError('Give the reason.')
    if to == 'Cancelled' and delivered_any(db, oid):
        raise RuleError('Something was already sold or issued on this order. Close it instead '
                        '(or cancel those sales / bring the items back first).')
    if to not in ('Closed', 'Cancelled'):
        raise RuleError('Unknown order status.')
    db.execute('UPDATE orders SET status=?, reason=? WHERE id=?', (to, reason.strip(), oid))
    audit('order_' + to.lower(), f"{o['ref_no']}: {reason}", db)
