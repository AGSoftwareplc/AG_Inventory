"""PostgreSQL storage for hosted installs (cPanel and other web hosts). SQLite stays the default.

Turned on by the environment variable AGINV_DATABASE_URL, for example
    postgresql://user:password@localhost:5432/dbname
Each business keeps its own separate storage, as with SQLite files: one PostgreSQL *schema* per
business (shop, biz_2, ...) plus one for the platform (business list and logins), all in one database
that the host's control panel creates. The app creates the schemas itself.

The rest of the app keeps writing the SQL it writes for SQLite. A connection from this module looks
like an sqlite3 connection (execute, fetchone, rows by name or number, lastrowid, executescript,
backup) and turns the few SQLite-only parts into PostgreSQL as it goes: ? placeholders, INSERT OR
IGNORE / REPLACE, date() and friends, group_concat, two-argument max()/min(), LIKE (case-insensitive),
main./temp. table prefixes, and the table definitions in schema.sql. Constraint errors are raised as
sqlite3.IntegrityError, so the same except clauses work for both.

Backups stay SQLite files: a business's schema is copied into a .db file (the same file the PC
version makes), and a .db backup can be loaded back into a schema. move_to_postgres.py uses this
to move an existing install.
"""
import hashlib
import os
import re
import sqlite3
import sys
import threading
import time

try:
    import psycopg2
    import psycopg2.errors
    import psycopg2.extensions
    import psycopg2.extras
except ImportError:  # only needed when AGINV_DATABASE_URL is set
    psycopg2 = None

COMPAT_VERSION = '1'
_lock = threading.Lock()
_ready = {}          # url -> {'citext': bool}
_schemas = set()     # (url, schema) known to exist
_cache = {}          # (schema, sql, has_params) -> translated statement
_meta = {}           # (url, schema, table) -> (column names, primary key columns)
_idle = []           # [((url, schema), connection, time kept)], oldest first: ready to use again (connect / Connection.close)
_idle_pid = [os.getpid()]
# Connections kept open between pages, per app process (the oldest is closed first), and for how many seconds.
# Off unless AGINV_PG_KEEP is set (2 is a good value on a VPS): on shared hosting the PostgreSQL server has
# few connection slots for all its accounts, and the host keeps many quiet app processes alive, which
# would each hold their kept connections.
IDLE_MAX = int(os.environ.get('AGINV_PG_KEEP', '0') or 0)
IDLE_SECONDS = 60


def url():
    return os.environ.get('AGINV_DATABASE_URL', '').strip()


def enabled():
    return bool(url())


def schema_for(path):
    """The schema that stands for a database 'file'.

    'pg:shop' -> shop. A plain file path (tests, or a path given on the command line) gets its own
    schema named after the file and its folder, so different folders never share data."""
    path = str(path)
    if path.startswith('pg:'):
        name = path[3:]
    else:
        full = os.path.abspath(path)
        base = re.sub(r'[^a-z0-9_]', '_', os.path.splitext(os.path.basename(full))[0].lower())[:30]
        name = f"f{hashlib.md5(os.path.dirname(full).encode('utf-8')).hexdigest()[:10]}_{base}"
    if not re.fullmatch(r'[a-z_][a-z0-9_]{0,62}', name):
        raise ValueError(f'Not a usable PostgreSQL schema name: {name!r}')
    return name


