"""
Strato database con doppio backend.

- In LOCALE (nessuna variabile DATABASE_URL): usa SQLite, file app.db, zero dipendenze.
- In CLOUD (variabile DATABASE_URL impostata, es. su Render con Neon): usa Postgres.

Il resto dell'app usa sempre la stessa interfaccia: get_db() -> connessione con
.execute(sql, params).fetchone()/.fetchall()/.lastrowid, .commit(), .close(),
.executescript(sql). Le query si scrivono con i segnaposto "?" e questo modulo
li traduce in "%s" quando serve Postgres.
"""
import os

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = DATABASE_URL.startswith("postgres")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SQLITE_PATH = os.path.join(BASE_DIR, "app.db")

# Tipi/parole chiave che cambiano tra i due database.
PK = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
REAL = "DOUBLE PRECISION" if USE_PG else "REAL"


def backend_name():
    return "PostgreSQL (cloud)" if USE_PG else "SQLite (locale)"


# --------------------------------------------------------------------------- #
# Backend Postgres: wrapper che imita la piccola parte di API sqlite3 usata.
# --------------------------------------------------------------------------- #
class _PgCursor:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = None

    def fetchone(self):
        try:
            return self._cur.fetchone()
        except Exception:
            return None

    def fetchall(self):
        try:
            return self._cur.fetchall()
        except Exception:
            return []


class _PgConn:
    def __init__(self, dsn):
        import psycopg
        from psycopg.rows import dict_row
        self._conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=False)

    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s")
        stripped = sql.lstrip().lower()
        # Per gli INSERT recuperiamo l'id generato (equivalente di lastrowid).
        want_id = stripped.startswith("insert") and "returning" not in stripped
        if want_id:
            sql = sql.rstrip().rstrip(";") + " RETURNING id"
        cur = self._conn.cursor()
        cur.execute(sql, tuple(params))
        wrap = _PgCursor(cur)
        if want_id:
            row = wrap.fetchone()
            if row and "id" in row:
                wrap.lastrowid = row["id"]
        return wrap

    def executescript(self, script):
        cur = self._conn.cursor()
        for stmt in script.split(";"):
            if stmt.strip():
                cur.execute(stmt)
        self._conn.commit()

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_db():
    if USE_PG:
        return _PgConn(DATABASE_URL)
    import sqlite3
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn
