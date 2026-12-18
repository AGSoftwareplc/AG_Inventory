# Mizan Smart Business

*Short name: Mizan. Formerly "AG Inventory". The folder, repository and install paths keep the old `AG_Inventory` name so existing installs keep updating.*

A simple web app for small and medium shops. It covers the whole flow from purchasing to the stock on the shelf: products, purchases and receiving, a point of sale (POS), returns, serial numbers and warranty, projects, proposals (quotations with PDF) and orders, customers, suppliers, expenses, a dashboard and reports with Excel export.

- **Easy to install:** you only need Python. There's no Docker and no database server. The data lives in one SQLite file.
- **Works offline:** it runs on the shop network without internet access.
- **Several devices:** one PC runs the app, and other PCs, tablets and phones on the shop Wi-Fi use it in a browser.
- **Several businesses and branches:** each business has its own data, profile and logo. Inside a business, each branch has its own stock, sales and expenses, and stock moves between branches with transfers.

The requirements are in *Shop Inventory Management SRS* (latest v1.4: v1.2 added roles, demo data, serial numbers and warranty; v1.3 added projects, proposals, orders and stock issues; v1.4 added Mizan as a service with subscriptions and a configurable free trial). [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) shows how each acceptance criterion is checked. [docs/TECH_STACK.md](docs/TECH_STACK.md) describes the technology used and how the code is organised.

## Install (one time)

### Windows
1. Install **Python 3.10 or newer** from <https://www.python.org/downloads/>. On the first installer screen, tick **"Add python.exe to PATH"**.
2. Copy the `AG_Inventory` folder to the shop PC, for example `C:\AG_Inventory`.
3. Double-click **`install.bat`** and wait until it says *Installation finished*.

**Windows Server, or a PC that should run the app in the background from boot:** follow [docs/WINDOWS_SERVER.md](docs/WINDOWS_SERVER.md). One script sets up the service, the firewall and daily backups.

### Linux
```sh
sudo apt install python3 python3-venv   # if Python is not installed yet
./install.sh
```

**Ubuntu server, running the app as a service from boot (port 4080, next to other apps):** follow [deploy/ubuntu/README.md](deploy/ubuntu/README.md).

### Web hosting with cPanel (PostgreSQL)
To run Mizan online on a cPanel host (*Setup Python App*, *PostgreSQL Databases*), follow [docs/CPANEL.md](docs/CPANEL.md). The app then keeps its data in PostgreSQL, one schema per business, instead of SQLite files. Shop PCs keep using SQLite: nothing changes there.

## Start

- **Windows:** double-click **`start.bat`**. The browser opens at <http://localhost:5000>.
- **Linux:** run `./start.sh`.

Keep the window open while the shop is working. The window shows the address that other devices on the Wi-Fi should use, for example `http://192.168.1.10:5000`. The first time, Windows may ask whether to allow Python through the firewall. Choose **Allow** for private networks.

**Starter logins** (one sample user for every role, plus three Sales Attendants for the counter staff):

| Role | Username | Password |
|---|---|---|
| Administrator | `admin` | `admin123` |
| Sales Attendant | `cashier` | `cashier123` |
| Sales Attendant | `cashier2` | `sales222` |
| Sales Attendant | `cashier3` | `sales333` |
| Inventory Manager | `storekeeper` | `store123` |
| Manager | `manager` | `manager123` |
| Cashier | `cashdesk` | `cashdesk123` |
| Purchaser | `purchaser` | `buyer123` |
| Accountant | `accountant` | `account123` |
| Viewer (auditor) | `viewer` | `viewer123` |
| Pharmacist | `pharmacist` | `pharma123` |

**What each role does** (defaults; the administrator can change them in **⚙ Admin → Role permissions**):

| Role | Can do |
|---|---|
| Administrator | Everything, plus Users, Settings, Branches and Backup |
| Manager | Runs a branch: everything except Users, Settings and Backup, in the branches ticked for them |
| Sales Attendant | Sells at the POS, sells on credit, takes payments, manages customers, sees stock |
| Cashier | Takes payments and partial payments at the POS and sees sales history; cannot change products or prices |
| Inventory Manager | Products, purchases, receiving, stock adjustments, stocktakes and transfers |
| Purchaser | Creates and receives purchases and supplier returns, manages suppliers; does not sell |
| Accountant | Reports (with profit), daily report, Excel export, payments and expenses |
| Viewer (auditor) | Sees stock, sales and reports; cannot change anything |
| Pharmacist | Sells, handles customer returns, manages products and receives stock (batches and expiry) |

**Change these passwords right away.** Each user sees a warning until they do. Then go to **⚙ Admin → Business profile & backup** to enter the business name, address, phone and logo.