# ---------------------------------------------------------------- SQLite functions written for PostgreSQL
# Installed once per database in the schema "mizan" (shared by every business, holds no data).
COMPAT_SQL = r"""
CREATE OR REPLACE FUNCTION mizan.mz_version() RETURNS text LANGUAGE sql IMMUTABLE AS $$ SELECT '__VERSION__'::text $$;

CREATE OR REPLACE FUNCTION mizan.cur_branch() RETURNS bigint LANGUAGE sql STABLE AS
$$ SELECT COALESCE(NULLIF(current_setting('mizan.branch', true), ''), '1')::bigint $$;

-- a time value with SQLite modifiers ('now', 'localtime', '+3 months', 'start of month', ...)
CREATE OR REPLACE FUNCTION mizan.mz_ts(a text[]) RETURNS timestamp LANGUAGE plpgsql STABLE AS $$
DECLARE
  t timestamp;
  m text;
  i int;
  parts text[];
BEGIN
  IF a[1] IS NULL THEN RETURN NULL; END IF;
  BEGIN
    IF lower(trim(a[1])) = 'now' THEN
      t := now() AT TIME ZONE 'UTC';
    ELSIF a[1] ~ '^\s*-?[0-9]+(\.[0-9]+)?\s*$' THEN
      t := timestamp '1970-01-01' + ((a[1]::double precision - 2440587.5) * interval '1 day');
    ELSE
      t := a[1]::timestamp;
    END IF;
  EXCEPTION WHEN others THEN
    RETURN NULL;
  END;
  FOR i IN 2 .. coalesce(array_length(a, 1), 1) LOOP
    m := lower(trim(a[i]));
    IF m IS NULL THEN RETURN NULL;
    ELSIF m = 'localtime' THEN t := t + (localtimestamp - (now() AT TIME ZONE 'UTC'));
    ELSIF m = 'utc' THEN t := t - (localtimestamp - (now() AT TIME ZONE 'UTC'));
    ELSIF m = 'start of month' THEN t := date_trunc('month', t);
    ELSIF m = 'start of year' THEN t := date_trunc('year', t);
    ELSIF m = 'start of day' THEN t := date_trunc('day', t);
    ELSIF m ~ '^weekday [0-6]$' THEN
      t := t + (((substr(m, 9)::int - extract(dow FROM t)::int + 7) % 7) * interval '1 day');
    ELSE
      parts := regexp_match(m, '^([+-]?[0-9]+(\.[0-9]+)?)\s*(day|hour|minute|second|month|year)s?$');
      IF parts IS NULL THEN RETURN NULL; END IF;
      t := t + (parts[1] || ' ' || parts[3])::interval;
    END IF;
  END LOOP;
  RETURN t;
END $$;

CREATE OR REPLACE FUNCTION mizan.mz_datetime(VARIADIC a text[]) RETURNS text LANGUAGE sql STABLE AS
$$ SELECT to_char(mizan.mz_ts(a), 'YYYY-MM-DD HH24:MI:SS') $$;
CREATE OR REPLACE FUNCTION mizan.mz_date(VARIADIC a text[]) RETURNS text LANGUAGE sql STABLE AS
$$ SELECT to_char(mizan.mz_ts(a), 'YYYY-MM-DD') $$;
CREATE OR REPLACE FUNCTION mizan.mz_time(VARIADIC a text[]) RETURNS text LANGUAGE sql STABLE AS
$$ SELECT to_char(mizan.mz_ts(a), 'HH24:MI:SS') $$;
CREATE OR REPLACE FUNCTION mizan.mz_julianday(VARIADIC a text[]) RETURNS double precision LANGUAGE sql STABLE AS
$$ SELECT extract(epoch FROM mizan.mz_ts(a))::double precision / 86400 + 2440587.5 $$;

CREATE OR REPLACE FUNCTION mizan.mz_strftime(fmt text, VARIADIC a text[]) RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  t timestamp := mizan.mz_ts(a);
  out text := '';
  i int := 1;
  c text;
BEGIN
  IF t IS NULL OR fmt IS NULL THEN RETURN NULL; END IF;
  WHILE i <= length(fmt) LOOP
    c := substr(fmt, i, 1);
    IF c = '%' AND i < length(fmt) THEN
      i := i + 1;
      c := substr(fmt, i, 1);
      out := out || CASE c
        WHEN 'Y' THEN to_char(t, 'YYYY') WHEN 'm' THEN to_char(t, 'MM') WHEN 'd' THEN to_char(t, 'DD')
        WHEN 'H' THEN to_char(t, 'HH24') WHEN 'M' THEN to_char(t, 'MI') WHEN 'S' THEN to_char(t, 'SS')
        WHEN 'j' THEN to_char(t, 'DDD') WHEN 'w' THEN extract(dow FROM t)::int::text
        WHEN 'W' THEN lpad(((extract(doy FROM t)::int - 1 + 7 - ((extract(dow FROM t)::int + 6) % 7)) / 7)::text, 2, '0')
        WHEN 's' THEN floor(extract(epoch FROM t))::bigint::text
        WHEN 'f' THEN to_char(t, 'SS.MS') WHEN '%' THEN '%'
        ELSE '%' || c END;
    ELSE
      out := out || c;
    END IF;
    i := i + 1;
  END LOOP;
  RETURN out;
END $$;

-- SQLite's round() always gives a real number
CREATE OR REPLACE FUNCTION mizan.mz_round(x double precision) RETURNS double precision LANGUAGE sql IMMUTABLE AS
$$ SELECT round(x::numeric)::double precision $$;
CREATE OR REPLACE FUNCTION mizan.mz_round(x double precision, d integer) RETURNS double precision LANGUAGE sql IMMUTABLE AS
$$ SELECT round(x::numeric, d)::double precision $$;

-- printf('%g', x): a number without needless zeros
CREATE OR REPLACE FUNCTION mizan.mz_printf(fmt text, x double precision) RETURNS text LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN x IS NULL THEN '' WHEN x = trunc(x) AND abs(x) < 1e15 THEN trunc(x)::bigint::text
          ELSE rtrim(rtrim(round(x::numeric, 6)::text, '0'), '.') END $$;
"""


