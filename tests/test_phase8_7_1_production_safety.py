"""Phase 8.7.1 — Production Environment Guard, JSON Expansion & Safe Write-Retry Tests."""

from __future__ import annotations

import json
import pytest

from artemis.memory.database import DatabaseManager
from backend.filters.filter_relational_mapper import FilterRelationalMapper
from backend.filters.registry_store import RegistryStore
from backend.storage.connection import Connection, UncertainWriteOutcomeError
from backend.storage.shopping_state import StateConflict


# ---------------------------------------------------------------------------
# A. Production Environment Guard (ARTEMIS_ENV / APP_ENV / ENVIRONMENT)
# ---------------------------------------------------------------------------

def test_p871_a1_artemis_env_production_no_db_url_fails_closed(tmp_path, monkeypatch):
    """1. ARTEMIS_ENV=production (and prod alias) with no DB URL -> startup fails closed."""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    for alias in ("production", "prod", "PRODUCTION"):
        monkeypatch.setenv("ARTEMIS_ENV", alias)
        with pytest.raises(RuntimeError, match="Production environment requires PostgreSQL"):
            DatabaseManager(database_url=f"sqlite:///{tmp_path / 'blocked.db'}")


def test_p871_a2_artemis_env_production_with_postgres_selects_postgresql(monkeypatch):
    """2. ARTEMIS_ENV=production with PostgreSQL URL -> postgresql dialect selected."""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("ARTEMIS_ENV", "production")
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:password@localhost:5432/artemis")

    # Avoid real network connect in offline unit test while verifying exact dialect selection
    monkeypatch.setattr(DatabaseManager, "_init_db", lambda self: None)
    db = DatabaseManager()
    assert db.dialect == "postgresql"
    assert db.db_path == "postgresql://user:password@localhost:5432/artemis"


def test_p871_a3_artemis_env_development_allows_sqlite(tmp_path, monkeypatch):
    """3. ARTEMIS_ENV=development with no DB URL -> SQLite development mode works."""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("ARTEMIS_ENV", "development")
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    db = DatabaseManager(database_url=f"sqlite:///{tmp_path / 'dev.db'}")
    assert db.dialect == "sqlite"


def test_p871_a4_shopping_database_url_precedence(tmp_path, monkeypatch):
    """4. SHOPPING_DATABASE_URL takes precedence over DATABASE_URL."""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("ARTEMIS_ENV", "development")

    sqlite_file = tmp_path / "explicit_shopping.db"
    monkeypatch.setenv("SHOPPING_DATABASE_URL", f"sqlite:///{sqlite_file}")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:password@localhost:5432/artemis")

    db = DatabaseManager()
    assert db.dialect == "sqlite"
    assert db.db_path == str(sqlite_file.resolve())


# ---------------------------------------------------------------------------
# B. Dialect-Aware JSON Expansion (SQLite verification)
# ---------------------------------------------------------------------------

def test_p871_b_sqlite_lateral_join_expand_aspect_options_filtering_ordering_and_empty(tmp_path):
    """B (SQLite): category filtering, ordering, and empty/null/empty-array JSON handling."""
    reg = RegistryStore(db_path=str(tmp_path / "reg_json.db"))
    with reg._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO marketplaces (marketplace_id, locale, currency_code, active) "
            "VALUES ('EBAY_US', 'en_US', 'USD', 1) ON CONFLICT DO NOTHING"
        )
        cur.execute(
            "INSERT INTO categories (marketplace_id, category_tree_id, category_id, category_name, is_leaf, observed_at) "
            "VALUES ('EBAY_US', '0', 'cat_bags', 'Travel Bags', 1, '2026-01-01'), "
            "       ('EBAY_US', '0', 'cat_irons', 'Irons', 1, '2026-01-01')"
        )
        cur.execute(
            "INSERT INTO category_aspects "
            "(id, marketplace_id, category_tree_id, category_id, aspect_name, aspect_name_normalized, cardinality, value_type, values_metadata, source, observed_at) "
            "VALUES "
            "('a1', 'EBAY_US', '0', 'cat_bags', 'Material', 'material', 'single', 'enum', ?, 'taxonomy_api', '2026-01-01'), "
            "('a2', 'EBAY_US', '0', 'cat_bags', 'EmptyArr', 'emptyarr', 'single', 'enum', '[]', 'taxonomy_api', '2026-01-01'), "
            "('a3', 'EBAY_US', '0', 'cat_bags', 'BlankStr', 'blankstr', 'single', 'enum', '', 'taxonomy_api', '2026-01-01'), "
            "('a4', 'EBAY_US', '0', 'cat_irons', 'Soleplate', 'soleplate', 'single', 'enum', ?, 'taxonomy_api', '2026-01-01')",
            (json.dumps(["Polycarbonate", "Nylon"]), json.dumps(["Ceramic", "Stainless Steel"])),
        )
        conn.commit()

        mapper = FilterRelationalMapper(conn)
        all_rows = mapper.lateral_join_expand_aspect_options()
        assert [(r["category_id"], r["aspect_name"], r["aspect_option"]) for r in all_rows] == [
            ("cat_bags", "Material", "Nylon"),
            ("cat_bags", "Material", "Polycarbonate"),
            ("cat_irons", "Soleplate", "Ceramic"),
            ("cat_irons", "Soleplate", "Stainless Steel"),
        ]

        bag_rows = mapper.lateral_join_expand_aspect_options(category_id="cat_bags")
        assert [r["aspect_option"] for r in bag_rows] == ["Nylon", "Polycarbonate"]


