"""Small DB-API compatibility boundary for the existing parameterized SQL.

SQLite is local mode; PostgreSQL is selected explicitly with a connection URL.
No silent fallback to another database is permitted on connection failure.
"""
import atexit
import logging
from pathlib import Path
import re
import sqlite3
import urllib.parse

logger = logging.getLogger("storage_connection")


class UncertainWriteOutcomeError(RuntimeError):
    """Raised when a PostgreSQL connection drops during a write or active write transaction.

    The statement is NOT blindly retried because the server may have already
    committed the mutation before the acknowledgement was lost.
    """


class Row(dict):
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


class Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    @property
    def rowcount(self):
        return self.cursor.rowcount

    @property
    def description(self):
        return getattr(self.cursor, "description", None)

    def fetchone(self):
        row = self.cursor.fetchone()
        return Row(row) if row is not None else None

    def fetchall(self):
        return [Row(row) for row in self.cursor.fetchall()]


_pg_pools = {}


def close_pg_pools(location=None):
    """Close cached PostgreSQL pools (for clean shutdown or connection-recovery tests)."""
    global _pg_pools
    if location is not None:
        clean_loc, _ = Connection._extract_pg_schema(location)
        keys = [location, clean_loc]
    else:
        keys = list(_pg_pools.keys())
    for k in keys:
        pool = _pg_pools.pop(k, None)
        if pool is None:
            continue
        try:
            if hasattr(pool, "closeall"):
                pool.closeall()
            elif hasattr(pool, "close"):
                pool.close()
        except Exception:
            pass


def _cleanup_pg_pools():
    close_pg_pools()


atexit.register(_cleanup_pg_pools)


class _ConnectionCursorProxy:
    """Thin DB-API cursor proxy delegating through ``Connection.execute``."""

    def __init__(self, connection: "Connection"):
        self._conn = connection
        self._last_cursor = None

    @property
    def rowcount(self):
        return self._last_cursor.rowcount if self._last_cursor is not None else -1

    @property
    def description(self):
        return self._last_cursor.description if self._last_cursor is not None else None

    def execute(self, sql, params=()):
        self._last_cursor = self._conn.execute(sql, params)
        return self._last_cursor

    def executemany(self, sql, params_seq=()):
        self._last_cursor = self._conn.executemany(sql, params_seq)
        return self._last_cursor

    def fetchone(self):
        return self._last_cursor.fetchone() if self._last_cursor is not None else None

    def fetchall(self):
        return self._last_cursor.fetchall() if self._last_cursor is not None else []


