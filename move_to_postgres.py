"""Move an existing Mizan install (SQLite files) into PostgreSQL, once.

Every business keeps its own separate place: business 1 goes to the schema "shop", business N to
"biz_N", and the business list and logins to "platform". The SQLite files are only read, never changed.

    Linux / cPanel terminal:
        export AGINV_DATABASE_URL='postgresql://appmizan_mizan_user:PASSWORD@localhost:5432/appmizan_mizan_db'
        python move_to_postgres.py /path/to/old/data
    Windows (Command Prompt):
        set AGINV_DATABASE_URL=postgresql://USER:PASSWORD@SERVER:5432/DBNAME
        python move_to_postgres.py data

The folder is the one that holds platform.db, shop.db and biz-*.db (default: data next to this file).
Add --force to replace data that is already in PostgreSQL.
Copy the folders data/logos (business logos) and data/secret.key to the new place as well.
"""
import os
import sqlite3
import sys

import core
import pgdb


def main(argv):
    force = '--force' in argv
    args = [a for a in argv if a != '--force']
    folder = os.path.abspath(args[0] if args else os.path.join(core.BASE_DIR, 'data'))
    if not pgdb.enabled():
        sys.exit('Set AGINV_DATABASE_URL first (see the top of this file).')
    platform_file = os.path.join(folder, 'platform.db')
    if not os.path.exists(platform_file):
        sys.exit(f'{platform_file} was not found. Start Mizan once on this computer (it creates the file), '
                 'or give the folder that holds platform.db.')
    src = sqlite3.connect(platform_file)
    src.row_factory = sqlite3.Row
    businesses = src.execute('SELECT * FROM businesses ORDER BY id').fetchall()
    src.close()

    pcon = core.connect('pg:platform')
    pcon.executescript(core.PLATFORM_SCHEMA)
    if pcon.execute('SELECT 1 FROM businesses LIMIT 1').fetchone() and not force:
        sys.exit('PostgreSQL already holds Mizan data. Nothing was changed. '
                 'Run again with --force to replace it with the data from the files.')

    targets = {}
    for b in businesses:
        path = b['db_file'] if os.path.isabs(b['db_file']) else os.path.join(folder, b['db_file'])
        if not os.path.exists(path):
            sys.exit(f"The data file of {b['name']} ({path}) was not found. Nothing was changed.")
        targets[b['id']] = (b, path, 'pg:shop' if b['id'] == 1 else f"pg:biz_{b['id']}")

    for b, path, target in targets.values():
        print(f"{b['code']} {b['name']}: {os.path.basename(path)} -> schema {target[3:]} ...", flush=True)
        core.init_db(target, seed_starters=False)       # the tables, as they are now
        con = core.connect(target)
        try:
            con.load_sqlite(path)
        finally:
            con.close()
        core.init_db(target, seed_starters=False)       # data from an older version is brought up to date
        con = core.connect(target)
        n = {t: con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('products', 'sales', 'users')}
        con.close()
        print(f"   done: {n['products']} products, {n['sales']} sales, {n['users']} users", flush=True)

    pcon.load_sqlite(platform_file)
    for bid, (_b, _path, target) in targets.items():
        pcon.execute('UPDATE businesses SET db_file=? WHERE id=?', (target, bid))
    pcon.close()
    print(f'All {len(targets)} business(es) are now in PostgreSQL. Start Mizan with AGINV_DATABASE_URL set.')


if __name__ == '__main__':
    main(sys.argv[1:])
