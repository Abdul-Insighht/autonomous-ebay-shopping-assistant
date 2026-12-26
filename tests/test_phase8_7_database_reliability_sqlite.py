"""Phase 8.7 — SQLite / Offline Database Reliability, Migration & Fallback Tests."""

import sqlite3
import sys
import types
import pytest

from artemis.memory.database import DatabaseManager
from backend.memory import store as store_mod
from backend.storage.blueprint_schema import (
    BLUEPRINT_SCHEMA_VERSION,
    MigrationError,
    get_applied_blueprint_migrations,
    migrate_blueprint_schema,
    verify_blueprint_schema,
)
from backend.storage.connection import Connection


def test_p87_sqlite_fresh_init_records_versioned_migrations_and_is_idempotent(tmp_path):
    db_file = tmp_path / "fresh_p87.db"
    db = DatabaseManager(database_url=f"sqlite:///{db_file}")

    with db._get_connection() as conn:
        versions = get_applied_blueprint_migrations(conn)
        assert versions == [1, 2, 3]
        assert BLUEPRINT_SCHEMA_VERSION == 3
        verify_blueprint_schema(conn)

        # Idempotent re-run
        versions_again = migrate_blueprint_schema(conn)
        assert versions_again == [1, 2, 3]


def test_p87_sqlite_legacy_schema_upgrade_adds_all_columns_and_preserves_data(tmp_path):
    db_file = tmp_path / "legacy_p87.db"
    raw = sqlite3.connect(str(db_file))
    raw.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, external_user_id TEXT UNIQUE,
            display_name TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
        );
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT,
            status TEXT NOT NULL DEFAULT 'ACTIVE', active_task_id TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_message_at TEXT, deleted_at TEXT
        );
        CREATE TABLE shopping_tasks (
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, user_id TEXT NOT NULL,
            parent_task_id TEXT, task_type TEXT NOT NULL DEFAULT 'PRODUCT_SEARCH',
            status TEXT NOT NULL DEFAULT 'ACTIVE', marketplace_id TEXT NOT NULL,
            search_query TEXT, resolved_category_id TEXT, resolved_category_name TEXT,
            currency TEXT, budget_min REAL, budget_max REAL, current_search_run_id TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT, expires_at TEXT
        );
        CREATE TABLE task_products (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL, search_run_id TEXT,
            ebay_item_id TEXT NOT NULL, rank_order INTEGER DEFAULT 0,
            title TEXT, price_amount REAL, currency TEXT, condition_name TEXT,
            item_url TEXT, cached_at TEXT NOT NULL
        );
        CREATE TABLE user_preferences (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, preference_key TEXT NOT NULL,
            preference_value_json TEXT NOT NULL, preference_type TEXT NOT NULL,
            provenance TEXT NOT NULL, confidence REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE', source_message_id TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            last_confirmed_at TEXT, expires_at TEXT
        );
        CREATE TABLE taxonomy_cache (
            cache_key TEXT PRIMARY KEY, marketplace_id TEXT NOT NULL,
            category_id TEXT, payload_json TEXT NOT NULL,
            fetched_at REAL NOT NULL, expires_at REAL NOT NULL
        );
        INSERT INTO users (id, external_user_id, created_at, updated_at)
        VALUES ('u1', 'ext-u1', '2026-01-01', '2026-01-01');
        INSERT INTO conversations (id, user_id, created_at, updated_at)
        VALUES ('c1', 'u1', '2026-01-01', '2026-01-01');
        INSERT INTO shopping_tasks (id, conversation_id, user_id, marketplace_id, search_query, created_at, updated_at)
        VALUES ('t1', 'c1', 'u1', 'EBAY_US', 'travel bag', '2026-01-01', '2026-01-01');
        """
    )
    raw.commit()
    raw.close()

    # Upgrading via DatabaseManager must add all missing columns and preserve existing data
    db = DatabaseManager(database_url=f"sqlite:///{db_file}")
    with db._get_connection() as conn:
        verify_blueprint_schema(conn)
        row = conn.execute(
            "SELECT id, search_query, intent, purchase_stage, selected_product_id, state_json "
            "FROM shopping_tasks WHERE id = ?",
            ("t1",),
        ).fetchone()
        assert row is not None
        assert row["search_query"] == "travel bag"
        assert row["intent"] == "product_discovery"
        assert row["purchase_stage"] == "exploring"
        assert get_applied_blueprint_migrations(conn) == [1, 2, 3]


def test_p87_migration_failure_fails_closed_never_silently_ignored(tmp_path, monkeypatch):
    db_file = tmp_path / "fail_mig.db"

    def _boom(conn):
        raise MigrationError("simulated required migration failure")

    monkeypatch.setattr("artemis.memory.database.migrate_blueprint_schema", _boom)
    with pytest.raises(RuntimeError, match="Database schema migration failed"):
        DatabaseManager(database_url=f"sqlite:///{db_file}")


def test_p87_get_store_dev_fallback_works_and_production_fails_closed(tmp_path, monkeypatch):
    # Force DatabaseManager import/init failure inside get_store()
    broken_mod = types.ModuleType("artemis.memory.database")
    monkeypatch.setitem(sys.modules, "artemis.memory.database", broken_mod)
    monkeypatch.setattr(store_mod, "_DEFAULT_STORE", None)

    # 1. Production mode must fail closed (never silently fall back to SQLite)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="silent fallback to SQLite is forbidden"):
        store_mod.get_store()

    # 2. PostgreSQL configured must also fail closed even outside APP_ENV=production
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:password@localhost:5432/artemis")
    with pytest.raises(RuntimeError, match="silent fallback to SQLite is forbidden"):
        store_mod.get_store()

    # 3. Local development fallback must initialize SQLite cleanly via Connection.open()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("ARTEMIS_ENV", raising=False)
    monkeypatch.setattr("artemis.core.paths.runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(store_mod, "_DEFAULT_STORE", None)

    dev_store = store_mod.get_store()
    assert dev_store.dialect == "sqlite"
    user = dev_store.get_or_create_user("dev-fallback-user")
    assert user["external_user_id"] == "dev-fallback-user"


def test_p87_registry_store_production_guard_and_local_sqlite(tmp_path, monkeypatch):
    from backend.filters.registry_store import RegistryStore

    # Production without PostgreSQL URL must fail closed
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("REGISTRY_DATABASE_URL", raising=False)
    monkeypatch.delenv("SHOPPING_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="shared PostgreSQL database"):
        RegistryStore()

    # Local explicit SQLite path continues to work
    monkeypatch.delenv("APP_ENV", raising=False)
    reg = RegistryStore(db_path=str(tmp_path / "reg.db"))
    assert reg.dialect == "sqlite"
    reg.seed_default_matrix()
    cap = reg.get_capability("price", channel_id="browse_api", marketplace_id="EBAY_US")
    assert cap is not None


def test_p87_connection_open_and_cursor_proxy(tmp_path):
    db_file = tmp_path / "conn_open.db"
    with Connection.open(str(db_file)) as conn:
        assert conn.dialect == "sqlite"
        cur = conn.cursor()
        cur.execute("CREATE TABLE t (id TEXT PRIMARY KEY, val INTEGER)")
        cur.execute("INSERT INTO t (id, val) VALUES (?, ?)", ("a", 42))
        cur.execute("SELECT val FROM t WHERE id = ?", ("a",))
        row = cur.fetchone()
        assert row["val"] == 42
