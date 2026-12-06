# Mizan Smart Business on an Ubuntu server

Runs Mizan as its own service on port **4080**, next to other apps, without touching them.
Ubuntu 22.04 or newer (Python 3.10+). Nothing else needs installing for the newer features:
proposal PDFs, Excel import and export, serial numbers and warranty all work with what the script installs.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/AGSoftwareplc/AG_Inventory/main/deploy/ubuntu/install.sh -o ag-install.sh
sudo bash ag-install.sh --check   # looks only, changes nothing
sudo bash ag-install.sh           # installs and starts it
```

If the repository is private, `curl` can't download the script: clone the repository with your GitHub login
(`git clone https://github.com/AGSoftwareplc/AG_Inventory.git`) and run `sudo bash AG_Inventory/deploy/ubuntu/install.sh`.

Then open `http://<server-ip>:4080` and log in as `admin` / `admin123`. The app comes with one sample login for
every role (Manager, Sales Attendant, Cashier, Inventory Manager, Purchaser, Accountant, Viewer, Pharmacist); the list
with passwords is in the main [README](../../README.md#start). **Change all their passwords straight away**, or delete
the ones you don't need, in **⚙ Admin → Users**. Then enter the shop name, address and logo in
**⚙ Admin → Business profile & backup**.

## What it creates (and nothing else)

| Item | Where |
|---|---|
| System user (no login) | `aginv` |
| Code, venv, data, backups | `/opt/ag-inventory` (data in `data/`, backups in `backups/`) |
| Service | `ag-inventory.service` (starts at boot, restarts if it crashes) |
| Firewall | `allow 4080/tcp`, only if ufw is already on |

It stops with "Nothing was changed" if port 4080 is taken, or if `/opt/ag-inventory` or a user `aginv`
already exist for something else. It never restarts other services, edits nginx/apache, upgrades other
packages, or switches a firewall on. To use another port: `sudo AGINV_PORT=4081 bash ag-install.sh`
(use the same setting again when you update).

## Update to a new version

```bash
sudo bash /opt/ag-inventory/deploy/ubuntu/install.sh --check   # optional: see what it will do
sudo bash /opt/ag-inventory/deploy/ubuntu/install.sh
```

The same script updates: it gets the new code with `git pull`, updates the Python packages, backs up all data to
`/opt/ag-inventory/backups/server/<date-time>`, and restarts only Mizan's own service. The databases are upgraded
automatically on start; `data/` and `backups/` are kept. Tell users to reload the page (F5).

**After an update, check:**

- **New sample logins.** When a version adds roles, the update creates their sample logins with the starter
  passwords (for example `manager` / `manager123`, `cashdesk`, `purchaser`, `accountant`, `viewer`, `pharmacist`).
  Existing users are not changed. Change the new passwords or delete those logins in **⚙ Admin → Users**.
- **New menus.** *Projects & orders* (projects, proposals with PDF, orders, stock issued to a job),
  *Check serial / warranty*, and *Deduct stock* on the adjust stock page. Give users the rights they need in
  **⚙ Admin → Role permissions**.

## Demo data (optional)

Three demo businesses (supermarket, electronics shop, pharmacy; logins such as `selam.admin`, password `demo123`)
for showing the app to customers. Your own shop's data is never changed and the app can keep running:

```bash
cd /opt/ag-inventory
sudo -u aginv .venv/bin/python demo.py            # load, or reset to fresh demo data up to today
sudo -u aginv .venv/bin/python demo.py --remove   # delete the demo businesses again
```

## Everyday commands

```bash
sudo systemctl status ag-inventory      # is it running?
sudo systemctl restart ag-inventory     # restart (only Mizan)
sudo journalctl -u ag-inventory -f      # live log
sudo -u aginv /opt/ag-inventory/.venv/bin/python /opt/ag-inventory/server/backup_all.py   # back up all data now
sudo bash /opt/ag-inventory/deploy/ubuntu/uninstall.sh  # remove the service (data kept)
```

**Backups.** The app saves a daily copy of each business in `backups/`. `server/backup_all.py` copies everything in
`data/` (every business, `platform.db`, logos and the login key) to `backups/server/<date-time>` and keeps the newest 30;
it is safe while the app runs. To run it every night, add this line with `sudo crontab -u aginv -e`:

```text
0 23 * * * /opt/ag-inventory/.venv/bin/python /opt/ag-inventory/server/backup_all.py
```

Keep a copy away from the server too, for example `sudo rsync -a /opt/ag-inventory/backups/server/ /mnt/usb/mizan/`.

**Restore everything from a server backup:** `sudo systemctl stop ag-inventory`, move `/opt/ag-inventory/data` aside
(`sudo mv /opt/ag-inventory/data /opt/ag-inventory/data-old`), copy the backup folder in as `data`
(`sudo cp -a /opt/ag-inventory/backups/server/<date-time> /opt/ag-inventory/data`), then
`sudo systemctl start ag-inventory`. To restore one business only, use **⚙ Admin → Business profile & backup → Restore**.
