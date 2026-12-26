"""Additive schema for the Database and Memory Implementation Blueprint.

These tables are intentionally separate from the existing shopping-state tables
(``shopping_intents``, ``intent_state``, ``display_batches``, ...). They add the
missing persistent layers:

- users / conversations / messages
- shopping_tasks / task_constraints
- selected_products / task_products / search_runs / search_evidence
- conversation_summaries / user_preferences
- taxonomy_cache / cache_entries / active_sessions

The DDL is SQLite-first and PostgreSQL-compatible. The ``Connection`` adapter in
``backend.storage.connection`` translates ``?`` placeholders and ``REAL`` for
PostgreSQL, so no engine-specific DDL is used here.

Migration is additive and idempotent: ``CREATE TABLE IF NOT EXISTS`` and
``CREATE INDEX IF NOT EXISTS``. Relational foreign keys and ON DELETE CASCADE
are declared explicitly to preserve relational integrity.
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Set, Tuple

logger = logging.getLogger("blueprint_schema")

BLUEPRINT_SCHEMA_VERSION = 3
BLUEPRINT_MIGRATION_LOCK_KEY = 84976124


class MigrationError(RuntimeError):
    """Raised when a required database migration or post-migration verification fails."""


# Required columns that must exist after all blueprint migrations complete.
_ADDITIVE_COLUMN_MIGRATIONS: Tuple[Tuple[str, str, str], ...] = (
    # shopping_tasks evolving columns
    ("shopping_tasks", "intent", "TEXT NOT NULL DEFAULT 'product_discovery'"),
    ("shopping_tasks", "purchase_stage", "TEXT NOT NULL DEFAULT 'exploring'"),
    ("shopping_tasks", "selected_product_id", "TEXT"),
    ("shopping_tasks", "active_product_ids_json", "TEXT"),
    ("shopping_tasks", "comparison_product_ids_json", "TEXT"),
    ("shopping_tasks", "state_json", "TEXT"),
    # user_preferences evolving columns
    ("user_preferences", "scope", "TEXT NOT NULL DEFAULT 'global'"),
    # task_products evolving columns
    ("task_products", "expires_at", "TEXT"),
    # taxonomy_cache evolving columns
    ("taxonomy_cache", "category_tree_id", "TEXT NOT NULL DEFAULT '0'"),
    ("taxonomy_cache", "category_tree_version", "TEXT NOT NULL DEFAULT 'v1.0'"),
    ("taxonomy_cache", "category_name", "TEXT"),
    ("taxonomy_cache", "source", "TEXT DEFAULT 'live'"),
    ("taxonomy_cache", "response_hash", "TEXT"),
)

_REQUIRED_SCHEMA_COLUMNS: Dict[str, Set[str]] = {
    "users": {"id", "external_user_id", "created_at", "updated_at"},
    "conversations": {"id", "user_id", "status", "active_task_id", "created_at", "updated_at"},
    "messages": {"id", "conversation_id", "sequence_number", "role", "content", "created_at"},
    "shopping_tasks": {
        "id", "conversation_id", "user_id", "status", "marketplace_id", "version",
        "intent", "purchase_stage", "selected_product_id",
        "active_product_ids_json", "comparison_product_ids_json", "state_json",
        "created_at", "updated_at",
    },
    "task_constraints": {"id", "task_id", "requirement_key", "operator", "value_json", "status"},
    "selected_products": {"id", "task_id", "ebay_item_id", "selected_at"},
    "task_products": {"id", "task_id", "ebay_item_id", "cached_at", "expires_at"},
    "search_runs": {"id", "task_id", "marketplace_id", "status", "created_at"},
    "search_evidence": {"id", "search_run_id", "evidence_type", "evidence_json"},
    "conversation_summaries": {"id", "conversation_id", "summary_text", "summary_version"},
    "user_preferences": {"id", "user_id", "preference_key", "scope", "preference_value_json", "status"},
    "taxonomy_cache": {
        "cache_key", "marketplace_id", "category_tree_id", "category_tree_version",
        "category_id", "category_name", "payload_json", "fetched_at", "expires_at",
        "source", "response_hash",
    },
    "cache_entries": {"cache_key", "namespace", "payload_json", "created_at", "expires_at"},
    "active_sessions": {"session_id", "user_id", "conversation_id", "status", "expires_at"},
}

_TABLES = (
    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        external_user_id TEXT UNIQUE,
        display_name TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    )""",
    # ------------------------------------------------------------------
    # Conversation history (persistent, independent of session expiry)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        active_task_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_message_at TEXT,
        deleted_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        sequence_number INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        message_type TEXT NOT NULL DEFAULT 'TEXT',
        task_id TEXT,
        metadata_json TEXT,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(conversation_id, sequence_number),
        UNIQUE(conversation_id, idempotency_key)
    )""",
    # ------------------------------------------------------------------
    # Shopping tasks and structured constraints
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS shopping_tasks (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        parent_task_id TEXT,
        task_type TEXT NOT NULL DEFAULT 'PRODUCT_SEARCH',
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        marketplace_id TEXT NOT NULL,
        search_query TEXT,
        resolved_category_id TEXT,
        resolved_category_name TEXT,
        currency TEXT,
        budget_min REAL,
        budget_max REAL,
        current_search_run_id TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        intent TEXT NOT NULL DEFAULT 'product_discovery',
        purchase_stage TEXT NOT NULL DEFAULT 'exploring',
        selected_product_id TEXT,
        active_product_ids_json TEXT,
        comparison_product_ids_json TEXT,
        state_json TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT,
        expires_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS task_constraints (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES shopping_tasks(id) ON DELETE CASCADE,
        requirement_key TEXT NOT NULL,
        operator TEXT NOT NULL,
        value_json TEXT NOT NULL,
        source_text TEXT,
        source_message_id TEXT,
        confidence REAL,
        is_hard_constraint INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        scope TEXT NOT NULL DEFAULT 'TASK',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    # ------------------------------------------------------------------
    # Selected products (normalized references, not raw API payloads)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS selected_products (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES shopping_tasks(id) ON DELETE CASCADE,
        search_run_id TEXT,
        ebay_item_id TEXT NOT NULL,
        title TEXT,
        item_url TEXT,
        image_url TEXT,
        price_amount REAL,
        currency TEXT,
        condition_name TEXT,
        seller_username TEXT,
        seller_feedback_score INTEGER,
        seller_feedback_percentage REAL,
        normalized_product_json TEXT,
        selection_type TEXT NOT NULL DEFAULT 'DISPLAYED',
        selected_at TEXT NOT NULL,
        last_verified_at TEXT,
        UNIQUE(task_id, ebay_item_id)
    )""",
    # ------------------------------------------------------------------
    # Task candidate product references (lightweight references for search runs)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS task_products (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES shopping_tasks(id) ON DELETE CASCADE,
        search_run_id TEXT,
        ebay_item_id TEXT NOT NULL,
        rank_order INTEGER DEFAULT 0,
        title TEXT,
        price_amount REAL,
        currency TEXT,
        condition_name TEXT,
        item_url TEXT,
        cached_at TEXT NOT NULL,
        expires_at TEXT,
        UNIQUE(task_id, ebay_item_id)
    )""",
    # ------------------------------------------------------------------
    # Search runs and minimized evidence
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS search_runs (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES shopping_tasks(id) ON DELETE CASCADE,
        query_text TEXT,
        marketplace_id TEXT NOT NULL,
        category_id TEXT,
        compiled_filter_json TEXT,
        result_count INTEGER,
        fetched_count INTEGER,
        valid_candidate_count INTEGER,
        status TEXT NOT NULL,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        completed_at TEXT,
        UNIQUE(task_id, idempotency_key)
    )""",
    """CREATE TABLE IF NOT EXISTS search_evidence (
        id TEXT PRIMARY KEY,
        search_run_id TEXT NOT NULL REFERENCES search_runs(id) ON DELETE CASCADE,
        evidence_type TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    # ------------------------------------------------------------------
    # Rolling summaries (retrieval aid; original messages are preserved)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS conversation_summaries (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        summary_text TEXT NOT NULL,
        summary_version INTEGER NOT NULL,
        covers_through_sequence INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(conversation_id, summary_version)
    )""",
    # ------------------------------------------------------------------
    # Long-term user memory
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS user_preferences (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        preference_key TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'global',
        preference_value_json TEXT NOT NULL,
        preference_type TEXT NOT NULL,
        provenance TEXT NOT NULL,
        confidence REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        source_message_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_confirmed_at TEXT,
        expires_at TEXT
    )""",
    # ------------------------------------------------------------------
    # Temporary caches (Redis replacement for the local-first MVP)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS taxonomy_cache (
        cache_key TEXT PRIMARY KEY,
        marketplace_id TEXT NOT NULL,
        category_tree_id TEXT NOT NULL DEFAULT '0',
        category_tree_version TEXT NOT NULL DEFAULT 'v1.0',
        category_id TEXT,
        category_name TEXT,
        payload_json TEXT NOT NULL,
        fetched_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        source TEXT DEFAULT 'live',
        response_hash TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS cache_entries (
        cache_key TEXT PRIMARY KEY,
        namespace TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL
    )""",
    # ------------------------------------------------------------------
    # Temporary active sessions (never the source of truth for tasks)
    # ------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS active_sessions (
        session_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        active_task_id TEXT,
        device_id TEXT,
        connection_id TEXT,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        created_at REAL NOT NULL,
        last_activity_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        max_expires_at REAL NOT NULL
    )""",
)

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_conversations_user_updated ON conversations(user_id, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_conversation_sequence ON messages(conversation_id, sequence_number)",
    "CREATE INDEX IF NOT EXISTS idx_messages_task_created ON messages(task_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_user_status ON shopping_tasks(user_id, status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_conversation ON shopping_tasks(conversation_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_expiry ON shopping_tasks(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_constraints_task_status ON task_constraints(task_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_constraints_task_key ON task_constraints(task_id, requirement_key)",
    "CREATE INDEX IF NOT EXISTS idx_selected_products_task ON selected_products(task_id, selected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_task_products_task ON task_products(task_id, rank_order)",
    "CREATE INDEX IF NOT EXISTS idx_task_products_expiry ON task_products(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_search_runs_task_created ON search_runs(task_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_search_evidence_run ON search_evidence(search_run_id)",
    "CREATE INDEX IF NOT EXISTS idx_summaries_conversation_version ON conversation_summaries(conversation_id, summary_version DESC)",
    "CREATE INDEX IF NOT EXISTS idx_preferences_user_status ON user_preferences(user_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_preferences_user_scope ON user_preferences(user_id, scope, preference_key)",
    "CREATE INDEX IF NOT EXISTS idx_preferences_expiry ON user_preferences(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_taxonomy_cache_expiry ON taxonomy_cache(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_taxonomy_cache_versioned ON taxonomy_cache(marketplace_id, category_tree_id, category_tree_version, category_id)",
    "CREATE INDEX IF NOT EXISTS idx_cache_entries_ns_expiry ON cache_entries(namespace, expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_active_sessions_expiry ON active_sessions(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_active_sessions_user ON active_sessions(user_id, status)",
)


def _get_table_columns(conn, table_name: str, dialect: str) -> Set[str]:
    """Return the set of column names for ``table_name`` on either SQLite or PostgreSQL."""
    if dialect == "postgresql":
        rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = ?
            """,
            (table_name,),
        ).fetchall()
        cols: Set[str] = set()
        for r in rows:
            col = r["column_name"] if isinstance(r, dict) else r[0]
            if col:
                cols.add(str(col))
        return cols

    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    cols = set()
    for r in rows:
        col = r["name"] if isinstance(r, dict) else r[1]
        if col:
            cols.add(str(col))
    return cols