def _raw_connect():
    if psycopg2 is None:
        raise RuntimeError('AGINV_DATABASE_URL is set but the PostgreSQL driver is missing. '
                           'Run: pip install psycopg2-binary')
    con = psycopg2.connect(url())
    con.autocommit = True
    return con


def _setup(raw):
    """Once per database and app start: the mizan schema with the SQLite functions, and citext."""
    u = url()
    if u in _ready:
        return _ready[u]
    with _lock:
        if u in _ready:
            return _ready[u]
        cur = raw.cursor()
        cur.execute('SELECT pg_advisory_lock(7714001)')
        try:
            cur.execute('CREATE SCHEMA IF NOT EXISTS mizan')
            try:
                cur.execute('SELECT mizan.mz_version()')
                have = cur.fetchone()[0]
            except psycopg2.Error:
                have = None
            if have != COMPAT_VERSION:
                cur.execute(COMPAT_SQL.replace('__VERSION__', COMPAT_VERSION))
            cur.execute("SELECT 1 FROM pg_type WHERE typname='citext'")
            if not cur.fetchone():
                try:  # PostgreSQL 13+ lets the database's own user add it
                    cur.execute('CREATE EXTENSION IF NOT EXISTS citext SCHEMA mizan')
                except psycopg2.Error:
                    pass
            cur.execute("SELECT 1 FROM pg_type WHERE typname='citext'")
            citext = bool(cur.fetchone())
            if not citext:
                sys.stderr.write('Mizan: the PostgreSQL extension citext is not available, so usernames, product codes '
                                 'and serial numbers are case-sensitive. Use PostgreSQL 13 or newer, or ask the host '
                                 'to add citext.\n')
        finally:
            cur.execute('SELECT pg_advisory_unlock(7714001)')
        _ready[u] = {'citext': citext}
        return _ready[u]


def _tz_offset():
    """The computer's local time offset, so 'localtime' in SQL matches Python's datetime.now()."""
    off = time.localtime().tm_gmtoff // 60
    return f"{'+' if off >= 0 else '-'}{abs(off) // 60:02d}:{abs(off) % 60:02d}"


def _num(value, cur):
    """NUMERIC results (sums of whole numbers) come back as int, like SQLite; others as float."""
    if value is None:
        return None
    return int(value) if '.' not in value else float(value)


if psycopg2 is not None:
    NUM = psycopg2.extensions.new_type((1700,), 'MZ_NUMERIC', _num)
    psycopg2.extensions.register_type(NUM)


def _session_sql(schema):
    return f'''SET search_path TO "{schema}", mizan, public; SET TIME ZONE INTERVAL '{_tz_offset()}' HOUR TO MINUTE'''


