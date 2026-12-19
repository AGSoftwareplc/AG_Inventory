# Mizan Smart Business on cPanel web hosting (PostgreSQL)

This guide puts Mizan online on a cPanel host, for example the account `appmizan` (home folder
`/home/appmizan`). The data is kept in a **PostgreSQL** database that you create in cPanel. Each business
still has its own separate place in it (a PostgreSQL *schema*: `shop` for the first business, `biz_2`,
`biz_3`, ... for the others, `platform` for the list of businesses and logins). Mizan creates these itself.

Shop PCs and the Windows / Ubuntu servers keep using SQLite files as before. Nothing changes there.

What you need: cPanel with **Setup Python App** (Python 3.10 or newer) and **PostgreSQL Databases**.
PostgreSQL **13 or newer** is best (see [Troubleshooting](#troubleshooting) for older versions).

The program goes in `/home/appmizan/mizan`, **outside `public_html`**, so the data folder, backups and the
secret key can never be downloaded from the web. cPanel serves the app at your address by itself.

## Step 1. Create the database

1. cPanel → **Databases → PostgreSQL Database Wizard**.
2. Database name: `mizan_db`. cPanel adds the account name in front: the full name is `appmizan_mizan_db`.
   (Any name works; use the full name cPanel shows, with the `appmizan_` prefix, everywhere below.)
3. Create a user, for example `mizan_user`, which becomes `appmizan_mizan_user`. Use the password generator, and use
   **letters and digits only** (characters like `@ : / # %` break the connection address in step 4). Write
   the password down.
4. Give the user **ALL PRIVILEGES** on the database and finish.

To see the PostgreSQL version: cPanel → **phpPgAdmin**, the version is on the first page.

## Step 2. Upload the program

1. On GitHub open the repository, **Code → Download ZIP**.
2. cPanel → **File Manager**, open `/home/appmizan`, click **Upload** and upload the ZIP.
3. Select the ZIP, click **Extract**, then **Rename** the extracted folder (e.g. `AG_Inventory-main`) to `mizan`.
   The file `/home/appmizan/mizan/passenger_wsgi.py` must exist.

(If your cPanel has **Git™ Version Control**, you can clone the repository to `/home/appmizan/mizan` instead.)

## Step 3. Create the Python app

cPanel → **Software → Setup Python App → Create Application**:

| Field | Value |
|---|---|
| Python version | the newest offered, 3.10 or higher |
| Application root | `mizan` |
| Application URL | your domain or a subdomain, e.g. `app.example.com` |
| Application startup file | `passenger_wsgi.py` |
| Application Entry point | `application` |

Click **Create**.

## Step 4. Tell the app where the database is

On the same page, under **Environment variables**, click **Add Variable** for each:

| Name | Value |
|---|---|
| `AGINV_DATABASE_URL` | `postgresql://appmizan_mizan_user:PASSWORD@localhost:5432/appmizan_mizan_db` |
| `TZ` | `Africa/Addis_Ababa` (so dates and times are local time) |

Put the user, password and database name from step 1 in the address. Click **Save**.

## Step 5. Install the packages

Still on the app page, under **Configuration files**, type `requirements-postgres.txt`, click **Add**, then
**Run Pip Install** for that file. (Or in cPanel → **Terminal**: copy the *source ... activate* command shown at
the top of the app page, run it, then `cd ~/mizan && pip install -r requirements-postgres.txt`.)

Click **Restart** at the top of the app page.

## Step 6. Open the app

Open the Application URL. The first start creates the tables, which takes a few seconds. Log in with
`admin` / `admin123` and **change the sample passwords at once** (⚙ Admin → Users), because the app is now
on the internet.

Turn on HTTPS: cPanel → **SSL/TLS Status** → run **AutoSSL** for the domain, then always use `https://`.

Subscriptions, payments and VAT invoices are managed in **Mizan Platform** at `https://<your domain>/platform`
(its own login; see *Mizan as a service* in the README). Open **Settings** there first: set the bank account,
TIN and VAT registration number printed on invoices, and change the platform password.

## Step 7. Bring your existing data (optional)

To move the businesses from a shop PC or server (SQLite files) into PostgreSQL, once:

1. On the PC, stop Mizan and zip the `data` folder (it holds `platform.db`, `shop.db`, `biz-*.db`, `logos`
   and `secret.key`).
2. Upload the ZIP to `/home/appmizan/mizan`, extract it, and rename the extracted folder to `olddata`.
3. cPanel → **Terminal**, run the *source ... activate* command from the app page, then:
   ```sh
   cd ~/mizan
   export AGINV_DATABASE_URL='postgresql://appmizan_mizan_user:PASSWORD@localhost:5432/appmizan_mizan_db'
   python move_to_postgres.py olddata --force
   cp -r olddata/logos olddata/secret.key data/
   ```
   `--force` is needed when the app was already opened in step 6 (it replaces that empty start data).
   The script lists each business with its number of products, sales and users.
4. **Restart** the app and log in with your usual usernames and passwords. Then delete the `olddata` folder.

Only one business? Instead you can log in, go to ⚙ Admin → Business profile & backup → **Restore**, and
choose a backup `.db` file made on the PC.

## Backups

- Mizan makes a backup of each business once a day in `/home/appmizan/mizan/backups` and keeps 30.
- **⚙ Admin → Business profile & backup → Make and download a backup now** downloads a `.db` file of the
  business you are logged in to. It is the same kind of file the PC version makes: you can restore it online
  or on a shop PC.
- cPanel → **Backup** can also download the whole PostgreSQL database (all businesses) as one file.

## Update to a new version

1. Download the new ZIP and extract it next to the old folder.
2. Copy the new files over `/home/appmizan/mizan`, but **keep** the folders `data` and `backups`.
3. On the app page: **Run Pip Install** (`requirements-postgres.txt`) and **Restart**.
   New tables and columns are added to every business automatically.
   The first start after the update that adds Mizan Platform copies each Super Admin's username and password
   to the `/platform` login; existing businesses get no end date and no limits until you set them there.

## Keep it fast

The host stops the app when nobody has used it for a few minutes and starts it again at the next visit, so
the first page after a quiet spell is slower than the rest. Mizan starts in well under a second when nothing
changed (it only checks every business after an update, with SQLite files as with PostgreSQL), and lets browsers
keep the CSS, scripts and pictures. Pages, CSS and scripts are sent gzip-compressed (a page is about 6 KB instead of
75 KB), and the Help manual is fetched only when Help is opened. (On a VPS, the environment variable `AGINV_PG_KEEP` = `2`
also keeps database connections open between pages.) Three things in cPanel help too:

1. **Keep the app awake.** cPanel → **Cron Jobs** → add a job *Once Per Five Minutes* (`*/5 * * * *`) with
   the command
   `curl -s -o /dev/null https://appmizan.org/login`
   The app then never goes to sleep, so nobody waits for it to start.
2. **Check the account's limits.** cPanel → **Resource Usage** (CPU and Memory). If it shows the account
   hitting its CPU, memory or "entry processes" limit, the hosting plan is too small for the app: ask the
   host for more, or move to a VPS.
3. **After an update, open the site once yourself** (after **Restart**): that first start checks and updates
   every business and takes a few seconds; later starts are quick.

## Troubleshooting

| Problem | What to do |
|---|---|
| The page says *Incorrect application* / error 500 | Look at `/home/appmizan/mizan/stderr.log` (File Manager). |
| `password authentication failed` | Check user, password and database in `AGINV_DATABASE_URL`; the user must be added to the database (step 1.4). |
| `permission denied for database` | The user needs ALL PRIVILEGES on the database (PostgreSQL Databases → *Add User to Database*). |
| `the PostgreSQL driver is missing` | Run step 5 again (Run Pip Install for `requirements-postgres.txt`). |
| The log says *citext is not available* | PostgreSQL is older than 13. Mizan works, but usernames, product codes and serial numbers become case-sensitive (`Admin` and `admin` are different). Ask the host for PostgreSQL 13+ or the `citext` extension. |
| Times are a few hours off | Set `TZ` (step 4) and restart. |
| `remaining connection slots are reserved` (in stderr.log) | The PostgreSQL server has no free connections. On the app page click **Stop App**, wait one minute, then **Start App**. If it comes back, ask the host's support to check the PostgreSQL connection limit (shared servers share it with other accounts). Mizan opens and closes its connections on every page unless the environment variable `AGINV_PG_KEEP` is set; leave it out on shared hosting (on a VPS, `2` makes pages faster). If it keeps happening, use SQLite instead (see *PostgreSQL keeps running out of connections* below). |
| The first page after a quiet spell is slow | See *Keep it fast* above (Cron Job that visits the site every 5 minutes). |

Loading the demo businesses (`python demo.py`) also works here, but takes a few minutes, because a web
database answers each step over a connection instead of from a local file.

## PostgreSQL keeps running out of connections

On shared hosting the PostgreSQL server is shared with every other account, and when the other accounts use up
its connections Mizan cannot start (`remaining connection slots are reserved` in stderr.log). Mizan runs
just as well on SQLite files on the same hosting, which need no database server:

1. While the site works, log in to each business and download a backup (⚙ Admin → Business profile & backup).
2. On the app page (Setup Python App), delete the environment variable `AGINV_DATABASE_URL`, click **Save**, then
   **Restart**. Mizan now keeps its data in `/home/appmizan/mizan/data` (back up that folder).
3. Log in with `admin` / `admin123` and change the password. Restore the first business's backup on its
   Business profile & backup page. Create each other business again (⚙ Admin → Businesses), log in to it and
   restore its backup. Mizan Platform settings and payments are not in these backups: enter them again.

Later, on a VPS, `python move_to_postgres.py` moves the SQLite data to PostgreSQL.