def _apply_additive_column_migrations(conn, dialect: str) -> None:
    """Apply all additive column upgrades on both PostgreSQL and SQLite."""
    if dialect == "postgresql":
        for table_name, col_name, col_type in _ADDITIVE_COLUMN_MIGRATIONS:
            conn.execute(
                f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {col_name} {col_type}"
            )
        return

    # SQLite does not support ADD COLUMN IF NOT EXISTS; inspect PRAGMA table_info first.
    cols_by_table: Dict[str, Set[str]] = {}
    for table_name, col_name, col_type in _ADDITIVE_COLUMN_MIGRATIONS:
        if table_name not in cols_by_table:
            cols_by_table[table_name] = _get_table_columns(conn, table_name, dialect)
        if col_name not in cols_by_table[table_name]:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}")
            cols_by_table[table_name].add(col_name)


def verify_blueprint_schema(conn) -> None:
    """Verify every required table and column exists after migration.

    Raises ``MigrationError`` if any required table or column is missing.
    """
    dialect = getattr(conn, "dialect", "sqlite")
    missing: List[str] = []
    for table_name, required_cols in _REQUIRED_SCHEMA_COLUMNS.items():
        actual_cols = _get_table_columns(conn, table_name, dialect)
        if not actual_cols:
            missing.append(f"table:{table_name}")
            continue
        absent = sorted(required_cols - actual_cols)
        if absent:
            missing.append(f"{table_name}({', '.join(absent)})")
    if missing:
        raise MigrationError(
            "Blueprint schema verification failed; missing required schema elements: "
            + "; ".join(missing)
        )


