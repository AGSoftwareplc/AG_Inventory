-- Mizan database schema (SQLite).
-- Money columns are INTEGER cents. Quantities are REAL (decimal quantities allowed).
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  full_name TEXT NOT NULL,
  phone TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Branches of this business (shops, stores, warehouses). Branch 1 = the Main branch.
CREATE TABLE IF NOT EXISTS branches (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- used in document numbers, e.g. MAIN-S-000042
  name TEXT NOT NULL,
  address TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS user_branches (   -- which branches a user may work in
  user_id INTEGER NOT NULL REFERENCES users(id),
  branch_id INTEGER NOT NULL REFERENCES branches(id),
  PRIMARY KEY (user_id, branch_id)
);

CREATE TABLE IF NOT EXISTS product_stock (   -- each branch's own stock and weighted average cost
  product_id INTEGER NOT NULL REFERENCES products(id),
  branch_id INTEGER NOT NULL REFERENCES branches(id),
  stock REAL NOT NULL DEFAULT 0,
  avg_cost REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (product_id, branch_id)
);

CREATE TABLE IF NOT EXISTS transfers (   -- stock sent from one branch to another
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,
  from_branch INTEGER NOT NULL REFERENCES branches(id),
  to_branch INTEGER NOT NULL REFERENCES branches(id),
  status TEXT NOT NULL DEFAULT 'In transit',   -- In transit, Received, Cancelled
  date TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  received_by INTEGER REFERENCES users(id),
  received_at TEXT,
  cancel_reason TEXT
);
CREATE TABLE IF NOT EXISTS transfer_items (
  id INTEGER PRIMARY KEY,
  transfer_id INTEGER NOT NULL REFERENCES transfers(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,
  unit_cost REAL NOT NULL,          -- average cost at the sending branch
  received_qty REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_roles (   -- extra roles of a user (the main one is users.role); permissions add up
  user_id INTEGER NOT NULL REFERENCES users(id),
  role TEXT NOT NULL,
  PRIMARY KEY (user_id, role)
);

CREATE TABLE IF NOT EXISTS role_permissions (
  role TEXT NOT NULL, perm TEXT NOT NULL, PRIMARY KEY (role, perm)
);

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  category_id INTEGER REFERENCES categories(id),
  description TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT 'pcs',
  barcode TEXT UNIQUE,
  price INTEGER NOT NULL DEFAULT 0,      -- selling price, cents
  avg_cost REAL NOT NULL DEFAULT 0,      -- weighted average cost, cents (fractional allowed)
  stock REAL NOT NULL DEFAULT 0,
  min_stock REAL NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_products_name ON products(name);

CREATE TABLE IF NOT EXISTS price_changes (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  old_price INTEGER NOT NULL, new_price INTEGER NOT NULL,
  user_id INTEGER REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS stock_moves (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,                      -- signed: + in, - out
  move_type TEXT NOT NULL,
  ref_type TEXT NOT NULL DEFAULT '',
  ref_id INTEGER,
  ref_no TEXT NOT NULL DEFAULT '',
  unit_cost REAL NOT NULL DEFAULT 0,
  balance REAL NOT NULL,                  -- stock after this move
  reason TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_moves_product ON stock_moves(product_id, at);
CREATE INDEX IF NOT EXISTS ix_moves_at ON stock_moves(at);

CREATE TABLE IF NOT EXISTS suppliers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  contact_person TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  phone TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS purchases (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Draft',  -- Draft, Confirmed, Partially Received, Received, Cancelled
  discount INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,      -- after discount
  returned_value INTEGER NOT NULL DEFAULT 0,
  paid INTEGER NOT NULL DEFAULT 0,
  notes TEXT NOT NULL DEFAULT '',
  cancel_reason TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS purchase_items (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,
  unit_cost INTEGER NOT NULL,            -- before discount, cents
  received_qty REAL NOT NULL DEFAULT 0,
  returned_qty REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS purchase_payments (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  amount INTEGER NOT NULL,
  method TEXT NOT NULL,
  date TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS sales (
  id INTEGER PRIMARY KEY,
  receipt_no TEXT NOT NULL UNIQUE,
  customer_id INTEGER REFERENCES customers(id),
  date TEXT NOT NULL,
  subtotal INTEGER NOT NULL,
  discount INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL,
  paid INTEGER NOT NULL DEFAULT 0,       -- payments applied to this sale (never above total)
  tendered INTEGER NOT NULL DEFAULT 0,   -- cash handed over at the till
  change_due INTEGER NOT NULL DEFAULT 0,
  refunded INTEGER NOT NULL DEFAULT 0,
  method TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Completed', -- Completed, Cancelled
  cancel_reason TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_sales_date ON sales(date);

CREATE TABLE IF NOT EXISTS sale_items (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,
  price INTEGER NOT NULL,                -- unit selling price at time of sale
  cost REAL NOT NULL,                    -- unit average cost at time of sale
  returned_qty REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sale_payments (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  amount INTEGER NOT NULL,
  method TEXT NOT NULL,
  date TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS returns (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,                    -- sale / purchase
  doc_id INTEGER NOT NULL,
  item_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,
  amount INTEGER NOT NULL,               -- refund to customer / credit from supplier
  cost REAL NOT NULL,                    -- unit cost moved
  reason TEXT NOT NULL,
  date TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS stocktakes (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'Open',   -- Open, Posted
  user_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS stocktake_items (
  stocktake_id INTEGER NOT NULL REFERENCES stocktakes(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  system_qty REAL NOT NULL,
  counted_qty REAL,
  PRIMARY KEY (stocktake_id, product_id)
);

CREATE TABLE IF NOT EXISTS expense_categories (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS expenses (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,
  category_id INTEGER NOT NULL REFERENCES expense_categories(id),
  description TEXT NOT NULL DEFAULT '',
  amount INTEGER NOT NULL,
  date TEXT NOT NULL,
  method TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id),
  reversal_of INTEGER REFERENCES expenses(id)   -- set on a correcting (negative) entry
);
CREATE INDEX IF NOT EXISTS ix_expenses_date ON expenses(date);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER, action TEXT NOT NULL, details TEXT NOT NULL DEFAULT '',
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- FIFO stock batches: every delivery (or other stock coming in) is a batch with its own cost.
-- Sales and other stock going out take from the batch that expires first, then the oldest one.
CREATE TABLE IF NOT EXISTS stock_batches (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  branch_id INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL,                  -- purchase, opening, transfer_in, correction, stocktake, ...
  ref_id INTEGER,
  ref_no TEXT NOT NULL DEFAULT '',
  purchase_item_id INTEGER REFERENCES purchase_items(id),
  received TEXT NOT NULL,                -- date the stock came in (FIFO order)
  expiry TEXT,                           -- optional expiry date: sold before batches that expire later
  qty REAL NOT NULL,                     -- quantity that came in
  remaining REAL NOT NULL,               -- quantity still in stock
  unit_cost REAL NOT NULL,               -- cents
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_batches_open ON stock_batches(product_id, branch_id, remaining);
CREATE INDEX IF NOT EXISTS ix_batches_item ON stock_batches(purchase_item_id);

CREATE TABLE IF NOT EXISTS batch_moves (   -- which batches each stock movement used, at which cost
  id INTEGER PRIMARY KEY,
  batch_id INTEGER NOT NULL REFERENCES stock_batches(id),
  move_id INTEGER NOT NULL REFERENCES stock_moves(id),
  qty REAL NOT NULL,                     -- signed: + into the batch, - out of it
  unit_cost REAL NOT NULL,
  back_qty REAL NOT NULL DEFAULT 0       -- for a - line: how much has since come back (return / cancel)
);
CREATE INDEX IF NOT EXISTS ix_bmoves_move ON batch_moves(move_id);
CREATE INDEX IF NOT EXISTS ix_bmoves_batch ON batch_moves(batch_id);

CREATE TABLE IF NOT EXISTS used_tokens (token TEXT PRIMARY KEY);

-- Serial numbers: one row per serial-numbered item (products with serial_tracked = 1).
CREATE TABLE IF NOT EXISTS serials (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  serial TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- unique in the whole business
  branch_id INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'In stock',      -- In stock, Sold, Returned to supplier, In transit, Damaged, Expired, Lost, Removed
  batch_id INTEGER REFERENCES stock_batches(id),
  purchase_id INTEGER REFERENCES purchases(id),
  purchase_item_id INTEGER REFERENCES purchase_items(id),
  sale_id INTEGER REFERENCES sales(id),
  sale_item_id INTEGER REFERENCES sale_items(id),
  transfer_id INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_serials_product ON serials(product_id, branch_id, status);
CREATE TABLE IF NOT EXISTS serial_events (   -- the life of each serial-numbered item
  id INTEGER PRIMARY KEY,
  serial_id INTEGER NOT NULL REFERENCES serials(id),
  event TEXT NOT NULL,                   -- Purchased, Registered, Sold, Customer return, Sale cancelled, ...
  ref_type TEXT NOT NULL DEFAULT '',
  ref_id INTEGER,
  ref_no TEXT NOT NULL DEFAULT '',
  branch_id INTEGER,
  user_id INTEGER REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_serial_events ON serial_events(serial_id);

-- A return to the supplier is its own transaction (one or more lines), always tied to the original purchase.
CREATE TABLE IF NOT EXISTS purchase_returns (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,           -- e.g. MAIN-PR-000003
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  date TEXT NOT NULL,
  amount INTEGER NOT NULL DEFAULT 0,     -- credit from the supplier, cents
  notes TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  branch_id INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Which reports each user opens most, and the ones they pinned to the top of the Reports page.
CREATE TABLE IF NOT EXISTS report_use (
  user_id INTEGER NOT NULL REFERENCES users(id),
  report_key TEXT NOT NULL,
  uses INTEGER NOT NULL DEFAULT 0,
  pinned INTEGER NOT NULL DEFAULT 0,
  last_used TEXT,
  PRIMARY KEY (user_id, report_key)
);

-- Projects, proposals (quotations) and orders (v1.3).
-- A project groups the proposals, orders, sales and stock issued for one job (e.g. a network installation).
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,           -- e.g. MAIN-PJ-000001
  name TEXT NOT NULL,
  customer_id INTEGER REFERENCES customers(id),
  site TEXT NOT NULL DEFAULT '',         -- where the work is done
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'Active', -- Active, On hold, Completed, Cancelled
  start_date TEXT,
  end_date TEXT,
  branch_id INTEGER NOT NULL DEFAULT 1,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- A proposal (quotation) for a customer, with or without a project. Customer acceptance happens outside
-- the app (phone, e-mail, ...) and is recorded here by an authorized user. It never changes stock.
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,           -- e.g. MAIN-QT-000001
  project_id INTEGER REFERENCES projects(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  title TEXT NOT NULL,
  date TEXT NOT NULL,
  valid_until TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Draft',  -- Draft, Pending Approval, Approved, Accepted, Rejected, Cancelled
  terms TEXT NOT NULL DEFAULT '',        -- printed on the PDF
  notes TEXT NOT NULL DEFAULT '',        -- internal, not printed
  reason TEXT NOT NULL DEFAULT '',       -- why it was rejected or cancelled
  order_id INTEGER,                      -- the order it was converted to
  branch_id INTEGER NOT NULL DEFAULT 1,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS proposal_items (
  id INTEGER PRIMARY KEY,
  proposal_id INTEGER NOT NULL REFERENCES proposals(id),
  kind TEXT NOT NULL DEFAULT 'item',     -- item (equipment / material from stock) or service (installation, ...)
  product_id INTEGER REFERENCES products(id),
  description TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT '',
  qty REAL NOT NULL,
  unit_cost INTEGER NOT NULL DEFAULT 0,  -- estimated cost per unit, cents (internal)
  price INTEGER NOT NULL DEFAULT 0       -- selling price per unit, cents
);
CREATE TABLE IF NOT EXISTS proposal_log (   -- every status change and decision, for audit
  id INTEGER PRIMARY KEY,
  proposal_id INTEGER NOT NULL REFERENCES proposals(id),
  from_status TEXT NOT NULL DEFAULT '',
  to_status TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- An order: from an accepted proposal, or standalone (phone order, simple request). Project optional.
-- Stock leaves only when a sale or a stock issue for the order is completed.
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,           -- e.g. MAIN-OR-000001
  project_id INTEGER REFERENCES projects(id),
  customer_id INTEGER REFERENCES customers(id),
  proposal_id INTEGER REFERENCES proposals(id),
  title TEXT NOT NULL DEFAULT '',
  date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Open',   -- Open, Closed (finished early), Cancelled; progress is worked out from the lines
  notes TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',       -- why it was closed or cancelled
  branch_id INTEGER NOT NULL DEFAULT 1,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS order_items (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id),
  kind TEXT NOT NULL DEFAULT 'item',     -- item or service
  product_id INTEGER REFERENCES products(id),
  description TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT '',
  qty REAL NOT NULL,
  est_cost INTEGER NOT NULL DEFAULT 0,   -- estimated unit cost (from the proposal, or the cost when ordered)
  price INTEGER NOT NULL DEFAULT 0       -- agreed unit selling price, cents
);

-- Stock issued to an order or project (materials used on the job): stock leaves at its FIFO cost, no invoice.
CREATE TABLE IF NOT EXISTS stock_issues (
  id INTEGER PRIMARY KEY,
  ref_no TEXT NOT NULL UNIQUE,           -- e.g. MAIN-IS-000001
  order_id INTEGER REFERENCES orders(id),
  project_id INTEGER REFERENCES projects(id),
  date TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  branch_id INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS stock_issue_items (
  id INTEGER PRIMARY KEY,
  issue_id INTEGER NOT NULL REFERENCES stock_issues(id),
  order_item_id INTEGER REFERENCES order_items(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  qty REAL NOT NULL,
  cost REAL NOT NULL DEFAULT 0,          -- unit FIFO cost
  returned_qty REAL NOT NULL DEFAULT 0   -- unused items brought back into stock
);

-- Service charges billed on a sale (installation, maintenance, ...): money only, no stock.
CREATE TABLE IF NOT EXISTS sale_services (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  order_item_id INTEGER REFERENCES order_items(id),
  description TEXT NOT NULL,
  qty REAL NOT NULL DEFAULT 1,
  price INTEGER NOT NULL                 -- per unit, cents
);

-- Lookups from a record to its lines, payments and owner (SQLite does not index these links on its own):
-- receipts, sale and purchase pages, customer and supplier pages and reports stay quick as the data grows.
CREATE INDEX IF NOT EXISTS ix_sale_items_sale ON sale_items(sale_id);
CREATE INDEX IF NOT EXISTS ix_sale_items_product ON sale_items(product_id);
CREATE INDEX IF NOT EXISTS ix_sale_payments_sale ON sale_payments(sale_id);
CREATE INDEX IF NOT EXISTS ix_sales_customer ON sales(customer_id);
CREATE INDEX IF NOT EXISTS ix_purchase_items_purchase ON purchase_items(purchase_id);
CREATE INDEX IF NOT EXISTS ix_purchase_items_product ON purchase_items(product_id);
CREATE INDEX IF NOT EXISTS ix_purchase_payments_purchase ON purchase_payments(purchase_id);
CREATE INDEX IF NOT EXISTS ix_purchases_supplier ON purchases(supplier_id);
CREATE INDEX IF NOT EXISTS ix_purchase_returns_purchase ON purchase_returns(purchase_id);
CREATE INDEX IF NOT EXISTS ix_transfer_items_transfer ON transfer_items(transfer_id);
CREATE INDEX IF NOT EXISTS ix_serials_sale ON serials(sale_id);
CREATE INDEX IF NOT EXISTS ix_proposal_items_proposal ON proposal_items(proposal_id);
CREATE INDEX IF NOT EXISTS ix_proposal_log_proposal ON proposal_log(proposal_id);
CREATE INDEX IF NOT EXISTS ix_order_items_order ON order_items(order_id);
CREATE INDEX IF NOT EXISTS ix_stock_issue_items_issue ON stock_issue_items(issue_id);
CREATE INDEX IF NOT EXISTS ix_sale_services_sale ON sale_services(sale_id);
