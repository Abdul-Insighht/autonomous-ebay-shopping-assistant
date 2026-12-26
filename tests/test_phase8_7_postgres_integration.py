"""Phase 8.7 — Real PostgreSQL & Multi-Worker Integration Tests (Scenarios A–L).

Requires ``TEST_POSTGRES_URL`` pointing to a PostgreSQL database.
Safety: Every test creates an isolated temporary schema ``artemis_p87_<hex>``,
executes strictly inside that schema via ``search_path``, and drops ONLY that
temporary schema on teardown. The ``public`` schema is never modified.
"""

from __future__ import annotations

import os
import threading
import time
import urllib.parse
import uuid

import pytest

from artemis.memory.database import DatabaseManager
from backend.filters.registry_store import RegistryStore
from backend.storage.blueprint_schema import (
    MigrationError,
    get_applied_blueprint_migrations,
    migrate_blueprint_schema,
    verify_blueprint_schema,
)
from backend.storage.connection import Connection, close_pg_pools
from backend.storage.shopping_state import StateConflict

TEST_PG_URL = os.getenv("TEST_POSTGRES_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_PG_URL.startswith(("postgresql://", "postgres://")),
    reason="TEST_POSTGRES_URL not configured; real PostgreSQL integration tests skipped",
)


def _with_search_path(base_url: str, schema_name: str) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    q["artemis_schema"] = [schema_name]
    new_query = urllib.parse.urlencode(q, doseq=True)
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment)
    )


@pytest.fixture()
def isolated_pg_url():
    """Provision and tear down a dedicated temporary PostgreSQL schema."""
    schema = f"artemis_p87_{uuid.uuid4().hex[:12]}"
    with Connection(TEST_PG_URL, "postgresql") as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
        admin.commit()
    scoped_url = _with_search_path(TEST_PG_URL, schema)
    try:
        yield scoped_url, schema
    finally:
        close_pg_pools(scoped_url)
        with Connection(TEST_PG_URL, "postgresql") as admin:
            admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            admin.commit()


def test_p87_pg_a_c_d_fresh_init_columns_indexes_and_idempotency(isolated_pg_url):
    """A, C, D: Fresh PostgreSQL init, all required columns/indexes exist, idempotent re-run."""
    pg_url, schema = isolated_pg_url
    db = DatabaseManager(database_url=pg_url)
    assert db.dialect == "postgresql"

    with db._get_connection() as conn:
        assert get_applied_blueprint_migrations(conn) == [1, 2, 3]
        verify_blueprint_schema(conn)

        # Verify key indexes exist in pg_indexes for this schema
        idx_rows = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = ?",
            (schema,),
        ).fetchall()
        idx_names = {r["indexname"] for r in idx_rows}
        assert "idx_tasks_user_status" in idx_names
        assert "idx_taxonomy_cache_versioned" in idx_names
        assert "idx_preferences_user_scope" in idx_names
        assert "display_batch_scope" in idx_names

        # D: Idempotent re-run
        versions_again = migrate_blueprint_schema(conn)
        assert versions_again == [1, 2, 3]
        conn.commit()