def _record_migration(conn, version: int, name: str) -> None:
    conn.execute(
        """
        INSERT INTO blueprint_schema_migrations (version, name, applied_at)
        VALUES (?, ?, ?)
        ON CONFLICT(version) DO NOTHING
        """,
        (version, name, time.time()),
    )


def get_applied_blueprint_migrations(conn) -> List[int]:
    """Return sorted list of applied blueprint migration versions."""
    rows = conn.execute(
        "SELECT version FROM blueprint_schema_migrations ORDER BY version ASC"
    ).fetchall()
    return [int(r["version"] if isinstance(r, dict) else r[0]) for r in rows]


def migrate_blueprint_schema(conn) -> List[int]:
    """Run versioned, idempotent blueprint schema migrations on SQLite or PostgreSQL.

    - Serializes concurrent startups on PostgreSQL with ``pg_advisory_xact_lock``.
    - Records each applied migration version in ``blueprint_schema_migrations``.
    - Never silently ignores required migration or index errors: logs full context
      and raises ``MigrationError`` so the caller rolls back the transaction and
      fails startup cleanly.
    - Verifies the final schema before returning.
    """
    dialect = getattr(conn, "dialect", "sqlite")

    if dialect == "sqlite":
        conn.execute("PRAGMA foreign_keys = ON")
    elif dialect == "postgresql":
        conn.execute(f"SELECT pg_advisory_xact_lock({BLUEPRINT_MIGRATION_LOCK_KEY})")

    # Migration ledger table (always ensured first)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS blueprint_schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at REAL NOT NULL
        )"""
    )

    applied: Set[int] = set(get_applied_blueprint_migrations(conn))

    # Version 1: Core blueprint tables
    current_version = 1
    current_name = "v1_create_blueprint_tables"
    try:
        for ddl in _TABLES:
            conn.execute(ddl)
        if current_version not in applied:
            _record_migration(conn, current_version, current_name)
            applied.add(current_version)
    except Exception as exc:
        logger.error(
            "Blueprint migration v%s (%s) failed: %s",
            current_version,
            current_name,
            exc,
            exc_info=True,
        )
        raise MigrationError(
            f"Blueprint migration v{current_version} ({current_name}) failed: {exc}"
        ) from exc

    # Version 2: Additive column upgrades for pre-existing tables (SQLite + PostgreSQL)
    current_version = 2
    current_name = "v2_additive_columns_pg_and_sqlite"
    try:
        _apply_additive_column_migrations(conn, dialect)
        if current_version not in applied:
            _record_migration(conn, current_version, current_name)
            applied.add(current_version)
    except Exception as exc:
        logger.error(
            "Blueprint migration v%s (%s) failed: %s",
            current_version,
            current_name,
            exc,
            exc_info=True,
        )
        raise MigrationError(
            f"Blueprint migration v{current_version} ({current_name}) failed: {exc}"
        ) from exc

    # Version 3: Required indexes (explicitly checked; never silently swallowed)
    current_version = 3
    current_name = "v3_required_blueprint_indexes"
    try:
        for ddl in _INDEXES:
            conn.execute(ddl)
        if current_version not in applied:
            _record_migration(conn, current_version, current_name)
            applied.add(current_version)
    except Exception as exc:
        logger.error(
            "Blueprint migration v%s (%s) failed: %s",
            current_version,
            current_name,
            exc,
            exc_info=True,
        )
        raise MigrationError(
            f"Blueprint migration v{current_version} ({current_name}) failed: {exc}"
        ) from exc

    # Final schema verification before declaring migration successful
    verify_blueprint_schema(conn)
    return sorted(applied)