# ---------------------------------------------------------------------------
# C. Safe PostgreSQL Reconnect & Write-Retry Policy (Unit State-Machine Tests)
# ---------------------------------------------------------------------------

class _FakeCursor:
    def __init__(self, handler):
        self._handler = handler
        self._rows = []
        self.rowcount = 1
        self.description = None

    def execute(self, sql, params=()):
        self._rows = self._handler(sql, params) or []

    def executemany(self, sql, params_seq=()):
        self._rows = self._handler(sql, params_seq) or []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeRawPGConn:
    def __init__(self, handler, closed=0):
        self._handler = handler
        self.closed = closed
        self.committed = False
        self.rolled_back = False

    def cursor(self):
        return _FakeCursor(self._handler)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = 1


def _make_fake_pg_connection(initial_raw, reconnect_factory):
    conn = object.__new__(Connection)
    conn.dialect = "postgresql"
    conn.location = "postgresql://user:password@localhost:5432/artemis"
    conn._pg_dsn = conn.location
    conn._pg_schema = None
    conn._pool = None
    conn._pool_kind = None
    conn._has_uncommitted_write = False
    conn.raw = initial_raw
    conn._reconnect_calls = 0

    def _fake_reconnect():
        conn._reconnect_calls += 1
        conn.raw = reconnect_factory()

    conn._reconnect = _fake_reconnect
    return conn


def test_p871_c1_connection_closed_before_select_reconnects_and_succeeds():
    """C1: Connection closed before SELECT -> reconnect and execute cleanly."""
    calls = []

    def _ok_handler(sql, params):
        calls.append(sql)
        return [{"ok": 1}]

    dead_raw = _FakeRawPGConn(_ok_handler, closed=1)
    conn = _make_fake_pg_connection(dead_raw, lambda: _FakeRawPGConn(_ok_handler, closed=0))

    row = conn.execute("SELECT 1 AS ok").fetchone()
    assert row["ok"] == 1
    assert conn._reconnect_calls == 1
    assert len(calls) == 1


def test_p871_c2_connection_closed_before_insert_safely_recovers():
    """C2: Connection closed BEFORE INSERT executes -> known not executed -> safe reconnect & single INSERT."""
    executed = []

    def _ok_insert(sql, params):
        executed.append((sql, params))
        return []

    dead_raw = _FakeRawPGConn(_ok_insert, closed=1)
    conn = _make_fake_pg_connection(dead_raw, lambda: _FakeRawPGConn(_ok_insert, closed=0))

    conn.execute("INSERT INTO items (id) VALUES (?)", ("item-1",))
    assert conn._reconnect_calls == 1
    assert len(executed) == 1
    assert conn._has_uncommitted_write is True


def test_p871_c3_lost_ack_after_dispatched_insert_never_blindly_retries():
    """C3: Simulated lost acknowledgement after committed/dispatched INSERT -> explicit UncertainWriteOutcomeError, NO duplicate retry."""
    dispatch_count = 0

    def _lost_ack_handler(sql, params):
        nonlocal dispatch_count
        dispatch_count += 1
        # Simulate server committed the write, then TCP connection dropped before ack
        raise RuntimeError("server closed the connection unexpectedly")

    open_raw = _FakeRawPGConn(_lost_ack_handler, closed=0)
    conn = _make_fake_pg_connection(open_raw, lambda: _FakeRawPGConn(_lost_ack_handler, closed=0))

    with pytest.raises(UncertainWriteOutcomeError, match="not retried"):
        conn.execute("INSERT INTO orders (id) VALUES (?)", ("ord-1",))

    assert dispatch_count == 1, "Write MUST NOT be blindly retried after ambiguous connection drop"
    assert conn._reconnect_calls == 0
    assert open_raw.closed == 1


def test_p871_c4_transaction_interruption_returns_explicit_uncertain_outcome():
    """C4: Active write transaction interrupted -> explicit UncertainWriteOutcomeError, no silent retry."""
    step = {"n": 0}

    def _tx_handler(sql, params):
        step["n"] += 1
        if step["n"] == 1:
            return []  # First INSERT succeeds inside uncommitted transaction
        raise RuntimeError("broken pipe")

    open_raw = _FakeRawPGConn(_tx_handler, closed=0)
    conn = _make_fake_pg_connection(open_raw, lambda: _FakeRawPGConn(_tx_handler, closed=0))

    conn.execute("INSERT INTO tx_test (id) VALUES (?)", ("row-1",))
    assert conn._has_uncommitted_write is True

    # Even a SELECT inside a broken uncommitted write transaction must fail explicitly (tx aborted)
    with pytest.raises(UncertainWriteOutcomeError):
        conn.execute("SELECT * FROM tx_test")
    assert conn._reconnect_calls == 0
    assert conn._has_uncommitted_write is False