def test_p87_pg_b_upgrade_from_older_schema_preserves_data(isolated_pg_url):
    """B: Upgrade pre-existing PostgreSQL tables missing new columns; data preserved."""
    pg_url, _ = isolated_pg_url
    with Connection(pg_url, "postgresql") as conn:
        conn.execute(
            """CREATE TABLE users (
                id TEXT PRIMARY KEY, external_user_id TEXT UNIQUE,
                display_name TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
            )"""
        )
        conn.execute(
            """CREATE TABLE conversations (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE', active_task_id TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_message_at TEXT, deleted_at TEXT
            )"""
        )
        # Older shopping_tasks missing intent, purchase_stage, selected_product_id,
        # active_product_ids_json, comparison_product_ids_json, state_json
        conn.execute(
            """CREATE TABLE shopping_tasks (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                parent_task_id TEXT, task_type TEXT NOT NULL DEFAULT 'PRODUCT_SEARCH',
                status TEXT NOT NULL DEFAULT 'ACTIVE', marketplace_id TEXT NOT NULL,
                search_query TEXT, resolved_category_id TEXT, resolved_category_name TEXT,
                currency TEXT, budget_min DOUBLE PRECISION, budget_max DOUBLE PRECISION,
                current_search_run_id TEXT, version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT, expires_at TEXT
            )"""
        )
        # Older task_products missing expires_at
        conn.execute(
            """CREATE TABLE task_products (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL REFERENCES shopping_tasks(id) ON DELETE CASCADE,
                search_run_id TEXT, ebay_item_id TEXT NOT NULL, rank_order INTEGER DEFAULT 0,
                title TEXT, price_amount DOUBLE PRECISION, currency TEXT, condition_name TEXT,
                item_url TEXT, cached_at TEXT NOT NULL, UNIQUE(task_id, ebay_item_id)
            )"""
        )
        # Older user_preferences missing scope
        conn.execute(
            """CREATE TABLE user_preferences (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, preference_key TEXT NOT NULL,
                preference_value_json TEXT NOT NULL, preference_type TEXT NOT NULL,
                provenance TEXT NOT NULL, confidence DOUBLE PRECISION NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE', source_message_id TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                last_confirmed_at TEXT, expires_at TEXT
            )"""
        )
        # Older taxonomy_cache missing category_tree_id, category_tree_version, category_name, source, response_hash
        conn.execute(
            """CREATE TABLE taxonomy_cache (
                cache_key TEXT PRIMARY KEY, marketplace_id TEXT NOT NULL,
                category_id TEXT, payload_json TEXT NOT NULL,
                fetched_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL
            )"""
        )
        conn.execute(
            "INSERT INTO users (id, external_user_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("u-legacy", "ext-legacy", "2026-01-01", "2026-01-01"),
        )
        conn.execute(
            "INSERT INTO conversations (id, user_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("c-legacy", "u-legacy", "2026-01-01", "2026-01-01"),
        )
        conn.execute(
            """INSERT INTO shopping_tasks
               (id, conversation_id, user_id, marketplace_id, search_query, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ("t-legacy", "c-legacy", "u-legacy", "EBAY_US", "GREE AC", "2026-01-01", "2026-01-01"),
        )
        conn.commit()

    # Run upgrade via DatabaseManager
    db = DatabaseManager(database_url=pg_url)
    with db._get_connection() as conn:
        verify_blueprint_schema(conn)
        row = conn.execute(
            "SELECT id, search_query, intent, purchase_stage, selected_product_id, "
            "active_product_ids_json, comparison_product_ids_json, state_json "
            "FROM shopping_tasks WHERE id = ?",
            ("t-legacy",),
        ).fetchone()
        assert row is not None
        assert row["search_query"] == "GREE AC"
        assert row["intent"] == "product_discovery"
        assert row["purchase_stage"] == "exploring"
        assert get_applied_blueprint_migrations(conn) == [1, 2, 3]


def test_p87_pg_e_concurrent_startup_initialization(isolated_pg_url):
    """E: Two application instances initialize concurrently via PostgreSQL advisory lock."""
    pg_url, _ = isolated_pg_url
    barrier = threading.Barrier(2)
    errors = []
    managers = []

    def _init_worker():
        try:
            barrier.wait(timeout=10)
            managers.append(DatabaseManager(database_url=pg_url))
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_init_worker)
    t2 = threading.Thread(target=_init_worker)
    t1.start()
    t2.start()
    t1.join(timeout=180)
    t2.join(timeout=180)

    assert not errors, f"Concurrent startup failed: {errors}"
    assert len(managers) == 2
    with managers[0]._get_connection() as conn:
        assert get_applied_blueprint_migrations(conn) == [1, 2, 3]


def test_p87_pg_f_g_optimistic_locking_and_no_partial_commit(isolated_pg_url):
    """F & G: Concurrent intent commits preserve optimistic locking and StateConflict rolls back cleanly."""
    pg_url, _ = isolated_pg_url
    w1 = DatabaseManager(database_url=pg_url)
    w2 = DatabaseManager(database_url=pg_url)

    sid = f"pg-sess-{uuid.uuid4().hex[:8]}"
    intent_id = w1.create_shopping_intent(sid, product_category="Travel Bag", target_query="travel bag")
    committed = w1.commit_intent_state(
        sid,
        intent_id,
        {"search_query": "travel bag", "product_category": "Travel Bag", "price_max": 120},
        expected_version=0,
    )
    assert committed["state_version"] == 1

    # Two workers race to commit from expected_version=1 simultaneously
    barrier = threading.Barrier(2)
    results = []
    conflicts = []

    def _race(worker, price_max):
        try:
            barrier.wait(timeout=10)
            res = worker.commit_intent_state(
                sid,
                intent_id,
                {"search_query": "travel bag", "product_category": "Travel Bag", "price_max": price_max},
                expected_version=1,
            )
            results.append(res)
        except StateConflict as exc:
            conflicts.append(exc)

    t1 = threading.Thread(target=_race, args=(w1, 150))
    t2 = threading.Thread(target=_race, args=(w2, 200))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)

    assert len(results) == 1, f"Expected exactly 1 winner, got {len(results)}"
    assert len(conflicts) == 1, f"Expected exactly 1 StateConflict, got {len(conflicts)}"
    winner_price = results[0]["price_max"]

    # G: Verify persisted state matches the single winner (no corruption / partial commit)
    persisted = w2.restore_intent_state(sid, intent_id)
    assert persisted["state_version"] == 2
    assert persisted["price_max"] == winner_price


def test_p87_pg_h_i_cross_worker_task_persistence_ownership_and_registry(isolated_pg_url):
    """H & I: Task creation/restoration, ownership enforcement, and shared RegistryStore across 2 PG workers."""
    pg_url, _ = isolated_pg_url
    w1 = DatabaseManager(database_url=pg_url)
    w2 = DatabaseManager(database_url=pg_url)

    # Worker 1 creates user, conversation, and two tasks (AC paused -> Travel Bag active)
    u = w1.memory_store.get_or_create_user("buyer-pg-1")
    conv = w1.memory_store.get_or_create_conversation(u["id"])
    t_ac = w1.memory_store.create_task(
        conversation_id=conv["id"],
        user_id=u["id"],
        marketplace_id="EBAY_US",
        search_query="GREE air conditioner",
        category_name="Air Conditioners",
    )
    t_bag = w1.memory_store.create_task(
        conversation_id=conv["id"],
        user_id=u["id"],
        marketplace_id="EBAY_US",
        search_query="travel bag",
        category_name="Travel Bags",
        pause_other_tasks=True,
    )

    # Worker 2 sees active Travel Bag task, paused AC task, and can restore AC task
    active_w2 = w2.memory_store.get_active_task(conv["id"])
    assert active_w2["id"] == t_bag["id"]
    restored = w2.memory_store.resume_task(t_ac["id"])
    assert restored["id"] == t_ac["id"]
    assert w1.memory_store.get_active_task(conv["id"])["id"] == t_ac["id"]

    # I: Ownership enforcement — another session cannot commit to Worker 1's intent
    sid_a = f"sess-a-{uuid.uuid4().hex[:6]}"
    sid_b = f"sess-b-{uuid.uuid4().hex[:6]}"
    intent_a = w1.create_shopping_intent(sid_a, product_category="Irons", target_query="clothes iron")
    with pytest.raises(StateConflict):
        w2.commit_intent_state(
            sid_b,
            intent_a,
            {"search_query": "clothes iron", "product_category": "Irons"},
            expected_version=0,
        )

    # Shared RegistryStore across two PostgreSQL workers
    reg1 = RegistryStore(db_path=pg_url)
    reg2 = RegistryStore(db_path=pg_url)
    assert reg1.dialect == "postgresql"
    reg1.seed_default_matrix()
    cap_from_w2 = reg2.get_capability("price", channel_id="browse_api", marketplace_id="EBAY_US")
    assert cap_from_w2 is not None
    assert cap_from_w2["support_status"] in ("supported", "partial", "unsupported", "unknown")


def test_p87_pg_j_k_l_cache_fallback_reconnect_and_failed_migration_rollback(isolated_pg_url, monkeypatch):
    """J: DB cache fallback without Redis; K: Connection interruption & recovery; L: Failed migration fails closed."""
    pg_url, _ = isolated_pg_url
    db = DatabaseManager(database_url=pg_url)

    # J: PostgreSQL taxonomy/cache fallback (independent of Redis)
    db.memory_store.cache_put(
        "catalog_fallback",
        "p87:test:key",
        {"brands": ["Samsonite", "Osprey"], "min_price": 45.0},
        300.0,
    )
    cached = db.memory_store.cache_get("catalog_fallback", "p87:test:key")
    assert cached is not None
    assert cached["brands"] == ["Samsonite", "Osprey"]

    # K: Simulate connection interruption (pool close + closed raw connection) and verify recovery
    close_pg_pools(pg_url)
    with db._get_connection() as conn:
        # Force raw connection closed and verify _reconnect() restores query execution
        conn.raw.close()
        row = conn.execute("SELECT 1 AS ok").fetchone()
        assert row["ok"] == 1

    # L: Application startup fails safely & rolls back when a required migration fails
    def _broken_migration(conn):
        conn.execute(
            "INSERT INTO blueprint_schema_migrations (version, name, applied_at) VALUES (999, 'bad', ?)",
            (time.time(),),
        )
        raise MigrationError("simulated PG migration failure")

    monkeypatch.setattr("artemis.memory.database.migrate_blueprint_schema", _broken_migration)
    with pytest.raises(RuntimeError, match="Database schema migration failed"):
        DatabaseManager(database_url=pg_url)

    # Verify the failed migration transaction was rolled back (version 999 NOT recorded)
    with Connection(pg_url, "postgresql") as verify_conn:
        versions = get_applied_blueprint_migrations(verify_conn)
        assert 999 not in versions


def test_p871_pg_json_expansion_and_safe_write_reconnect(isolated_pg_url):
    """Phase 8.7.1 on real PostgreSQL: lateral_join_expand_aspect_options + safe pre-exec INSERT recovery."""
    import json
    from backend.filters.filter_relational_mapper import FilterRelationalMapper

    pg_url, _ = isolated_pg_url
    reg = RegistryStore(db_path=pg_url)
    with reg._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO marketplaces (marketplace_id, locale, currency_code, active) "
            "VALUES ('EBAY_US', 'en_US', 'USD', 1) ON CONFLICT DO NOTHING"
        )
        cur.execute(
            "INSERT INTO categories (marketplace_id, category_tree_id, category_id, category_name, is_leaf, observed_at) "
            "VALUES ('EBAY_US', '0', 'cat_bags', 'Travel Bags', 1, '2026-01-01'), "
            "       ('EBAY_US', '0', 'cat_irons', 'Irons', 1, '2026-01-01') "
            "ON CONFLICT DO NOTHING"
        )
        cur.execute(
            "INSERT INTO category_aspects "
            "(id, marketplace_id, category_tree_id, category_id, aspect_name, aspect_name_normalized, cardinality, value_type, values_metadata, source, observed_at) "
            "VALUES "
            "('pg_a1', 'EBAY_US', '0', 'cat_bags', 'Material', 'material', 'single', 'enum', ?, 'taxonomy_api', '2026-01-01'), "
            "('pg_a2', 'EBAY_US', '0', 'cat_bags', 'EmptyArr', 'emptyarr', 'single', 'enum', '[]', 'taxonomy_api', '2026-01-01'), "
            "('pg_a3', 'EBAY_US', '0', 'cat_bags', 'BlankStr', 'blankstr', 'single', 'enum', '', 'taxonomy_api', '2026-01-01'), "
            "('pg_a4', 'EBAY_US', '0', 'cat_irons', 'Soleplate', 'soleplate', 'single', 'enum', ?, 'taxonomy_api', '2026-01-01') "
            "ON CONFLICT DO NOTHING",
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

    # Real PG pre-execution closed connection recovery before INSERT
    with Connection(pg_url, "postgresql") as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS p871_write_test (id TEXT PRIMARY KEY)")
        conn.commit()
        conn.raw.close()  # Closed BEFORE INSERT is dispatched -> safe reconnect
        conn.execute("INSERT INTO p871_write_test (id) VALUES (?)", ("ok-after-preclose",))
        conn.commit()
        row = conn.execute("SELECT id FROM p871_write_test WHERE id = ?", ("ok-after-preclose",)).fetchone()
        assert row is not None and row["id"] == "ok-after-preclose"


def test_p871_pg_post_commit_lost_acknowledgement_no_duplicate(isolated_pg_url):
    """Real PostgreSQL post-commit lost acknowledgement: INSERT commits on server,
    connection drops before ack reaches client -> UncertainWriteOutcomeError raised,
    NO blind retry, and exactly 1 row exists on PostgreSQL (zero duplicates).
    """
    from backend.storage.connection import UncertainWriteOutcomeError

    pg_url, _ = isolated_pg_url
    # Table intentionally has an auto-increment PK and NO unique constraint on token,
    # so any blind retry WOULD create a duplicate row.
    with Connection(pg_url, "postgresql") as setup_conn:
        setup_conn.execute(
            "CREATE TABLE p871_lost_ack ("
            "seq BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
            "token TEXT NOT NULL)"
        )
        setup_conn.commit()

    # Case 1: Post-commit lost ack during execute()
    token_exec = f"tok-exec-{uuid.uuid4().hex[:8]}"
    dispatch_count = 0
    with Connection(pg_url, "postgresql") as conn:
        orig_run = conn._run_pg_cursor

        def _commit_then_drop(trans_sql, params):
            nonlocal dispatch_count
            dispatch_count += 1
            orig_run(trans_sql, params)
            conn.raw.commit()  # Committed on real Neon PostgreSQL!
            raise RuntimeError("server closed the connection unexpectedly")

        conn._run_pg_cursor = _commit_then_drop
        with pytest.raises(UncertainWriteOutcomeError, match="not retried"):
            conn.execute("INSERT INTO p871_lost_ack (token) VALUES (?)", (token_exec,))

    assert dispatch_count == 1
    with Connection(pg_url, "postgresql") as verify_conn:
        cnt = verify_conn.execute(
            "SELECT COUNT(*) AS cnt FROM p871_lost_ack WHERE token = ?",
            (token_exec,),
        ).fetchone()["cnt"]
        assert cnt == 1, f"Expected exactly 1 committed row (no duplicate retry), got {cnt}"

    # Case 2: Post-commit lost ack during commit()
    token_commit = f"tok-commit-{uuid.uuid4().hex[:8]}"
    with Connection(pg_url, "postgresql") as conn:
        conn.execute("INSERT INTO p871_lost_ack (token) VALUES (?)", (token_commit,))
        orig_commit = conn.raw.commit

        def _commit_then_drop_on_commit():
            orig_commit()  # Committed on real Neon PostgreSQL!
            raise RuntimeError("server closed the connection unexpectedly")

        # Wrap raw.commit via a thin proxy since psycopg2 connection.commit is read-only
        class _CommitDropProxy:
            def __init__(self, inner):
                self._inner = inner

            @property
            def closed(self):
                return self._inner.closed

            def commit(self):
                _commit_then_drop_on_commit()

            def rollback(self):
                return self._inner.rollback()

            def close(self):
                return self._inner.close()

        conn.raw = _CommitDropProxy(conn.raw)
        with pytest.raises(UncertainWriteOutcomeError, match="not retried"):
            conn.commit()

    with Connection(pg_url, "postgresql") as verify_conn:
        cnt2 = verify_conn.execute(
            "SELECT COUNT(*) AS cnt FROM p871_lost_ack WHERE token = ?",
            (token_commit,),
        ).fetchone()["cnt"]
        assert cnt2 == 1, f"Expected exactly 1 row after commit lost-ack, got {cnt2}"


def test_p872_pg_closed_before_commit_and_context_manager_exit(isolated_pg_url):
    """Phase 8.7.2 (A–D) on real Neon PostgreSQL:
    - Execute INSERT, close connection before commit(), call commit() -> UncertainWriteOutcomeError, 0 rows committed.
    - Execute INSERT inside `with Connection(...)`, close before exit -> UncertainWriteOutcomeError, 0 rows committed.
    - Propagating app exception preserved when connection closes with uncommitted write.
    """
    from backend.storage.connection import UncertainWriteOutcomeError

    pg_url, _ = isolated_pg_url
    with Connection(pg_url, "postgresql") as setup_conn:
        setup_conn.execute("CREATE TABLE p872_closed_commit (id TEXT PRIMARY KEY)")
        setup_conn.commit()

    # A, B, C: Explicit commit() after connection closed
    conn = Connection(pg_url, "postgresql")
    try:
        conn.execute("INSERT INTO p872_closed_commit (id) VALUES (?)", ("row-explicit",))
        conn.raw.close()
        with pytest.raises(UncertainWriteOutcomeError, match="closed before commit"):
            conn.commit()
    finally:
        if not getattr(conn, "_discarded", False):
            conn._discard_broken_connection()

    # D1: Context manager normal exit after connection closed with uncommitted INSERT
    with pytest.raises(UncertainWriteOutcomeError, match="context-manager commit"):
        with Connection(pg_url, "postgresql") as conn_ctx:
            conn_ctx.execute("INSERT INTO p872_closed_commit (id) VALUES (?)", ("row-ctx",))
            conn_ctx.raw.close()

    # D2: Context manager with propagating app exception -> preserves ValueError
    with pytest.raises(ValueError, match="boom-872"):
        with Connection(pg_url, "postgresql") as conn_exc:
            conn_exc.execute("INSERT INTO p872_closed_commit (id) VALUES (?)", ("row-exc",))
            conn_exc.raw.close()
            raise ValueError("boom-872")

    # Verify NONE of the aborted/uncertain rows were silently committed
    with Connection(pg_url, "postgresql") as verify_conn:
        rows = verify_conn.execute("SELECT id FROM p872_closed_commit").fetchall()
        assert rows == [], f"Expected 0 committed rows after closed-before-commit, got {rows}"