def connect(path):
    """A connection to one business's schema. Connections are reused: opening a new one (log-in to the
    database server and a new server process) costs more than most pages of the app."""
    schema = schema_for(path)
    key = (url(), schema)
    if _idle_pid[0] != os.getpid():  # a new process (a server that forks): never share the parent's connections
        _idle.clear()
        _idle_pid[0] = os.getpid()
    while True:
        raw = None
        with _lock:
            stale = _drop_stale()
            for i in range(len(_idle) - 1, -1, -1):
                if _idle[i][0] == key:
                    raw = _idle.pop(i)[1]
                    break
        for c in stale:
            _close(c)
        if raw is None:
            break
        try:  # also checks that the server did not close it while it waited
            raw.cursor().execute(_session_sql(schema))
            return Connection(raw, schema, _ready[key[0]]['citext'])
        except psycopg2.Error:
            _close(raw)
    raw = _raw_connect()
    info = _setup(raw)
    cur = raw.cursor()
    if key not in _schemas:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        _schemas.add(key)
    cur.execute(_session_sql(schema))
    return Connection(raw, schema, info['citext'])


def _close(raw):
    try:
        raw.close()
    except psycopg2.Error:
        pass


def _drop_stale():
    """(Under _lock) take kept connections that waited too long out of the list; the caller closes them."""
    now = time.monotonic()
    stale = [c for _k, c, t in _idle if now - t > IDLE_SECONDS]
    if stale:
        _idle[:] = [e for e in _idle if now - e[2] <= IDLE_SECONDS]
    return stale


def _release(raw, schema):
    """Keep a closed Connection's database connection for the next request, clean: no open transaction,
    no temporary views (the reports make their own), the branch setting cleared."""
    if IDLE_MAX <= 0:
        _close(raw)
        return
    try:
        if raw.closed:
            return
        if raw.status != psycopg2.extensions.STATUS_READY:
            raw.rollback()
        raw.cursor().execute("DISCARD TEMP; SELECT set_config('mizan.branch', '', false)")
    except psycopg2.Error:
        _close(raw)
        return
    with _lock:
        _idle.append(((url(), schema), raw, time.monotonic()))
        gone = _drop_stale()
        while len(_idle) > IDLE_MAX:
            gone.append(_idle.pop(0)[1])
    for c in gone:
        _close(c)


def close_idle(schema=None):
    """Close the kept connections (of one schema, or all)."""
    with _lock:
        gone = [e[1] for e in _idle if schema is None or e[0][1] == schema]
        _idle[:] = [e for e in _idle if not (schema is None or e[0][1] == schema)]
    for c in gone:
        _close(c)


def schema_exists(path):
    raw = _raw_connect()
    try:
        cur = raw.cursor()
        cur.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s', (schema_for(path),))
        return bool(cur.fetchone())
    finally:
        raw.close()


def drop(path):
    schema = schema_for(path)
    close_idle(schema)
    raw = _raw_connect()
    try:
        raw.cursor().execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        raw.close()
    _schemas.discard((url(), schema))
    for k in [k for k in _meta if k[1] == schema]:
        _meta.pop(k, None)


# ---------------------------------------------------------------- rows and cursors like sqlite3
class Data(str):
    """Text read from a database (names, notes, statuses...). Behaves exactly like str; pages mark it so
    the Amharic translation (i18n.py) never changes what users typed."""
    __slots__ = ()


def data_row(cursor, values):
    """sqlite3 row factory: like sqlite3.Row, with its text values as Data."""
    return sqlite3.Row(cursor, tuple(Data(v) if v.__class__ is str else v for v in values))