def test_p871_c5_optimistic_locking_preserved(tmp_path):
    """C5: Existing optimistic locking (StateConflict) remains strictly enforced."""
    db = DatabaseManager(database_url=f"sqlite:///{tmp_path / 'opt_lock.db'}")
    sid = "sess-p871"
    iid = db.create_shopping_intent(sid, product_category="Travel Bag", target_query="travel bag")
    c1 = db.commit_intent_state(sid, iid, {"search_query": "travel bag"}, expected_version=0)
    assert c1["state_version"] == 1

    with pytest.raises(StateConflict):
        db.commit_intent_state(sid, iid, {"search_query": "travel bag", "price_max": 90}, expected_version=0)


# ---------------------------------------------------------------------------
# Phase 8.7.2 — Closed-Before-Commit & Context-Manager Exit Safety (A–D, H)
# ---------------------------------------------------------------------------

def test_p872_a_b_c_closed_before_commit_raises_uncertain_no_retry_and_discards_from_pool():
    """A, B, C: Execute INSERT, close PG connection before commit(), call commit() -> UncertainWriteOutcomeError, no retry, discarded from pool."""
    exec_calls = []
    pool_returns = []

    class _FakePool:
        def putconn(self, raw_conn, close=False):
            pool_returns.append((raw_conn, close))

    open_raw = _FakeRawPGConn(lambda sql, params: exec_calls.append(sql) or [], closed=0)
    conn = _make_fake_pg_connection(open_raw, lambda: _FakeRawPGConn(lambda s, p: [], closed=0))
    conn._pool = _FakePool()
    conn._pool_kind = "psycopg2"
    conn._discarded = False

    conn.execute("INSERT INTO orders (id) VALUES (?)", ("ord-872",))
    assert conn._has_uncommitted_write is True
    assert len(exec_calls) == 1

    # Connection closes before commit() is invoked
    open_raw.close()
    assert open_raw.committed is False

    with pytest.raises(UncertainWriteOutcomeError, match="closed before commit"):
        conn.commit()

    assert len(exec_calls) == 1, "No blind retry may occur"
    assert conn._reconnect_calls == 0
    assert open_raw.committed is False
    assert pool_returns == [(open_raw, True)], "Broken connection must be discarded (close=True), never returned healthy"


def test_p872_d_closed_after_insert_inside_context_manager_raises_and_preserves_app_exc():
    """D: Closing PG connection after INSERT inside `with` raises UncertainWriteOutcomeError on normal exit,
    and preserves propagating app exception if one is already active."""
    # Case 1: Normal block exit -> must raise UncertainWriteOutcomeError (never silent success)
    open_raw = _FakeRawPGConn(lambda sql, params: [], closed=0)
    conn = _make_fake_pg_connection(open_raw, lambda: _FakeRawPGConn(lambda s, p: [], closed=0))
    conn._discarded = False

    with pytest.raises(UncertainWriteOutcomeError, match="context-manager commit"):
        with conn:
            conn.execute("INSERT INTO orders (id) VALUES (?)", ("ord-ctx-1",))
            open_raw.close()

    assert open_raw.committed is False
    assert conn._reconnect_calls == 0

    # Case 2: Application exception already propagating -> preserve original exception & discard broken conn
    open_raw2 = _FakeRawPGConn(lambda sql, params: [], closed=0)
    conn2 = _make_fake_pg_connection(open_raw2, lambda: _FakeRawPGConn(lambda s, p: [], closed=0))
    conn2._discarded = False

    with pytest.raises(ValueError, match="app-level failure"):
        with conn2:
            conn2.execute("INSERT INTO orders (id) VALUES (?)", ("ord-ctx-2",))
            open_raw2.close()
            raise ValueError("app-level failure")

    assert conn2._discarded is True


def test_p872_h_sqlite_commit_and_context_manager_unchanged(tmp_path):
    """H: SQLite commit and context-manager commit/rollback behavior remains unchanged."""
    db_file = tmp_path / "sqlite_ctx_872.db"
    with Connection.open(str(db_file)) as c:
        c.execute("CREATE TABLE t (id TEXT PRIMARY KEY)")
        c.execute("INSERT INTO t (id) VALUES (?)", ("committed",))

    # Rollback on exception inside context manager
    with pytest.raises(RuntimeError, match="rollback me"):
        with Connection.open(str(db_file)) as c:
            c.execute("INSERT INTO t (id) VALUES (?)", ("rolled-back",))
            raise RuntimeError("rollback me")

    with Connection.open(str(db_file)) as c:
        rows = [r["id"] for r in c.execute("SELECT id FROM t ORDER BY id").fetchall()]
        assert rows == ["committed"]