class Connection:
    @classmethod
    def open(cls, location, dialect=None):
        """Open a SQLite or PostgreSQL connection, inferring dialect from ``location``."""
        inferred = dialect or (
            "postgresql"
            if str(location).startswith(("postgresql://", "postgres://"))
            else "sqlite"
        )
        return cls(location, inferred)

    @staticmethod
    def _extract_pg_schema(location: str):
        """Extract optional ``artemis_schema`` query param for PgBouncer-safe search_path."""
        parsed = urllib.parse.urlsplit(str(location))
        q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        schema_vals = q.pop("artemis_schema", None)
        if not schema_vals:
            return str(location), None
        schema = str(schema_vals[0]).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
            raise ValueError(f"Invalid PostgreSQL schema identifier: {schema!r}")
        clean_query = urllib.parse.urlencode(q, doseq=True)
        clean_dsn = urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, clean_query, parsed.fragment)
        )
        return clean_dsn, schema

    def __init__(self, location, dialect):
        self.dialect = dialect
        self.location = location
        self._pool = None
        self._pool_kind = None
        self._pg_schema = None
        self._has_uncommitted_write = False
        self._discarded = False
        if dialect == "postgresql":
            clean_dsn, schema = self._extract_pg_schema(location)
            self._pg_dsn = clean_dsn
            self._pg_schema = schema
            self.raw = self._get_live_pg_connection(clean_dsn)
            self._apply_pg_schema()
        else:
            loc_str = str(location)
            if loc_str != ":memory:":
                loc_path = Path(loc_str)
                if loc_path.parent:
                    loc_path.parent.mkdir(parents=True, exist_ok=True)
                loc_str = str(loc_path)
            self.raw = sqlite3.connect(loc_str, check_same_thread=False, timeout=15)
            self.raw.row_factory = sqlite3.Row
            if loc_str != ":memory:":
                self.raw.execute("PRAGMA journal_mode=WAL")
            self.raw.execute("PRAGMA foreign_keys=ON")

    def _apply_pg_schema(self):
        if self.dialect == "postgresql" and self._pg_schema:
            if hasattr(self.raw, "cursor"):
                cur = self.raw.cursor()
                cur.execute(f'SET search_path TO "{self._pg_schema}"')
            else:
                self.raw.execute(f'SET search_path TO "{self._pg_schema}"')

    def cursor(self):
        """Return a dialect-aware cursor proxy compatible with ``conn.cursor().execute(...)``."""
        return _ConnectionCursorProxy(self)

    def _put_pool_conn(self, raw_conn, close: bool = False):
        if self._pool is None or raw_conn is None:
            return
        if self._pool_kind == "psycopg_pool":
            if close:
                try:
                    raw_conn.close()
                except Exception:
                    pass
            try:
                self._pool.putconn(raw_conn)
            except Exception:
                pass
        else:
            try:
                self._pool.putconn(raw_conn, close=close)
            except Exception:
                pass

    def _get_live_pg_connection(self, location: str):
        """Acquires a validated, active PostgreSQL connection with keepalives and automatic stale discard."""
        global _pg_pools
        driver_available = False
        last_exc = None

        # 1. Try psycopg_pool (psycopg3)
        try:
            from psycopg_pool import ConnectionPool
            from psycopg.rows import dict_row
            driver_available = True
            if location not in _pg_pools:
                _pg_pools[location] = ConnectionPool(
                    conninfo=location, min_size=1, max_size=10, open=True,
                    kwargs={"row_factory": dict_row, "connect_timeout": 10}
                )
            self._pool = _pg_pools[location]
            self._pool_kind = "psycopg_pool"
            return self._pool.getconn()
        except ImportError:
            pass
        except Exception as exc:
            last_exc = exc

        # 2. Try psycopg2 with ThreadedConnectionPool + TCP keepalives + liveness check
        try:
            from psycopg2.pool import ThreadedConnectionPool
            from psycopg2.extras import RealDictCursor
            driver_available = True
            if location not in _pg_pools:
                _pg_pools[location] = ThreadedConnectionPool(
                    minconn=1,
                    maxconn=10,
                    dsn=location,
                    connect_timeout=10,
                    cursor_factory=RealDictCursor,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=3,
                )
            self._pool = _pg_pools[location]
            self._pool_kind = "psycopg2"

            # Fetch active pooled connection without blocking network ping overhead
            for _ in range(3):
                conn = self._pool.getconn()
                if getattr(conn, "closed", 0) != 0:
                    try:
                        self._pool.putconn(conn, close=True)
                    except Exception:
                        pass
                    continue
                return conn

            # If all connections in pool were stale, recreate pool once
            try:
                self._pool.closeall()
            except Exception:
                pass
            _pg_pools[location] = ThreadedConnectionPool(
                minconn=1,
                maxconn=10,
                dsn=location,
                connect_timeout=10,
                cursor_factory=RealDictCursor,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
            self._pool = _pg_pools[location]
            self._pool_kind = "psycopg2"
            conn = self._pool.getconn()
            return conn
        except ImportError:
            pass
        except Exception as exc:
            last_exc = exc

        # 3. Direct psycopg3 fallback
        try:
            import psycopg
            from psycopg.rows import dict_row
            driver_available = True
            self._pool = None
            self._pool_kind = None
            return psycopg.connect(location, row_factory=dict_row, connect_timeout=10)
        except ImportError:
            pass
        except Exception as exc:
            last_exc = exc

        # 4. Direct psycopg2 fallback
        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            driver_available = True
            self._pool = None
            self._pool_kind = None
            return psycopg2.connect(
                location,
                cursor_factory=RealDictCursor,
                connect_timeout=10,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        except ImportError as exc:
            if not driver_available:
                raise RuntimeError("PostgreSQL selected: install psycopg or psycopg2") from exc
        except Exception as exc:
            last_exc = exc

        raise RuntimeError(f"PostgreSQL connection failed: {last_exc}") from last_exc

    def _reconnect(self):
        """Transparently replaces a dead connection with a healthy one."""
        if self.dialect == "postgresql":
            if self._pool is not None and getattr(self, "raw", None) is not None:
                self._put_pool_conn(self.raw, close=True)
            elif getattr(self, "raw", None) is not None:
                try:
                    self.raw.close()
                except Exception:
                    pass
            dsn = getattr(self, "_pg_dsn", self.location)
            self.raw = self._get_live_pg_connection(dsn)
            self._discarded = False
            self._apply_pg_schema()

    @staticmethod
    def _translate_for_pg(sql: str) -> str:
        """Translate SQLite-specific SQL syntax to PostgreSQL-compatible syntax."""
        # Check for non-standard SQLite-only constructs that cause silent data loss or bugs in PostgreSQL
        if re.search(r"\bINSERT\s+OR\s+REPLACE\b", sql, re.IGNORECASE):
            raise ValueError(
                "Non-portable 'INSERT OR REPLACE' rejected for PostgreSQL. "
                "Use standard SQL 'INSERT ... ON CONFLICT (target) DO UPDATE SET ...'."
            )
        if re.search(r"\bINSERT\s+OR\s+IGNORE\b", sql, re.IGNORECASE):
            raise ValueError(
                "Non-portable 'INSERT OR IGNORE' rejected for PostgreSQL. "
                "Use standard SQL 'INSERT ... ON CONFLICT (target) DO NOTHING'."
            )

        # 1. ? → %s (outside string literals)
        sql = re.sub(r"\?(?=(?:[^']*'[^']*')*[^']*$)", "%s", sql)
        # 2. AUTOINCREMENT → PostgreSQL identity
        sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
        # 3. REAL → DOUBLE PRECISION
        sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
        # 4. CREATE VIEW IF NOT EXISTS → CREATE OR REPLACE VIEW
        sql = re.sub(
            r"\bCREATE\s+VIEW\s+IF\s+NOT\s+EXISTS\b",
            "CREATE OR REPLACE VIEW",
            sql,
            flags=re.IGNORECASE,
        )
        return sql

    def _discard_broken_connection(self):
        """Discard a broken PostgreSQL connection without returning it as healthy."""
        if self.dialect == "postgresql" and getattr(self, "raw", None) is not None and not getattr(self, "_discarded", False):
            if self._pool is not None:
                self._put_pool_conn(self.raw, close=True)
            else:
                try:
                    self.raw.close()
                except Exception:
                    pass
            self._discarded = True
        self._has_uncommitted_write = False

    @staticmethod
    def _is_read_only_sql(sql: str) -> bool:
        """Return True only for pure stateless read-only queries safe to retry after reconnect."""
        cleaned = re.sub(r"/\*.*?\*/", " ", str(sql or ""), flags=re.DOTALL)
        cleaned = re.sub(r"--[^\n]*", " ", cleaned).strip()
        if not cleaned:
            return False
        head = cleaned.split(None, 1)[0].upper()
        if head not in ("SELECT", "SHOW", "VALUES"):
            return False
        upper = cleaned.upper()
        if re.search(
            r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|FOR\s+UPDATE|PG_ADVISORY_)\b",
            upper,
        ):
            return False
        return True

    @staticmethod
    def _is_transient_conn_error(exc: Exception) -> bool:
        exc_msg = str(exc).lower()
        return any(
            k in exc_msg
            for k in (
                "closed unexpectedly",
                "connection already closed",
                "broken pipe",
                "terminating connection",
                "ssl",
                "server closed the connection",
                "lost connection",
            )
        )

    def _run_pg_cursor(self, trans_sql: str, params):
        if hasattr(self.raw, "cursor"):
            cur = self.raw.cursor()
            cur.execute(trans_sql, params)
            return Cursor(cur)
        return Cursor(self.raw.execute(trans_sql, params))

    def execute(self, sql, params=()):
        if self.dialect == "postgresql":
            trans_sql = self._translate_for_pg(sql)
            is_read_only = self._is_read_only_sql(trans_sql)

            # Pre-execution check: if connection is already closed BEFORE dispatch,
            # we know with certainty this statement has not executed yet.
            if getattr(self.raw, "closed", 0) != 0:
                if self._has_uncommitted_write:
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection was lost during an active write transaction; "
                        "transaction aborted and statement was not retried."
                    )
                self._reconnect()

            try:
                result = self._run_pg_cursor(trans_sql, params)
                if not is_read_only:
                    self._has_uncommitted_write = True
                return result
            except Exception as exc:
                if self._is_transient_conn_error(exc):
                    if is_read_only and not self._has_uncommitted_write:
                        self._reconnect()
                        return self._run_pg_cursor(trans_sql, params)
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection lost during write or active write transaction; "
                        f"commit outcome is uncertain and statement was not retried: {exc}"
                    ) from exc
                raise
        return Cursor(self.raw.execute(sql, params))

    def executemany(self, sql, params_seq=()):
        """Batch execute with PostgreSQL syntax translation and safe reconnect policy."""
        if self.dialect == "postgresql":
            trans_sql = self._translate_for_pg(sql)
            is_read_only = self._is_read_only_sql(trans_sql)

            if getattr(self.raw, "closed", 0) != 0:
                if self._has_uncommitted_write:
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection was lost during an active write transaction; "
                        "batch statement was not retried."
                    )
                self._reconnect()

            try:
                cur = self.raw.cursor()
                cur.executemany(trans_sql, params_seq)
                if not is_read_only:
                    self._has_uncommitted_write = True
                return Cursor(cur)
            except Exception as exc:
                if self._is_transient_conn_error(exc):
                    if is_read_only and not self._has_uncommitted_write:
                        self._reconnect()
                        cur = self.raw.cursor()
                        cur.executemany(trans_sql, params_seq)
                        return Cursor(cur)
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection lost during batch write or active transaction; "
                        f"commit outcome is uncertain and batch was not retried: {exc}"
                    ) from exc
                raise
        cur = self.raw.cursor()
        cur.executemany(sql, params_seq)
        return Cursor(cur)

    def commit(self):
        if self.dialect == "postgresql":
            if getattr(self.raw, "closed", 0) != 0:
                if self._has_uncommitted_write:
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection was closed before commit(); "
                        "write outcome is uncertain and transaction was not retried."
                    )
                self._discard_broken_connection()
                return
            try:
                self.raw.commit()
            except Exception as exc:
                if self._is_transient_conn_error(exc):
                    self._discard_broken_connection()
                    raise UncertainWriteOutcomeError(
                        "PostgreSQL connection lost during commit; "
                        f"commit outcome is uncertain and transaction was not retried: {exc}"
                    ) from exc
                raise
            self._has_uncommitted_write = False
            return

        if getattr(self.raw, "closed", 0) == 0:
            self.raw.commit()
        self._has_uncommitted_write = False

    def rollback(self):
        if getattr(self.raw, "closed", 0) == 0:
            self.raw.rollback()
        self._has_uncommitted_write = False

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if getattr(self, "_discarded", False):
            return
        is_bad = bool(kind) or getattr(self.raw, "closed", 0) != 0
        exit_error = None
        try:
            if self.dialect == "postgresql":
                if getattr(self.raw, "closed", 0) != 0:
                    is_bad = True
                    if self._has_uncommitted_write:
                        if kind is None:
                            self._discard_broken_connection()
                            exit_error = UncertainWriteOutcomeError(
                                "PostgreSQL connection closed before context-manager commit; "
                                "write outcome is uncertain and transaction was not retried."
                            )
                        else:
                            logger.warning(
                                "PostgreSQL connection closed with uncommitted write while "
                                "propagating %s; transaction outcome is uncertain.",
                                getattr(kind, "__name__", kind),
                            )
                            self._discard_broken_connection()
                else:
                    if kind:
                        self.raw.rollback()
                        self._has_uncommitted_write = False
                    else:
                        self.commit()
            else:
                if getattr(self.raw, "closed", 0) == 0:
                    if kind:
                        self.raw.rollback()
                    else:
                        self.raw.commit()
                self._has_uncommitted_write = False
        except UncertainWriteOutcomeError as exc:
            is_bad = True
            if kind is None:
                exit_error = exc
            else:
                logger.warning(
                    "Uncertain PostgreSQL transaction outcome during __exit__ while propagating %s: %s",
                    getattr(kind, "__name__", kind),
                    exc,
                )
        except Exception:
            is_bad = True
            if kind is None and self.dialect == "postgresql":
                raise
        finally:
            if not getattr(self, "_discarded", False):
                if getattr(self, "_pool", None) is not None:
                    self._put_pool_conn(self.raw, close=is_bad)
                else:
                    try:
                        self.raw.close()
                    except Exception:
                        pass
                self._discarded = True
        if exit_error is not None:
            raise exit_error