class Row:
    """A result row like sqlite3.Row: row[0], row['name'] (any case), keys(), dict(row)."""
    __slots__ = ('_values', '_names', '_index')

    def __init__(self, values, names, index):
        self._values = tuple(Data(v) if v.__class__ is str else v for v in values)
        self._names, self._index = names, index

    def __getitem__(self, k):
        if isinstance(k, str):
            try:
                k = self._index[k.lower()]
            except KeyError:
                raise IndexError('No item with that key') from None
        return self._values[k]

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __eq__(self, other):
        return isinstance(other, Row) and self._values == other._values and self._names == other._names

    __hash__ = None

    def __repr__(self):
        return f'<Row {dict(zip(self._names, self._values))}>'

    def keys(self):
        return list(self._names)


class Cursor:
    def __init__(self, cur=None, rows=None, lastrowid=None):
        self._cur, self._rows, self.lastrowid = cur, rows, lastrowid
        self.rowcount = cur.rowcount if cur is not None else -1
        names = []
        if cur is not None and cur.description:
            names = [d.name for d in cur.description]
        elif rows:
            names = list(rows[0].keys())
        self._names = names
        self._index = {}
        for i, n in enumerate(names):
            self._index.setdefault(n.lower(), i)
        self.description = [(n, None, None, None, None, None, None) for n in names] or None

    def _row(self, t):
        return None if t is None else Row(t, self._names, self._index)

    def fetchone(self):
        if self._rows is not None:
            return self._rows.pop(0) if self._rows else None
        if self._cur is None or self._cur.description is None:
            return None
        return self._row(self._cur.fetchone())

    def fetchall(self):
        if self._rows is not None:
            out, self._rows = self._rows, []
            return out
        if self._cur is None or self._cur.description is None:
            return []
        return [self._row(t) for t in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        pass


# ---------------------------------------------------------------- SQL translation
_LIT = re.compile(r"'(?:[^']|'')*'")
_FUNCS = re.compile(r'\b(group_concat|max|min|date|datetime|time|strftime|julianday|round|printf|ifnull)\s*\(', re.I)


def _args(s, start):
    """Split the arguments of the call whose '(' is at s[start-1]; returns (args, index after ')')."""
    depth, i, cur, out = 0, start, start, []
    while i < len(s):
        ch = s[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            if depth == 0:
                out.append(s[cur:i])
                return out, i + 1
            depth -= 1
        elif ch == ',' and depth == 0:
            out.append(s[cur:i])
            cur = i + 1
        i += 1
    raise ValueError('Unbalanced brackets in SQL')


def _calls(s, lits):
    """Rewrite SQLite functions inside a statement (string literals already masked)."""
    out, pos = [], 0
    while True:
        m = _FUNCS.search(s, pos)
        if not m:
            out.append(s[pos:])
            return ''.join(out)
        name = m.group(1).lower()
        prev = s[:m.start()].rstrip()
        if prev.endswith('.'):  # a column like x.date( - not a function
            out.append(s[pos:m.end()])
            pos = m.end()
            continue
        args, end = _args(s, m.end())
        args = [_calls(a, lits) for a in args]
        out.append(s[pos:m.start()])
        if name in ('max', 'min'):
            fn = name.upper() if len(args) == 1 else ('GREATEST' if name == 'max' else 'LEAST')
            out.append(f"{fn}({','.join(args)})")
        elif name == 'group_concat':
            a0 = args[0].strip()
            distinct = ''
            if a0.upper().startswith('DISTINCT '):
                distinct, a0 = 'DISTINCT ', a0[9:]
            sep = args[1] if len(args) > 1 else "','"
            out.append(f'string_agg({distinct}CAST({a0} AS TEXT), {sep})')
        elif name == 'ifnull':
            out.append(f"COALESCE({','.join(args)})")
        elif name == 'round':
            out.append(f"mz_round(CAST({args[0]} AS DOUBLE PRECISION){''.join(', CAST(' + a + ' AS INTEGER)' for a in args[1:])})")
        elif name == 'printf':
            out.append(f"mz_printf({args[0]}, CAST({args[1]} AS DOUBLE PRECISION))")
        elif name == 'date' and len(args) == 1 and not re.fullmatch(r'\s*\x00\d+\x00\s*', args[0]):
            out.append(f'left(CAST({args[0]} AS TEXT), 10)')  # date(column): the day part of a stored date/time
        else:
            first = ''
            if name == 'strftime':
                first, args = args[0] + ', ', args[1:]
            out.append(f"mz_{name}({first}{', '.join('CAST(' + a + ' AS TEXT)' for a in args)})")
        pos = end


def _ddl(s, citext):
    """SQLite column types -> PostgreSQL (statements that create or change tables)."""
    s = re.sub(r'\bINTEGER\s+PRIMARY\s+KEY\b', 'BIGSERIAL PRIMARY KEY', s, flags=re.I)
    s = re.sub(r'\bINTEGER\b', 'BIGINT', s, flags=re.I)
    s = re.sub(r'\bTEXT\b([^,\n]*?)\s*COLLATE\s+NOCASE', (r'CITEXT\1' if citext else r'TEXT\1'), s, flags=re.I)
    s = re.sub(r'(\bREFERENCES\s+\w+\s*\([\w\s,]+\))', r'\1 DEFERRABLE', s, flags=re.I)
    s = re.sub(r'\bAUTOINCREMENT\b', '', s, flags=re.I)
    return s


def translate(sql, schema, has_params, citext=True):
    key = (schema, sql, has_params, citext)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    lits = []

    def mask(m):
        lits.append(m.group(0))
        return f'\x00{len(lits) - 1}\x00'

    s = _LIT.sub(mask, sql)
    head = s.lstrip()[:40].upper()
    suffix = ''
    m = re.match(r'\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+(\w+)\s*(\(([^)]*)\))?', s, re.I)
    if m:
        s = s[:m.start()] + 'INSERT INTO ' + s[m.start(2):]
        if m.group(1).upper() == 'IGNORE':
            suffix = ' ON CONFLICT DO NOTHING'
        else:
            cols = [c.strip() for c in (m.group(4) or '').split(',') if c.strip()]
            suffix = ('REPLACE', m.group(2), cols)
    if re.match(r'(CREATE\s+(TEMP\w*\s+)?TABLE|ALTER\s+TABLE)\b', head):
        s = _ddl(s, citext)
    s = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', s, flags=re.I)
    s = re.sub(r'\bCREATE\s+TEMP(ORARY)?\s+VIEW\s+IF\s+NOT\s+EXISTS\b', 'CREATE OR REPLACE TEMP VIEW', s, flags=re.I)
    s = re.sub(r'\bmain\.', f'"{schema}".', s)
    s = re.sub(r'\btemp\.', 'pg_temp.', s)
    s = re.sub(r'\bNOT\s+LIKE\b', 'NOT ILIKE', s, flags=re.I)
    s = re.sub(r'(?<!NOT )\bLIKE\b', 'ILIKE', s, flags=re.I)
    s = re.sub(r'\bBEGIN\s+(IMMEDIATE|EXCLUSIVE|DEFERRED)\b', 'BEGIN', s, flags=re.I)
    s = _calls(s, lits)
    if has_params:
        s = s.replace('%', '%%').replace('?', '%s')
    s = s.rstrip().rstrip(';')

    def unmask(m):
        lit = lits[int(m.group(1))]
        return lit.replace('%', '%%') if has_params else lit

    out = (re.sub(r'\x00(\d+)\x00', unmask, s), suffix)
    if len(_cache) > 5000:
        _cache.clear()
    _cache[key] = out
    return out


def _script_statements(script):
    """Split a script like schema.sql into statements (comments dropped; no ; inside its strings)."""
    lines = []
    for ln in script.splitlines():
        cut = ln.find('--')
        if cut >= 0 and ln[:cut].count("'") % 2 == 0:
            ln = ln[:cut]
        lines.append(ln)
    return [st.strip() for st in '\n'.join(lines).split(';') if st.strip()]


# ---------------------------------------------------------------- the connection
class Connection:
    """Enough of sqlite3.Connection for this app, on PostgreSQL."""

    row_factory = None

    def __init__(self, raw, schema, citext):
        self.raw, self.schema, self.citext = raw, schema, citext
        self._branch_fn, self._branch = None, None

    # -- table facts
    def _table(self, table):
        """(column names, primary key columns) of one of this schema's tables; ([], []) if there is none."""
        key = (url(), self.schema, table.lower())
        if key not in _meta:
            cur = self.raw.cursor()
            cur.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s '
                        'ORDER BY ordinal_position', (self.schema, table.lower()))
            cols = [r[0] for r in cur.fetchall()]
            if not cols:
                return [], []
            cur.execute('SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid AND '
                        'a.attnum = ANY(i.indkey) WHERE i.indrelid=%s::regclass AND i.indisprimary',
                        (f'"{self.schema}"."{table.lower()}"',))
            _meta[key] = (cols, [r[0] for r in cur.fetchall()])
        return _meta[key]

    def _forget(self):
        for k in [k for k in _meta if k[1] == self.schema]:
            _meta.pop(k, None)

    def create_function(self, name, nargs, fn, **_kw):
        if name == 'cur_branch':
            self._branch_fn = fn

    def _sync_branch(self, cur):
        if self._branch_fn is None:
            return
        b = str(self._branch_fn() or 1)
        if b != self._branch:
            cur.execute("SELECT set_config('mizan.branch', %s, false)", (b,))
            self._branch = b

    def _pragma(self, sql):
        m = re.match(r'\s*PRAGMA\s+(?:main\.)?table_info\s*\(\s*(\w+)\s*\)', sql, re.I)
        if not m:
            return Cursor(rows=[])  # foreign_keys, journal_mode: nothing to do
        cols, _pk = self._table(m.group(1))
        idx = {'name': 0}
        return Cursor(rows=[Row((c,), ['name'], idx) for c in cols])

    def execute(self, sql, params=()):
        if re.match(r'\s*PRAGMA\b', sql, re.I):
            return self._pragma(sql)
        params = tuple(params) if params is not None else ()
        cur = self.raw.cursor()
        word = sql.lstrip()[:8].upper()
        if word.startswith('BEGIN'):
            cur.execute('BEGIN')
            # one writer at a time per business, like SQLite's BEGIN IMMEDIATE
            cur.execute('SELECT pg_advisory_xact_lock(%s)', (int(hashlib.md5(self.schema.encode()).hexdigest()[:15], 16),))
            return Cursor(cur)
        if re.match(r'\s*SELECT\s+1\s+FROM\s+sqlite_master\s+WHERE\s+name\s*=', sql, re.I):
            name = re.search(r"name\s*=\s*'(\w+)'", sql).group(1)
            return Cursor(rows=[Row((1,), ['1'], {'1': 0})] if self._table(name)[0] else [])
        pg, suffix = translate(sql, self.schema, bool(params), self.citext)
        returning = False
        table = None
        if word.startswith('INSERT'):
            table = re.match(r'\s*INSERT\s+INTO\s+(\w+)', pg, re.I).group(1)
            cols, pk = self._table(table)
            if isinstance(suffix, tuple):  # INSERT OR REPLACE
                upd = [c for c in suffix[2] if c.lower() not in pk]
                suffix = (f" ON CONFLICT ({', '.join(pk)}) DO " +
                          (f"UPDATE SET {', '.join(f'{c}=EXCLUDED.{c}' for c in upd)}" if upd else 'NOTHING'))
            if 'id' in cols and ' RETURNING ' not in pg.upper():
                returning = True
            pg = pg + suffix + (' RETURNING id' if returning else '')
        self._sync_branch(cur)
        try:
            cur.execute(pg, params if params else None)
        except psycopg2.IntegrityError as e:
            raise sqlite3.IntegrityError(str(e).strip()) from e
        except psycopg2.Error as e:
            raise sqlite3.OperationalError(f'{str(e).strip()}\nSQL: {pg}') from e
        lastrowid = None
        if returning:
            r = cur.fetchone()
            lastrowid = r[0] if r else None
            given = re.match(r'\s*INSERT\s+INTO\s+\w+\s*\(([^)]*)\)', pg, re.I)
            if given and 'id' in [c.strip().lower() for c in given.group(1).split(',')]:
                self._fix_sequence(cur, table)  # an id was given: the next automatic id comes after it
            return Cursor(None, rows=[], lastrowid=lastrowid)
        if word.startswith(('CREATE', 'ALTER', 'DROP')):
            self._forget()
        return Cursor(cur, lastrowid=lastrowid)

    def _fix_sequence(self, cur, table):
        cur.execute(f"SELECT setval(pg_get_serial_sequence('\"{self.schema}\".{table}', 'id'), "
                    f'COALESCE((SELECT MAX(id) FROM "{self.schema}".{table}), 0) + 1, false)')

    def executemany(self, sql, seq):
        last = None
        for params in seq:
            last = self.execute(sql, params)
        return last or Cursor(rows=[])

    def executescript(self, script):
        cur = self.raw.cursor()
        todo = [translate(st, self.schema, False, self.citext)[0] for st in _script_statements(script)
                if not st.upper().startswith('PRAGMA')]
        while todo:  # SQLite lets a table refer to one defined further down; PostgreSQL needs that one first
            later = []
            for pg in todo:
                try:
                    cur.execute(pg)
                except psycopg2.errors.UndefinedTable:
                    later.append(pg)
            if len(later) == len(todo):
                cur.execute(later[0])  # no progress: show the real error
            todo = later
        self._forget()
        return Cursor(rows=[])

    def commit(self):
        pass

    def rollback(self):
        if self.raw.status != psycopg2.extensions.STATUS_READY:
            self.raw.rollback()

    def close(self):
        raw, self.raw = self.raw, None
        if raw is not None:
            _release(raw, self.schema)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    # -- backups: a business's schema to an SQLite file and back
    def tables(self):
        cur = self.raw.cursor()
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND "
                    "table_type='BASE TABLE' ORDER BY table_name", (self.schema,))
        return [r[0] for r in cur.fetchall()]

    def backup(self, target):
        """Copy this schema into an (empty) SQLite database, which then is a normal Mizan .db file."""
        import core
        target.row_factory = sqlite3.Row
        names = self.tables()
        if 'businesses' in names:
            target.executescript(core.PLATFORM_SCHEMA)
        else:
            core.create_sqlite_tables(target)
        have = {r[0] for r in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        target.commit()
        target.execute('PRAGMA foreign_keys = OFF')  # tables are filled in name order
        cur = self.raw.cursor()
        for t in names:
            if t not in have:
                continue
            tcols = [r[1] for r in target.execute(f'PRAGMA table_info({t})')]
            cols = [c for c in self._table(t)[0] if c in tcols]
            cur.execute(f'SELECT {", ".join(cols)} FROM "{self.schema}".{t}')
            target.execute(f'DELETE FROM {t}')
            target.executemany(f'INSERT INTO {t}({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                               cur.fetchall())
        target.commit()

    def load_sqlite(self, src_path):
        """Replace everything in this schema with the data of a Mizan SQLite file (a backup or a PC install).
        Tables and columns the file does not have stay empty or get their default values."""
        src = sqlite3.connect(src_path)
        try:
            have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            names = [t for t in self.tables() if t in have]
            cur = self.raw.cursor()
            cur.execute('BEGIN')
            try:
                cur.execute('SET CONSTRAINTS ALL DEFERRED')
                if names:
                    cur.execute('TRUNCATE ' + ', '.join(f'"{self.schema}".{t}' for t in names) + ' RESTART IDENTITY')
                for t in names:
                    scols = [r[1] for r in src.execute(f'PRAGMA table_info({t})')]
                    cols = [c for c in self._table(t)[0] if c in scols]
                    rows = src.execute(f'SELECT {", ".join(cols)} FROM {t}').fetchall()
                    if rows:
                        psycopg2.extras.execute_values(
                            cur, f'INSERT INTO "{self.schema}".{t}({", ".join(cols)}) VALUES %s', rows, page_size=500)
                    if 'id' in cols:
                        self._fix_sequence(cur, t)
                cur.execute('COMMIT')
            except BaseException:
                cur.execute('ROLLBACK')
                raise
        finally:
            src.close()