## Daily use

The **side menu** follows the order of daily work: *Sell (POS)* and *Dashboard* first, then *Selling*, *Projects & orders* (paid add-on), *Buying*, *Stock*, *Money & reports* and *Administration*. Each user sees only what their role allows. **Help** (top right, or the **F1** key) opens the user manual at the topic for the current page. The full manual can be printed from */manual*. Amount and quantity boxes add thousands commas by themselves while you type (12500 → 12,500).

**Language:** the 🌐 list in the top bar and on the login page switches between English and **አማርኛ (Amharic)**; the choice is remembered in that browser. The Amharic is plain text in `lang/am.txt` (one line per text: `English = Amharic`, `{}` for a number or name that changes); edit it in Notepad, save as UTF-8 and reload the page. The Help manual has its own Amharic copy, `templates/_help_am.html`. Every password box has an 👁 button to show or hide what was typed.

**Checks before saving:** a box that is needed but empty, or holds a wrong value, gets a red outline and a short message, and nothing is sent until it is corrected. If the server refuses something (for example a serial number already sold), the page shows why and keeps everything you typed. **Units** (pcs, kg, sack…) are chosen from the business's list; choose **+ New unit…** to add one, or manage the list in **⚙ Admin → Business profile → Units of measure**.


| Task | Where |
|---|---|
| Sell | **Sell (POS)**: scan a barcode or type a name and press Enter. Leave *Amount paid* empty for the exact amount, then **Complete sale**, then print the receipt (A4). |
| Credit sale | In POS, choose a registered customer and enter the part they paid. Take later payments on the sale page. |
| Customer return | **Selling → Sales history** → open the sale → *Customer return* box → **Record return**. The goods go back into stock and the screen shows the refund. |
| Cancel a whole sale | Same sale page → *Cancel sale* (managers only). |
| Credit sale payment | Open the sale → *Receive a payment*. Part payments are fine; add the TT No. for bank or mobile payments. |
| Sale made on paper | **Selling → Manual sale**. Choose whether stock is deducted now or was already taken out. Receipt numbers start with M. |
| Proposal / quotation | **Projects & orders → Proposals → + New proposal**: click **+ Add row** and choose the row's *Type* (*Equipment* or *Service*) with cost and unit price (an equipment row starts at the product's current selling price, which you can change), validity and terms. Send for approval; once approved, **PDF for the customer**. Record the customer's answer (*Customer accepted* / *Customer rejected* with a reason). Proposals never change stock. |
| Order | **Projects & orders → Orders**: from an accepted proposal (*Convert to order*) or standalone (phone order). A project is optional. The order page warns about short stock; **Sell** (receipt) or **Issue stock** to the job deducts it. |
| Project | **Projects & orders → Projects**: groups proposals, orders, sales and stock issued, with costs and profit so far. |
| Buy stock | **Buying → Purchases & receiving → New purchase** → *Save and confirm (adds to stock)*. Each line becomes a stock batch (FIFO) with its cost and expiry date. Record supplier payments on the same page. |
| Return to supplier | Open the purchase → *Return to supplier* box → **Record return**. It gets its own number (PR-…); stock and the amount owed both go down. |
| Many products at once | **Products → + Several products**, or **⬆ Import from Excel** (template, check, then import). |
| Serial numbers | Tick *Track serial numbers* on the product; enter them when buying, pick or scan them when selling. Set *Warranty* months (customer and supplier) on the product: the receipt prints *Warranty until …*. |
| Check a serial / warranty | **Selling → Check serial / warranty**: scan the number to see the buyer, receipt, warranty left and history. Stocktakes can scan serial numbers; items not scanned become *Lost*. |
| Materials used on a job | Open the order → **Issue stock** (no receipt; FIFO cost counts as the project's cost). Unused items: **Bring back** on the issue page. |
| Damaged, expired or lost stock | **Stock → Adjust stock → − Deduct stock**. A reason is required. |
| Physical count | **Stock → Stocktake** → start → enter counts (scan serial numbers for serial-numbered products) → **Post**. |
| Expenses | **Expenses**. To correct a wrong entry, use *Reverse* on it. Entries are never deleted. |
| Daily report | **Money & reports → Daily report**: sales, payments, purchases, returns, stock and expenses for one day. |
| Reports | **Reports**: one card per category (Sales, Purchases & suppliers, Inventory, Stock movements, Customers & credit, Money, Projects & orders, By branch), a search box and your pinned / most used reports at the top. Choose a report and dates. **Excel** downloads a .xlsx file. For a PDF, click **Print / PDF** and choose *Save as PDF*. |
| Units of measure | **⚙ Admin → Business profile → Units of measure**: add, remove or set the default unit. Or choose **+ New unit…** in any unit list. |
| Users and rights | **⚙ Admin → Users** and **⚙ Admin → Role permissions** (discounts, credit sales, price change at the POS, manual sales, see profit…). |
| Branches and transfers | **⚙ Admin → Branches**, then **Stock → Transfers** to send stock between branches. |

## Mizan as a service (Mizan Platform)

When Mizan runs online for many businesses (for example on cPanel at appmizan.org), AG Software manages them in **Mizan Platform** at `/platform` (for example `https://appmizan.org/platform`). It has its own login and no shop pages.

- **Login:** the first time after the update, each Super Admin can log in with the username and password they had in their business that day. From then on it is a separate account: change the password and add other platform administrators in **Settings**.
- **Dashboard:** how many businesses are on Trial, Active, Due soon, Grace, Read-only, Suspended or Deactivated; revenue this month and last month (before VAT, VAT and total); payments to confirm; subscriptions and free trials ending in the next 14 days; businesses that ended without paying.
- **Businesses:** search and filter by state, with users, branches, products, sales this month, storage and last login of each. **+ New business** creates one with its first administrator and starts the free trial. Each row has **Edit**, which opens the business's **Business registration** (name, code, contact person, phone, e-mail, TIN, address, notes); the name, phone, e-mail, TIN and address are copied to the business's own profile. A business's page sets its end date and its own price, extends the date free of charge, sets its maximum users, branches and storage, suspends or deactivates it, records a payment and shows its payments, invoices and history.
- **Payments & invoices:** businesses send their bank payments from **⚙ Admin → Subscription** with the TT number; check the bank, then **Confirm** (the end date moves forward and a numbered VAT invoice is made, `INV-000001` and so on) or **Reject** with a reason. A payment can also be recorded here directly. Every invoice opens as an A4 PDF.
- **Settings:** price per month (default 1,000.00 ETB, VAT 15% added on top, or tick *The price already includes VAT*), free trial (30 days; every new business starts on it, and a changed length can also be given to the businesses on trial now), days to keep working after a trial (0 = read-only at once), grace days after a paid period (7), warning days (7), default limits for new businesses, and the company details and bank account printed on invoices.

**Paid add-on: Projects & orders.** Projects, proposals (quotations with PDF), orders and stock issued to jobs are an add-on for customers who pay extra. It is off for a new business. Turn it on or off on the business's page in Mizan Platform (**Add-ons**), and set its extra price per month in **Settings** (*Projects & orders add-on*). While it is on, the price is added to the business's monthly price and the VAT invoice says *with Projects & orders add-on*. While it is off, the business sees no Projects & orders menu, pages, reports or help topic; anything it already recorded is kept and comes back when the add-on is turned on again. Businesses that already had a project, proposal or order when this update came keep the add-on on.

How a business's subscription works: a paid month continues from the old end date (paying during the trial or the grace days gives no lost or free days); a business that had become read-only starts again from the day of payment. After the end date plus the grace days the business is read-only (it can look, print, export and download a backup, but not save). Suspended businesses cannot log in; deactivated ones have left. Businesses that existed before this update have no end date and no limits until you set them.

## Backup and restore

- The app copies the database to the `backups` folder automatically once a day and keeps the last 30 copies.
- **⚙ Admin → Business profile & backup → Make and download a backup now** saves a copy. Keep copies on a USB stick or another computer.
- **To restore:** go to **⚙ Admin → Business profile & backup → Restore** and choose a `.db` backup file. The app saves a copy of the current data first.
- **Manual restore:** stop the app, replace `data/shop.db` with the backup file, then start the app again.
- A backup covers the business you are logged in to. Each business has its own data file in `data/` (`shop.db` for the first one, `biz-2.db` and so on), plus `platform.db` with the list of businesses.
- On a PostgreSQL install (cPanel) the backup is the same `.db` file, made from the business's schema, and Restore loads a `.db` file into it. To move a whole PC install online once, use `move_to_postgres.py` (see [docs/CPANEL.md](docs/CPANEL.md#step-7-bring-your-existing-data-optional)).

**Upgrading to a new version:** stop the app, replace the program files but keep `data/` and `backups/`, then run `install.bat` again. The database is updated automatically. Stop every running copy of the app first (see *Updating a shop PC* in [docs/WINDOWS_SERVER.md](docs/WINDOWS_SERVER.md#updating-a-shop-pc-that-runs-startbat)); a server set up with the scripts updates with one command ([Windows Server](docs/WINDOWS_SERVER.md#step-8-update-to-a-new-version), [Ubuntu](deploy/ubuntu/README.md#update-to-a-new-version)). After updating, change the passwords of any new sample logins in **⚙ Admin → Users**.

To move the system to another PC, copy the whole folder, including `data/`, and run `install.bat` there.

## Demo data (for showing the app to customers)

Load three demo businesses full of realistic records from the last 90 days: **Selam Supermarket** (3 branches, weighed goods, expiry dates, warehouse transfers), **Abay Electronics** (2 branches, serial numbers, bargained prices) and **Tena Pharmacy** (2 branches, medicine batches expiring soon, the Pharmacist role). They are separate businesses with their own data files and logins, so **your own shop's data is never changed**.

- **Load, or reset to fresh data up to today:** double-click **`demo.bat`** (Linux: `.venv/bin/python demo.py`). The app can stay open. `--days 60` makes a shorter history.
- **Remove:** `.venv\Scripts\python demo.py --remove` (Linux: `.venv/bin/python demo.py --remove`).
- **Log in** as business + role, for example `selam.admin`, `selam.cashier`, `abay.store`, `abay.buyer`, `tena.pharma`, `tena.account`. The password of every demo login is **`demo123`**. Each business has `admin`, `manager`, `cashier`, `cashier2`, `cashdesk`, `store`, `buyer`, `account` and `viewer` (and `pharma` at Tena Pharmacy).

Every demo business shows: cash, bank (TT No.) and mobile payments; discounts and price changes at the till; credit sales with part payments; manual sales; customer returns and cancelled sales; paid, part-paid, unpaid, draft and cancelled purchases; returns to suppliers; transfers received, short, cancelled and in transit; damaged, lost and expired stock; a posted and an open stocktake; price rises; rent, salaries and other expenses with one reversal; and low-stock items. Each also has a project with an accepted proposal turned into an order (partly sold and issued), proposals in every status and standalone orders, one short of stock. Everything is recorded through the app's own stock and money rules, so the dashboard, stock, FIFO batches and reports all agree.

## How the money and stock rules work

- **Stock** changes only on confirmed purchases, supplier returns, sales, transfers, returns, cancellations, adjustments and stocktakes. Each change is recorded in *Stock → Stock movements* with the user and a reference.
- **Product cost** uses FIFO stock batches: each delivery is a batch with its own cost, sales take from the batch that expires first, then the oldest, and the cost of goods sold is the cost of the batches used. A purchase discount is spread over the purchase lines.
- **Each sale line** stores its selling price and cost, so later price changes don't alter history.
- **Gross profit** = net sales (after discounts and returns) − cost of goods sold.
- **Net operating profit** = gross profit − expenses.
- **Corrections:** nothing with stock or money effect is deleted. Corrections are made with returns, cancellations or adjustments.

## For developers

```text
app.py         start-up, login, page setup          serve.py      production start (Waitress)
core.py        database, money parsing, permissions  rules.py      ALL stock / cost / money rules
products.py    products and categories               inventory.py  stock, adjustments, stocktake
purchases.py   purchase -> receive -> pay -> return  sales.py      POS, receipts, returns, cancel
contacts.py    suppliers and customers               expenses.py   expenses
reports.py     dashboard, reports, Excel export      admin.py      users, roles, settings, backup, subscription
saas.py        subscriptions, limits, payments, VAT invoices   mizan_platform.py  Mizan Platform pages (/platform)
projects.py    projects, proposals, orders, issues   rules_orders.py  proposal / order / issue rules
pdfout.py      proposal PDF (no extra package)       excelio.py    Excel / CSV import
demo.py        demo businesses for showing the app (python demo.py / --remove)
schema.sql     database tables                       templates/    one HTML file per screen
static/        style.css, pos.js, forms.js (field checks)   tests/  automated tests
templates/_help.html  the in-app user manual (one <section> per Help topic)
i18n.py        English / Amharic switch; lang/am.txt the Amharic texts; templates/_help_am.html the Amharic manual
```

- **Run the tests:** `python -m unittest discover tests`
- **Development server:** `python app.py`
- **Database location:** to keep the database somewhere else, set the `AGINV_DB` environment variable.
- **PostgreSQL:** set `AGINV_DATABASE_URL=postgresql://user:password@host:5432/dbname` and install `requirements-postgres.txt`. `pgdb.py` gives an sqlite3-like connection and turns the SQLite SQL into PostgreSQL as it runs, so modules keep writing SQLite SQL. Each business is a schema (`shop`, `biz_2`, ...), the business list is `platform`. Run the tests on PostgreSQL by setting the same variable (CI does both). When writing SQL: list every selected column of `products`/`pv` in `GROUP BY`, and use single quotes for text.
- **Making changes:** each change should touch only the files of the module concerned. New tables or columns go in `schema.sql` as `CREATE TABLE IF NOT EXISTS`, or in a small migration in `core.init_db`.
