"""
Production-ready SQLite & PostgreSQL Storage Manager for eBay Filter Compatibility Registry.

Maintains relational integrity, JSON Schema validation (Draft 2020-12),
versioned capability history snapshotting, evidence logging, and test run tracking.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import jsonschema
from artemis.core.paths import runtime_directory

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "ebay-filter-capability.schema.json"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


class RegistryStore:
    """
    Relational storage engine for the eBay Filter Compatibility Registry.
    Supports SQLite (local embedded) and PostgreSQL (production server).
    """

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize the RegistryStore.

        Architectural policy (Phase 8.7):
        - RegistryStore persists mutable runtime capability/evidence/aspect data.
        - When ``db_path`` is omitted and a PostgreSQL URL is configured via
          ``REGISTRY_DATABASE_URL``, ``SHOPPING_DATABASE_URL``, or ``DATABASE_URL``,
          RegistryStore automatically shares that PostgreSQL database via
          ``backend.storage.connection.Connection`` so multiple hosts/workers
          never diverge on separate local SQLite files.
        - In production (``APP_ENV`` / ``ENVIRONMENT`` / ``ARTEMIS_ENV`` in
          ``production``/``prod``), implicit local SQLite fallback is rejected
          unless ``db_path == ':memory:'`` is explicitly passed for unit tests.
        - Local development and tests continue to support SQLite file paths or
          ``':memory:'`` seamlessly.
        """
        if db_path is None:
            configured_url = (
                os.getenv("REGISTRY_DATABASE_URL")
                or os.getenv("SHOPPING_DATABASE_URL")
                or os.getenv("DATABASE_URL")
                or ""
            ).strip()
            if configured_url.startswith(("postgresql://", "postgres://")):
                db_path = configured_url
            else:
                app_env = (
                    os.getenv("APP_ENV")
                    or os.getenv("ENVIRONMENT")
                    or os.getenv("ARTEMIS_ENV")
                    or ""
                ).strip().lower()
                if app_env in ("production", "prod"):
                    raise RuntimeError(
                        "Production environment requires a shared PostgreSQL database for "
                        "RegistryStore. Set REGISTRY_DATABASE_URL, SHOPPING_DATABASE_URL, or DATABASE_URL."
                    )
                db_path = str(runtime_directory() / "ebay_filter_registry.db")
        self.db_path = str(db_path)
        self.dialect = (
            "postgresql"
            if self.db_path.startswith(("postgresql://", "postgres://"))
            else "sqlite"
        )
        self._schema_validator: Optional[jsonschema.Draft202012Validator] = None
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._relational_mapper: Optional[Any] = None
        self._circuit_breaker_failures: int = 0
        self._circuit_breaker_open_until: float = 0.0
        self._circuit_breaker_threshold: int = 3
        self._circuit_breaker_cooldown_seconds: float = 30.0
        self._aspect_ttl_seconds: float = 7 * 86400.0  # 7-day TTL
        if self.db_path == ":memory:":
            self._mem_conn = sqlite3.connect(":memory:")
            self._mem_conn.row_factory = sqlite3.Row
            self._mem_conn.execute("PRAGMA foreign_keys = ON;")
        self._init_db()

    def is_circuit_breaker_open(self) -> bool:
        """Check if the circuit breaker is currently open."""
        import time
        return self._circuit_breaker_open_until > time.time()

    def record_circuit_breaker_failure(self) -> None:
        """Record a failure and trip the circuit breaker if threshold reached."""
        import time
        self._circuit_breaker_failures += 1
        if self._circuit_breaker_failures >= self._circuit_breaker_threshold:
            self._circuit_breaker_open_until = time.time() + self._circuit_breaker_cooldown_seconds
            logger.warning(
                f"Taxonomy circuit breaker opened for {self._circuit_breaker_cooldown_seconds}s "
                f"after {self._circuit_breaker_failures} consecutive failures"
            )

    def record_circuit_breaker_success(self) -> None:
        """Reset the circuit breaker after a successful remote fetch."""
        self._circuit_breaker_failures = 0
        self._circuit_breaker_open_until = 0.0


    def _get_connection(self):
        """Create and return an active SQLite or PostgreSQL connection with foreign keys enabled."""
        if self._mem_conn is not None:
            return self._mem_conn
        if self.dialect == "postgresql":
            from backend.storage.connection import Connection
            return Connection(self.db_path, "postgresql")
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        """Create relational tables, indexes, and initial reference data if not existing."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if self.dialect == "postgresql":
                cursor.execute("SELECT pg_advisory_xact_lock(84976125)")

            # 1. Marketplaces
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS marketplaces (
                    marketplace_id TEXT PRIMARY KEY,
                    locale TEXT,
                    currency_code TEXT,
                    active INTEGER NOT NULL DEFAULT 1
                );
            """)

            # 2. Channels
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channels (
                    channel_id TEXT PRIMARY KEY CHECK (
                        channel_id IN ('website', 'android', 'ios', 'browse_api', 'taxonomy_api')
                    ),
                    display_name TEXT NOT NULL
                );
            """)

            # 3. Categories
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS categories (
                    marketplace_id TEXT NOT NULL REFERENCES marketplaces(marketplace_id),
                    category_tree_id TEXT NOT NULL,
                    category_tree_version TEXT,
                    category_id TEXT NOT NULL,
                    parent_category_id TEXT,
                    category_name TEXT,
                    is_leaf INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL,
                    PRIMARY KEY (marketplace_id, category_tree_id, category_id)
                );
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_categories_leaf
                ON categories (marketplace_id, category_tree_id)
                WHERE is_leaf = 1;
            """)

            # 4. Filter Definitions
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS filter_definitions (
                    id TEXT PRIMARY KEY,
                    filter_id TEXT NOT NULL UNIQUE,
                    canonical_name TEXT NOT NULL,
                    filter_type TEXT NOT NULL CHECK (
                        filter_type IN ('standard', 'category_aspect', 'sort', 'derived_constraint')
                    ),
                    description TEXT,
                    value_type TEXT NOT NULL DEFAULT 'unknown' CHECK (
                        value_type IN ('string', 'number', 'boolean', 'enum', 'range', 'multi_value', 'object', 'unknown')
                    ),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)

            # 5. Category Aspects
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS category_aspects (
                    id TEXT PRIMARY KEY,
                    marketplace_id TEXT NOT NULL,
                    category_tree_id TEXT NOT NULL,
                    category_id TEXT NOT NULL,
                    aspect_name TEXT NOT NULL,
                    aspect_name_normalized TEXT NOT NULL,
                    cardinality TEXT CHECK (cardinality IN ('single', 'multi', 'unknown')),
                    value_type TEXT NOT NULL DEFAULT 'unknown',
                    values_metadata TEXT NOT NULL DEFAULT '[]',
                    source TEXT NOT NULL DEFAULT 'taxonomy_api',
                    observed_at TEXT NOT NULL,
                    FOREIGN KEY (marketplace_id, category_tree_id, category_id)
                        REFERENCES categories (marketplace_id, category_tree_id, category_id),
                    UNIQUE (marketplace_id, category_tree_id, category_id, aspect_name_normalized)
                );
            """)

            # 6. Test Runs
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS test_runs (
                    id TEXT PRIMARY KEY,
                    suite_name TEXT NOT NULL,
                    environment TEXT NOT NULL,
                    marketplace_id TEXT NOT NULL REFERENCES marketplaces(marketplace_id),
                    build_version TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    status TEXT NOT NULL DEFAULT 'running' CHECK (
                        status IN ('running', 'passed', 'failed', 'partial', 'cancelled')
                    ),
                    metadata TEXT NOT NULL DEFAULT '{}'
                );
            """)

            # 7. Capabilities
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS capabilities (
                    id TEXT PRIMARY KEY,
                    filter_definition_id TEXT NOT NULL REFERENCES filter_definitions(id),
                    marketplace_id TEXT NOT NULL REFERENCES marketplaces(marketplace_id),
                    category_tree_id TEXT,
                    category_id TEXT,
                    channel_id TEXT NOT NULL REFERENCES channels(channel_id),
                    support_status TEXT NOT NULL DEFAULT 'unknown' CHECK (
                        support_status IN ('supported', 'partial', 'unsupported', 'unknown')
                    ),
                    support_mode TEXT NOT NULL DEFAULT 'none' CHECK (
                        support_mode IN ('native', 'derived', 'post_filter', 'metadata_only', 'none')
                    ),
                    verification_status TEXT NOT NULL DEFAULT 'unverified' CHECK (
                        verification_status IN ('unverified', 'passed', 'failed', 'stale')
                    ),
                    mapping TEXT NOT NULL DEFAULT '{}',
                    conditions TEXT NOT NULL DEFAULT '[]',
                    limitations TEXT NOT NULL DEFAULT '[]',
                    client_version TEXT,
                    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
                    valid_from TEXT,
                    valid_until TEXT,
                    verified_at TEXT,
                    last_test_run_id TEXT REFERENCES test_runs(id),
                    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (filter_definition_id, marketplace_id, category_id, channel_id)
                );
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_capabilities_lookup
                ON capabilities (marketplace_id, category_id, channel_id, support_status);
            """)

            # 8. Evidence
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS evidence (
                    id TEXT PRIMARY KEY,
                    capability_id TEXT NOT NULL REFERENCES capabilities(id),
                    evidence_type TEXT NOT NULL CHECK (
                        evidence_type IN ('official_documentation', 'ui_observation', 'api_response', 'automated_test', 'manual_review')
                    ),
                    source_uri TEXT,
                    content_hash TEXT,
                    observation TEXT NOT NULL DEFAULT '{}',
                    observed_at TEXT NOT NULL,
                    expires_at TEXT,
                    created_at TEXT NOT NULL
                );
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_evidence_capability_time
                ON evidence (capability_id, observed_at DESC);
            """)

            # 9. Test Results
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS test_results (
                    id TEXT PRIMARY KEY,
                    test_run_id TEXT NOT NULL REFERENCES test_runs(id),
                    capability_id TEXT NOT NULL REFERENCES capabilities(id),
                    case_id TEXT NOT NULL,
                    outcome TEXT NOT NULL CHECK (
                        outcome IN ('passed', 'failed', 'unknown', 'skipped', 'error')
                    ),
                    request_hash TEXT,
                    request_metadata TEXT NOT NULL DEFAULT '{}',
                    response_metadata TEXT NOT NULL DEFAULT '{}',
                    metrics TEXT NOT NULL DEFAULT '{}',
                    error_details TEXT,
                    tested_at TEXT NOT NULL
                );
            """)

            # 10. Capability History
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS capability_history (
                    id TEXT PRIMARY KEY,
                    capability_id TEXT NOT NULL REFERENCES capabilities(id),
                    revision INTEGER NOT NULL,
                    snapshot TEXT NOT NULL,
                    change_reason TEXT,
                    changed_at TEXT NOT NULL,
                    changed_by TEXT,
                    UNIQUE (capability_id, revision)
                );
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_capability_history_lookup
                ON capability_history (capability_id, revision);
            """)

            # 11. Registry Releases — versioned point-in-time snapshots of the full matrix
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS registry_releases (
                    id TEXT PRIMARY KEY,
                    release_tag TEXT NOT NULL UNIQUE,
                    release_type TEXT NOT NULL DEFAULT 'patch' CHECK (
                        release_type IN ('major', 'minor', 'patch', 'hotfix')
                    ),
                    marketplace_id TEXT NOT NULL REFERENCES marketplaces(marketplace_id),
                    category_scope TEXT NOT NULL DEFAULT '[]',
                    filter_count INTEGER NOT NULL DEFAULT 0,
                    channel_count INTEGER NOT NULL DEFAULT 5,
                    snapshot TEXT NOT NULL DEFAULT '{}',
                    change_summary TEXT,
                    released_at TEXT NOT NULL,
                    released_by TEXT NOT NULL DEFAULT 'system',
                    is_current INTEGER NOT NULL DEFAULT 0
                );
            """)


            # Seed standard channels
            cursor.executemany("""
                INSERT INTO channels (channel_id, display_name)
                VALUES (?, ?)
                ON CONFLICT (channel_id) DO UPDATE SET display_name = excluded.display_name;
            """, [
                ("website", "Desktop Website"),
                ("android", "Android Application"),
                ("ios", "iOS Application"),
                ("browse_api", "Browse API"),
                ("taxonomy_api", "Taxonomy API")
            ])

            # Seed standard global marketplaces
            cursor.executemany("""
                INSERT INTO marketplaces (marketplace_id, locale, currency_code, active)
                VALUES (?, ?, ?, 1)
                ON CONFLICT (marketplace_id) DO NOTHING;
            """, [
                ("EBAY_US", "en-US", "USD"),
                ("EBAY_GB", "en-GB", "GBP"),
                ("EBAY_DE", "de-DE", "EUR"),
                ("EBAY_AU", "en-AU", "AUD"),
                ("EBAY_CA", "en-CA", "CAD"),
                ("EBAY_FR", "fr-FR", "EUR"),
                ("EBAY_IT", "it-IT", "EUR"),
                ("EBAY_ES", "es-ES", "EUR"),
                ("EBAY_JP", "ja-JP", "JPY"),
                ("EBAY_IN", "en-IN", "INR"),
                ("EBAY_NL", "nl-NL", "EUR"),
                ("EBAY_BE", "nl-BE", "EUR"),
                ("EBAY_AT", "de-AT", "EUR"),
                ("EBAY_CH", "de-CH", "CHF"),
                ("EBAY_IE", "en-IE", "EUR"),
                ("EBAY_PL", "pl-PL", "PLN"),
                ("EBAY_SG", "en-SG", "SGD"),
                ("EBAY_MY", "en-MY", "MYR"),
                ("EBAY_PH", "en-PH", "PHP"),
                ("EBAY_HK", "zh-HK", "HKD"),
            ])

            # 12. API Capabilities
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS api_capabilities (
                    id TEXT PRIMARY KEY,
                    filter_id TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    http_method TEXT NOT NULL DEFAULT 'GET',
                    parameter_name TEXT NOT NULL,
                    is_supported INTEGER NOT NULL DEFAULT 1,
                    support_mode TEXT NOT NULL DEFAULT 'native',
                    verification_status TEXT NOT NULL DEFAULT 'unverified',
                    depends_on TEXT,
                    last_verified_at TEXT
                );
            """)

            # 13. UI Observations
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS ui_observations (
                    id TEXT PRIMARY KEY,
                    filter_id TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    platform TEXT NOT NULL CHECK (platform IN ('website', 'android', 'ios')),
                    ui_control_type TEXT NOT NULL,
                    category_id TEXT,
                    is_present INTEGER NOT NULL DEFAULT 1,
                    observed_at TEXT NOT NULL
                );
            """)

            # 14. Price Bands
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS price_bands (
                    band_id TEXT PRIMARY KEY,
                    band_name TEXT NOT NULL,
                    min_price REAL NOT NULL,
                    max_price REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD'
                );
            """)

            # 15. Filter Aliases
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS filter_aliases (
                    id TEXT PRIMARY KEY,
                    alias_name TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    filter_id TEXT NOT NULL,
                    scope_category_id TEXT
                );
            """)

            # 16. Category Filter Map
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS category_filter_map (
                    category_id TEXT NOT NULL,
                    filter_id TEXT NOT NULL,
                    is_applicable INTEGER NOT NULL DEFAULT 1,
                    mandatory INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL,
                    PRIMARY KEY (category_id, filter_id)
                );
            """)

            # 17. Filter Registry View
            cursor.execute("""
                CREATE VIEW IF NOT EXISTS filter_registry AS
                SELECT
                    fd.id,
                    fd.filter_id,
                    fd.canonical_name,
                    fd.filter_id AS source_name,
                    fd.filter_type AS filter_family,
                    'global' AS scope_type,
                    NULL AS category_id,
                    fd.value_type,
                    fd.description,
                    CASE WHEN fd.filter_id = 'price' THEN 'priceCurrency' ELSE NULL END AS depends_on
                FROM filter_definitions fd;
            """)

            conn.commit()

    @property
    def relational_mapper(self) -> Any:
        """Access the Relational Filter Mapper for executing all 12 SQL JOIN types."""
        if self._relational_mapper is None:
            from backend.filters.filter_relational_mapper import FilterRelationalMapper
            self._relational_mapper = FilterRelationalMapper(self._get_connection())
        return self._relational_mapper

    @property
    def relationship_engine(self) -> Any:
        """Access the Filter Relationship Engine for logical mapping rules."""
        from backend.filters.filter_relationship_engine import FilterRelationshipEngine
        return FilterRelationshipEngine()

    @property
    def schema_validator(self) -> jsonschema.Draft202012Validator:

        """Lazily load and compile JSON Schema Draft 2020-12 validator."""
        if self._schema_validator is None:
            if not SCHEMA_PATH.exists():
                raise FileNotFoundError(f"JSON schema file not found at {SCHEMA_PATH}")
            with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
                schema_doc = json.load(f)
            self._schema_validator = jsonschema.Draft202012Validator(schema_doc)
        return self._schema_validator

    def validate_capability_document(self, doc: Dict[str, Any]) -> Tuple[bool, List[str]]:
        """
        Validate a capability document against JSON Schema Draft 2020-12.
        :return: (is_valid, error_messages)
        """
        errors = [err.message for err in self.schema_validator.iter_errors(doc)]
        return len(errors) == 0, errors

    def register_filter_definition(
        self,
        filter_id: str,
        canonical_name: str,
        filter_type: str,
        description: Optional[str] = None,
        value_type: str = "unknown"
    ) -> str:
        """
        Register or retrieve an internal filter definition.
        :return: Filter definition UUID string.
        """
        now = utc_now_iso()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM filter_definitions WHERE filter_id = ?", (filter_id,))
            row = cursor.fetchone()
            if row:
                return row["id"]

            new_id = str(uuid.uuid4())
            cursor.execute("""
                INSERT INTO filter_definitions (id, filter_id, canonical_name, filter_type, description, value_type, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """, (new_id, filter_id, canonical_name, filter_type, description, value_type, now, now))
            conn.commit()
            return new_id

    def register_category(
        self,
        marketplace_id: str,
        category_tree_id: str,
        category_id: str,
        category_name: str,
        is_leaf: bool = True,
        parent_category_id: Optional[str] = None,
        category_tree_version: Optional[str] = None
    ) -> None:
        """Register category tree leaf nodes."""
        now = utc_now_iso()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO categories (
                    marketplace_id, category_tree_id, category_tree_version, category_id,
                    parent_category_id, category_name, is_leaf, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (marketplace_id, category_tree_id, category_id)
                DO UPDATE SET category_tree_version = excluded.category_tree_version,
                              parent_category_id = excluded.parent_category_id,
                              category_name = excluded.category_name,
                              is_leaf = excluded.is_leaf,
                              observed_at = excluded.observed_at;
            """, (marketplace_id, category_tree_id, category_tree_version, category_id, parent_category_id, category_name, 1 if is_leaf else 0, now))
            conn.commit()

    def upsert_capability(
        self,
        filter_id: str,
        channel_id: str,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        category_tree_id: Optional[str] = None,
        support_status: str = "unknown",
        support_mode: str = "none",
        verification_status: str = "unverified",
        mapping: Optional[Dict[str, Any]] = None,
        conditions: Optional[List[str]] = None,
        limitations: Optional[List[str]] = None,
        client_version: Optional[str] = None,
        confidence: Optional[float] = None,
        valid_from: Optional[str] = None,
        valid_until: Optional[str] = None,
        verified_at: Optional[str] = None,
        last_test_run_id: Optional[str] = None,
        change_reason: str = "capability_upsert",
        changed_by: str = "system"
    ) -> Dict[str, Any]:
        """
        Create or update a capability record with automated revision incrementing
        and historical snapshotting into capability_history.
        """
        now = utc_now_iso()
        mapping = mapping or {}
        conditions = conditions or []
        limitations = limitations or []

        mapping_json = json.dumps(mapping, sort_keys=True)
        conditions_json = json.dumps(conditions, sort_keys=True)
        limitations_json = json.dumps(limitations, sort_keys=True)

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Ensure filter definition exists
            cursor.execute("SELECT id FROM filter_definitions WHERE filter_id = ?", (filter_id,))
            fd_row = cursor.fetchone()
            if not fd_row:
                fd_id = self.register_filter_definition(
                    filter_id=filter_id,
                    canonical_name=filter_id.replace("_", " ").title(),
                    filter_type="standard" if category_id is None else "category_aspect"
                )
            else:
                fd_id = fd_row["id"]

            # Check if capability row exists
            if category_id is None:
                cursor.execute("""
                    SELECT * FROM capabilities
                    WHERE filter_definition_id = ? AND marketplace_id = ? AND category_id IS NULL AND channel_id = ?;
                """, (fd_id, marketplace_id, channel_id))
            else:
                cursor.execute("""
                    SELECT * FROM capabilities
                    WHERE filter_definition_id = ? AND marketplace_id = ? AND category_id = ? AND channel_id = ?;
                """, (fd_id, marketplace_id, category_id, channel_id))

            existing = cursor.fetchone()

            if existing:
                cap_id = existing["id"]
                current_rev = existing["revision"]

                # Take snapshot of existing state before updating
                snapshot = dict(existing)
                cursor.execute("""
                    INSERT INTO capability_history (
                        id, capability_id, revision, snapshot, change_reason, changed_at, changed_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """, (
                    str(uuid.uuid4()),
                    cap_id,
                    current_rev,
                    json.dumps(snapshot),
                    change_reason,
                    now,
                    changed_by
                ))

                new_rev = current_rev + 1
                cursor.execute("""
                    UPDATE capabilities SET
                        category_tree_id = ?,
                        support_status = ?,
                        support_mode = ?,
                        verification_status = ?,
                        mapping = ?,
                        conditions = ?,
                        limitations = ?,
                        client_version = ?,
                        confidence = ?,
                        valid_from = ?,
                        valid_until = ?,
                        verified_at = ?,
                        last_test_run_id = ?,
                        revision = ?,
                        updated_at = ?
                    WHERE id = ?;
                """, (
                    category_tree_id,
                    support_status,
                    support_mode,
                    verification_status,
                    mapping_json,
                    conditions_json,
                    limitations_json,
                    client_version,
                    confidence,
                    valid_from,
                    valid_until,
                    verified_at,
                    last_test_run_id,
                    new_rev,
                    now,
                    cap_id
                ))
            else:
                cap_id = str(uuid.uuid4())
                new_rev = 1
                cursor.execute("""
                    INSERT INTO capabilities (
                        id, filter_definition_id, marketplace_id, category_tree_id, category_id,
                        channel_id, support_status, support_mode, verification_status, mapping,
                        conditions, limitations, client_version, confidence, valid_from, valid_until,
                        verified_at, last_test_run_id, revision, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    cap_id,
                    fd_id,
                    marketplace_id,
                    category_tree_id,
                    category_id,
                    channel_id,
                    support_status,
                    support_mode,
                    verification_status,
                    mapping_json,
                    conditions_json,
                    limitations_json,
                    client_version,
                    confidence,
                    valid_from,
                    valid_until,
                    verified_at,
                    last_test_run_id,
                    new_rev,
                    now,
                    now
                ))

            conn.commit()

            return {
                "id": cap_id,
                "filter_id": filter_id,
                "channel_id": channel_id,
                "marketplace_id": marketplace_id,
                "category_id": category_id,
                "support_status": support_status,
                "support_mode": support_mode,
                "verification_status": verification_status,
                "revision": new_rev,
                "updated_at": now
            }

    def get_capability(
        self,
        filter_id: str,
        channel_id: str,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        allow_global_fallback: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Retrieve capability record with optional fallback from category-specific to global filter.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 1. Look up category-specific record first if category_id provided
            if category_id is not None:
                cursor.execute("""
                    SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                    FROM capabilities c
                    JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                    WHERE fd.filter_id = ?
                      AND c.channel_id = ?
                      AND c.marketplace_id = ?
                      AND c.category_id = ?;
                """, (filter_id, channel_id, marketplace_id, category_id))
                row = cursor.fetchone()
                if row:
                    return self._format_capability_row(row)

                # Attempt dynamic write-through if capability for this category was not yet loaded
                self.get_category_aspects(marketplace_id, category_id)
                cursor.execute("""
                    SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                    FROM capabilities c
                    JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                    WHERE fd.filter_id = ?
                      AND c.channel_id = ?
                      AND c.marketplace_id = ?
                      AND c.category_id = ?;
                """, (filter_id, channel_id, marketplace_id, category_id))
                row = cursor.fetchone()
                if row:
                    return self._format_capability_row(row)

            # 2. Look up global record (category_id IS NULL)
            if allow_global_fallback:
                cursor.execute("""
                    SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                    FROM capabilities c
                    JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                    WHERE fd.filter_id = ?
                      AND c.channel_id = ?
                      AND c.marketplace_id = ?
                      AND c.category_id IS NULL;
                """, (filter_id, channel_id, marketplace_id))
                row = cursor.fetchone()
                if row:
                    return self._format_capability_row(row)

            return None

    def get_all_channel_capabilities(
        self,
        filter_id: str,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None
    ) -> Dict[str, Optional[Dict[str, Any]]]:
        """
        Retrieve capability across all five channels: website, android, ios, browse_api, taxonomy_api.
        """
        channels = ["website", "android", "ios", "browse_api", "taxonomy_api"]
        results = {}
        for ch in channels:
            results[ch] = self.get_capability(
                filter_id=filter_id,
                channel_id=ch,
                marketplace_id=marketplace_id,
                category_id=category_id,
                allow_global_fallback=True
            )
        return results

    def record_evidence(
        self,
        capability_id: str,
        evidence_type: str,
        observation: Dict[str, Any],
        source_uri: Optional[str] = None,
        content_hash: Optional[str] = None,
        expires_at: Optional[str] = None
    ) -> str:
        """Record traceable verification evidence."""
        now = utc_now_iso()
        evidence_id = str(uuid.uuid4())
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO evidence (
                    id, capability_id, evidence_type, source_uri, content_hash,
                    observation, observed_at, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                evidence_id,
                capability_id,
                evidence_type,
                source_uri,
                content_hash,
                json.dumps(observation, sort_keys=True),
                now,
                expires_at,
                now
            ))
            conn.commit()
        return evidence_id

    def record_test_run(
        self,
        suite_name: str,
        environment: str,
        marketplace_id: str = "EBAY_US",
        build_version: Optional[str] = None,
        status: str = "running",
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Record test run metadata."""
        now = utc_now_iso()
        run_id = str(uuid.uuid4())
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO test_runs (
                    id, suite_name, environment, marketplace_id, build_version,
                    started_at, status, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                run_id,
                suite_name,
                environment,
                marketplace_id,
                build_version,
                now,
                status,
                json.dumps(metadata or {}, sort_keys=True)
            ))
            conn.commit()
        return run_id

    def record_test_result(
        self,
        test_run_id: str,
        capability_id: str,
        case_id: str,
        outcome: str,
        request_hash: Optional[str] = None,
        request_metadata: Optional[Dict[str, Any]] = None,
        response_metadata: Optional[Dict[str, Any]] = None,
        metrics: Optional[Dict[str, Any]] = None,
        error_details: Optional[Dict[str, Any]] = None
    ) -> str:
        """Record individual test result and link to capability."""
        now = utc_now_iso()
        result_id = str(uuid.uuid4())
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO test_results (
                    id, test_run_id, capability_id, case_id, outcome, request_hash,
                    request_metadata, response_metadata, metrics, error_details, tested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                result_id,
                test_run_id,
                capability_id,
                case_id,
                outcome,
                request_hash,
                json.dumps(request_metadata or {}, sort_keys=True),
                json.dumps(response_metadata or {}, sort_keys=True),
                json.dumps(metrics or {}, sort_keys=True),
                json.dumps(error_details) if error_details else None,
                now
            ))

            # Update capability verification status based on outcome
            verification_status = "passed" if outcome == "passed" else ("failed" if outcome == "failed" else "unverified")
            cursor.execute("""
                UPDATE capabilities SET
                    verification_status = ?,
                    verified_at = ?,
                    last_test_run_id = ?
                WHERE id = ?;
            """, (verification_status, now, test_run_id, capability_id))

            conn.commit()
        return result_id

    def get_capability_history(self, capability_id: str) -> List[Dict[str, Any]]:
        """Retrieve complete audit trail of prior revisions for a capability."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM capability_history
                WHERE capability_id = ?
                ORDER BY revision ASC;
            """, (capability_id,))
            rows = cursor.fetchall()
            history = []
            for r in rows:
                history.append({
                    "id": r["id"],
                    "capability_id": r["capability_id"],
                    "revision": r["revision"],
                    "snapshot": json.loads(r["snapshot"]),
                    "change_reason": r["change_reason"],
                    "changed_at": r["changed_at"],
                    "changed_by": r["changed_by"]
                })
            return history

    def mark_stale_if_expired(self) -> int:
        """
        Flag verification as 'stale' for any capability where evidence has expired
        or verification has exceeded validity duration.
        :return: Count of capabilities marked stale.
        """
        now = utc_now_iso()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE capabilities
                SET verification_status = 'stale', updated_at = ?
                WHERE verification_status = 'passed'
                  AND valid_until IS NOT NULL
                  AND valid_until < ?;
            """, (now, now))
            count = cursor.rowcount
            conn.commit()
            return count

    def _write_through_aspects_from_taxonomy(
        self,
        marketplace_id: str,
        category_id: str,
        category_tree_id: str = "0",
        category_tree_version: str = "v1.0",
    ) -> List[Dict[str, Any]]:
        """Fetch aspects from TaxonomyClient and write through to SQLite registry store."""
        try:
            from backend.ebay.taxonomy_client import TaxonomyClient
            raw_aspects = TaxonomyClient.get_aspects_sync(
                category_id=category_id,
                marketplace=marketplace_id,
                category_tree_id=category_tree_id,
                category_tree_version=category_tree_version,
            )
        except Exception as e:
            logger.warning(f"TaxonomyClient.get_aspects_sync raised an exception for Cat {category_id}: {e}")
            self.record_circuit_breaker_failure()
            return []

        if not raw_aspects:
            return []

        # Ensure category is registered in categories table
        try:
            self.register_category(
                marketplace_id=marketplace_id,
                category_tree_id=category_tree_id,
                category_id=category_id,
                category_name=f"Category {category_id}",
                is_leaf=True,
                category_tree_version=category_tree_version,
            )
        except Exception:
            pass

        now_iso = utc_now_iso()
        result: List[Dict[str, Any]] = []

        with self._get_connection() as conn:
            for a in raw_aspects:
                aspect_name = str(a.get("localizedAspectName") or "").strip()
                if not aspect_name:
                    continue

                cardinality = "single" if a.get("aspectConstraint", {}).get("itemToAspectCardinality") == "SINGLE" else "multi"
                data_type = str(a.get("aspectConstraint", {}).get("aspectDataType") or "STRING").lower()
                enum_vals = [
                    str(v.get("localizedValue"))
                    for v in (a.get("aspectValues") or [])
                    if v.get("localizedValue")
                ]
                value_type = "enum" if enum_vals else ("number" if data_type in ("numeric", "integer", "float") else "string")

                norm_key = aspect_name.lower().replace(" ", "_").replace("/", "_").replace("-", "_")
                full_fid = f"{norm_key}_{category_id}" if norm_key in ("brand", "color") else norm_key

                # Register filter definition
                try:
                    self.register_filter_definition(
                        filter_id=full_fid,
                        canonical_name=aspect_name,
                        filter_type="category_aspect",
                        value_type=value_type,
                    )
                except Exception:
                    pass

                aspect_id = str(uuid.uuid4())
                conn.execute("""
                    INSERT INTO category_aspects (
                        id, marketplace_id, category_tree_id, category_id,
                        aspect_name, aspect_name_normalized, cardinality, value_type,
                        values_metadata, source, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (marketplace_id, category_tree_id, category_id, aspect_name_normalized)
                    DO UPDATE SET cardinality = excluded.cardinality,
                                  value_type = excluded.value_type,
                                  values_metadata = excluded.values_metadata,
                                  source = excluded.source,
                                  observed_at = excluded.observed_at;
                """, (
                    aspect_id,
                    marketplace_id,
                    category_tree_id,
                    category_id,
                    aspect_name,
                    norm_key,
                    cardinality,
                    value_type,
                    json.dumps(enum_vals),
                    "taxonomy_api",
                    now_iso,
                ))

                result.append({
                    "id": aspect_id,
                    "aspect_name": aspect_name,
                    "aspect_name_normalized": norm_key,
                    "cardinality": cardinality,
                    "value_type": value_type,
                    "values_metadata": enum_vals,
                    "source": "taxonomy_api",
                    "observed_at": now_iso,
                })

            conn.commit()

        # Record honest per-channel capability status for each discovered taxonomy aspect.
        # Discovering an aspect in Taxonomy API proves taxonomy metadata ONLY;
        # Browse API filterability and UI support remain 'unverified' until independently verified.
        for item in result:
            aspect_name = item["aspect_name"]
            norm_key = item["aspect_name_normalized"]
            full_fid = f"{norm_key}_{category_id}" if norm_key in ("brand", "color") else norm_key
            enum_vals = item["values_metadata"]
            cardinality = item["cardinality"]
            value_type = item["value_type"]

            for ch in ["website", "android", "ios", "browse_api", "taxonomy_api"]:
                if ch in ("website", "android", "ios"):
                    mapping = {"kind": "ui_control_unverified", "label": aspect_name, "enum_values": enum_vals}
                    support_mode = "none"
                    support_status = "unknown"
                    ver_status = "unverified"
                elif ch == "browse_api":
                    mapping = {
                        "kind": "aspect_filter_unverified",
                        "parameter_name": "aspect_filter",
                        "aspect_name": aspect_name,
                        "operator": "equals",
                        "value_type": value_type,
                        "normalizer_id": "casefold_trim_v1",
                        "enum_values": enum_vals,
                    }
                    support_mode = "none"
                    support_status = "unknown"
                    ver_status = "unverified"
                else:  # taxonomy_api
                    mapping = {
                        "kind": "taxonomy_metadata",
                        "aspect_name": aspect_name,
                        "cardinality": cardinality,
                        "enum_values": enum_vals,
                    }
                    support_mode = "metadata_only"
                    support_status = "supported"
                    ver_status = "passed"

                try:
                    self.upsert_capability(
                        filter_id=full_fid,
                        channel_id=ch,
                        marketplace_id=marketplace_id,
                        category_id=category_id,
                        category_tree_id=category_tree_id,
                        support_status=support_status,
                        support_mode=support_mode,
                        verification_status=ver_status,
                        mapping=mapping,
                        conditions=[f"Discovered via Taxonomy API for category {category_id}; channel verification independent"],
                        change_reason=f"dynamic_aspect_discovery_cat_{category_id}",
                    )
                except Exception:
                    pass

        self.record_circuit_breaker_success()
        result.sort(key=lambda x: x["aspect_name"])
        return result

    def get_category_aspects(
        self,
        marketplace_id: str,
        category_id: str,
        category_tree_id: str = "0",
        category_tree_version: str = "v1.0",
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Retrieve all registered taxonomy aspects for a specific leaf category.
        Acts as a write-through cache: if not cached or stale (>7 days TTL),
        resolves dynamically from live/cached eBay Taxonomy API.
        """
        cid_str = str(category_id or "").strip()
        if not cid_str:
            return []

        rows: List[sqlite3.Row] = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, aspect_name, aspect_name_normalized, cardinality,
                       value_type, values_metadata, source, observed_at
                FROM category_aspects
                WHERE marketplace_id = ?
                  AND category_tree_id = ?
                  AND category_id = ?
                ORDER BY aspect_name;
            """, (marketplace_id, category_tree_id, cid_str))
            rows = cursor.fetchall()

        is_fresh = False
        if rows and not force_refresh:
            try:
                obs_time_str = rows[0]["observed_at"]
                obs_dt = datetime.fromisoformat(obs_time_str.replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - obs_dt).total_seconds()
                if age < self._aspect_ttl_seconds:
                    is_fresh = True
            except Exception:
                is_fresh = True

        if is_fresh and rows:
            result = []
            for r in rows:
                d = dict(r)
                d["values_metadata"] = json.loads(d.get("values_metadata") or "[]")
                result.append(d)
            return result

        # Cache miss or stale: attempt write-through from TaxonomyClient
        if not self.is_circuit_breaker_open():
            aspects = self._write_through_aspects_from_taxonomy(
                marketplace_id=marketplace_id,
                category_id=cid_str,
                category_tree_id=category_tree_id,
                category_tree_version=category_tree_version,
            )
            if aspects:
                return aspects

        # Circuit breaker open or write-through failed: return stale cache fallback if available
        if rows:
            result = []
            for r in rows:
                d = dict(r)
                d["values_metadata"] = json.loads(d.get("values_metadata") or "[]")
                result.append(d)
            return result

        return []

    def get_supported_capabilities_for_category(
        self,
        marketplace_id: str,
        category_id: Optional[str],
        channel_id: str = "browse_api",
        min_support_status: str = "supported"
    ) -> List[Dict[str, Any]]:
        """
        Retrieve all capability records for a given channel and category that are
        at least at the specified support level ('supported' or 'partial').

        This is the primary runtime planning query used by the CompatibilityResolver
        to enumerate what filters can be safely applied before building API parameters.
        """
        if category_id is not None:
            self.get_category_aspects(marketplace_id, category_id)

        with self._get_connection() as conn:
            cursor = conn.cursor()

            allowed_statuses = {"supported"}
            if min_support_status == "partial":
                allowed_statuses.add("partial")

            placeholders = ",".join("?" * len(allowed_statuses))

            if category_id is not None:
                cursor.execute(f"""
                    SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                    FROM capabilities c
                    JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                    WHERE c.marketplace_id = ?
                      AND c.channel_id = ?
                      AND c.support_status IN ({placeholders})
                      AND (c.category_id = ? OR c.category_id IS NULL)
                    ORDER BY fd.filter_id;
                """, (marketplace_id, channel_id, *list(allowed_statuses), category_id))
            else:
                cursor.execute(f"""
                    SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                    FROM capabilities c
                    JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                    WHERE c.marketplace_id = ?
                      AND c.channel_id = ?
                      AND c.support_status IN ({placeholders})
                      AND c.category_id IS NULL
                    ORDER BY fd.filter_id;
                """, (marketplace_id, channel_id, *list(allowed_statuses)))

            rows = cursor.fetchall()
            return [self._format_capability_row(r) for r in rows]

    def get_filter_matrix_summary(
        self,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Build a per-channel filter support coverage summary for reporting and AI safe-claims.

        Returns:
            Dict with channel_id -> {supported_count, post_filter_count, unsupported_count,
                                      metadata_only_count, total_count, coverage_pct}
        """
        channels = ["website", "android", "ios", "browse_api", "taxonomy_api"]
        summary: Dict[str, Any] = {}

        with self._get_connection() as conn:
            cursor = conn.cursor()
            for ch in channels:
                if category_id is not None:
                    cursor.execute("""
                        SELECT support_status, support_mode, COUNT(*) as cnt
                        FROM capabilities
                        WHERE marketplace_id = ?
                          AND channel_id = ?
                          AND (category_id = ? OR category_id IS NULL)
                        GROUP BY support_status, support_mode;
                    """, (marketplace_id, ch, category_id))
                else:
                    cursor.execute("""
                        SELECT support_status, support_mode, COUNT(*) as cnt
                        FROM capabilities
                        WHERE marketplace_id = ?
                          AND channel_id = ?
                          AND category_id IS NULL
                        GROUP BY support_status, support_mode;
                    """, (marketplace_id, ch))

                rows = cursor.fetchall()
                ch_stats: Dict[str, int] = {
                    "supported_native": 0,
                    "supported_post_filter": 0,
                    "supported_metadata_only": 0,
                    "unsupported": 0,
                    "unknown": 0,
                    "total": 0,
                }
                for r in rows:
                    cnt = r["cnt"]
                    ch_stats["total"] += cnt
                    status = r["support_status"]
                    mode = r["support_mode"]
                    if status == "supported" and mode in ("native", "derived"):
                        ch_stats["supported_native"] += cnt
                    elif status == "supported" and mode == "post_filter":
                        ch_stats["supported_post_filter"] += cnt
                    elif status == "supported" and mode == "metadata_only":
                        ch_stats["supported_metadata_only"] += cnt
                    elif status == "unsupported":
                        ch_stats["unsupported"] += cnt
                    else:
                        ch_stats["unknown"] += cnt

                total = ch_stats["total"] or 1
                ch_stats["api_enforceable_pct"] = round(
                    ch_stats["supported_native"] / total * 100.0, 1
                )
                summary[ch] = ch_stats

        return summary

    def create_release(
        self,
        release_tag: str,
        release_type: str = "patch",
        marketplace_id: str = "EBAY_US",
        category_scope: Optional[List[str]] = None,
        change_summary: Optional[str] = None,
        released_by: str = "system",
        set_as_current: bool = True
    ) -> Dict[str, Any]:
        """
        Create a versioned point-in-time snapshot release of the full capability registry.
        Captures all capabilities for point-in-time audits and regression comparisons.
        """
        now = utc_now_iso()
        rel_id = str(uuid.uuid4())
        scope = category_scope or []

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Gather all capabilities for marketplace
            cursor.execute("""
                SELECT c.*, fd.filter_id, fd.canonical_name, fd.filter_type, fd.value_type
                FROM capabilities c
                JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                WHERE c.marketplace_id = ?;
            """, (marketplace_id,))
            rows = cursor.fetchall()

            snapshot_caps = [self._format_capability_row(r) for r in rows]
            unique_filter_ids = len({r["filter_id"] for r in rows})
            unique_channels = len({r["channel_id"] for r in rows}) or 5

            snapshot_payload = {
                "release_tag": release_tag,
                "release_type": release_type,
                "marketplace_id": marketplace_id,
                "released_at": now,
                "released_by": released_by,
                "filter_count": unique_filter_ids,
                "capability_count": len(snapshot_caps),
                "capabilities": snapshot_caps,
            }

            if set_as_current:
                cursor.execute("""
                    UPDATE registry_releases
                    SET is_current = 0
                    WHERE marketplace_id = ?;
                """, (marketplace_id,))

            cursor.execute("""
                INSERT INTO registry_releases (
                    id, release_tag, release_type, marketplace_id,
                    category_scope, filter_count, channel_count,
                    snapshot, change_summary, released_at, released_by, is_current
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """, (
                rel_id,
                release_tag,
                release_type,
                marketplace_id,
                json.dumps(scope),
                unique_filter_ids,
                unique_channels,
                json.dumps(snapshot_payload),
                change_summary,
                now,
                released_by,
                1 if set_as_current else 0
            ))
            conn.commit()

            return {
                "id": rel_id,
                "release_tag": release_tag,
                "release_type": release_type,
                "marketplace_id": marketplace_id,
                "filter_count": unique_filter_ids,
                "channel_count": unique_channels,
                "is_current": set_as_current,
                "released_at": now,
                "change_summary": change_summary
            }

    def get_release(self, release_tag: str) -> Optional[Dict[str, Any]]:
        """Retrieve a specific release by its tag."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM registry_releases WHERE release_tag = ?;
            """, (release_tag,))
            row = cursor.fetchone()
            if not row:
                return None
            d = dict(row)
            d["category_scope"] = json.loads(d.get("category_scope") or "[]")
            d["snapshot"] = json.loads(d.get("snapshot") or "{}")
            d["is_current"] = bool(d.get("is_current"))
            return d

    def get_current_release(self, marketplace_id: str = "EBAY_US") -> Optional[Dict[str, Any]]:
        """Retrieve the currently active release for a marketplace."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM registry_releases
                WHERE marketplace_id = ? AND is_current = 1
                ORDER BY released_at DESC LIMIT 1;
            """, (marketplace_id,))
            row = cursor.fetchone()
            if not row:
                return None
            d = dict(row)
            d["category_scope"] = json.loads(d.get("category_scope") or "[]")
            d["snapshot"] = json.loads(d.get("snapshot") or "{}")
            d["is_current"] = True
            return d

    def list_releases(self, marketplace_id: str = "EBAY_US") -> List[Dict[str, Any]]:
        """List all releases for a marketplace in reverse chronological order."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, release_tag, release_type, marketplace_id,
                       category_scope, filter_count, channel_count,
                       change_summary, released_at, released_by, is_current
                FROM registry_releases
                WHERE marketplace_id = ?
                ORDER BY released_at DESC;
            """, (marketplace_id,))
            rows = cursor.fetchall()
            releases = []
            for r in rows:
                d = dict(r)
                d["category_scope"] = json.loads(d.get("category_scope") or "[]")
                d["is_current"] = bool(d.get("is_current"))
                releases.append(d)
            return releases

    def to_capability_document(self, capability_data: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a stored capability row into a JSON Schema Draft 2020-12 capability document."""
        return {
            "schema_version": "1.0.0",
            "filter_id": capability_data["filter_id"],
            "filter_type": capability_data.get("filter_type", "standard"),
            "scope": {
                "marketplace_id": capability_data["marketplace_id"],
                "category_id": capability_data.get("category_id"),
                "category_tree_id": capability_data.get("category_tree_id"),
                "category_tree_version": None,
                "locale": "en-US"
            },
            "channel": capability_data["channel_id"],
            "support": {
                "status": capability_data["support_status"],
                "mode": capability_data["support_mode"],
                "conditions": capability_data.get("conditions", []),
                "limitations": capability_data.get("limitations", [])
            },
            "verification": {
                "status": capability_data["verification_status"],
                "verified_at": capability_data.get("verified_at"),
                "test_run_id": capability_data.get("last_test_run_id"),
                "confidence": capability_data.get("confidence")
            },
            "mapping": capability_data.get("mapping", {"kind": "none"}),
            "client_version": capability_data.get("client_version"),
            "evidence_ids": [],
            "valid_from": capability_data.get("valid_from"),
            "valid_until": capability_data.get("valid_until"),
            "updated_at": capability_data.get("updated_at", utc_now_iso())
        }

    def _format_capability_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        """Parse JSON columns from SQLite row and return structured dictionary."""
        d = dict(row)
        d["mapping"] = json.loads(d.get("mapping") or "{}")
        d["conditions"] = json.loads(d.get("conditions") or "[]")
        d["limitations"] = json.loads(d.get("limitations") or "[]")
        return d

    def seed_default_matrix(self, include_legacy_category_seeds: bool = False) -> None:
        """
        Seed global eBay Browse API / platform protocol filter contracts across channels.
        Does NOT seed hardcoded category IDs, brand lists, or category aspect matrices
        unless ``include_legacy_category_seeds=True`` is explicitly requested.
        """
        standard_filters = [
            {
                "filter_id": "price",
                "canonical_name": "Price Range",
                "filter_type": "standard",
                "value_type": "range",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Price"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Price"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Price"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "price:[{min}..{max}]"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "condition",
                "canonical_name": "Item Condition",
                "filter_type": "standard",
                "value_type": "enum",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Condition"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Condition"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Condition"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "conditions:{{{codes}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "buying_option",
                "canonical_name": "Buying Format",
                "filter_type": "standard",
                "value_type": "enum",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Buying Format"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Buying Format"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Buying Format"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "buyingOptions:{{{option}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "free_shipping",
                "canonical_name": "Free Shipping",
                "filter_type": "standard",
                "value_type": "boolean",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Free Shipping"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Free Shipping"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Free Shipping"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "maxDeliveryCost:0"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "returns_accepted",
                "canonical_name": "Returns Accepted",
                "filter_type": "standard",
                "value_type": "boolean",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Returns Accepted"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Returns Accepted"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Returns Accepted"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "returnsAccepted:true"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "sellers",
                "canonical_name": "Include Sellers",
                "filter_type": "standard",
                "value_type": "multi_value",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Seller"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Seller"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Seller"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "sellers:{{{sellers}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "seller_rating",
                "canonical_name": "Seller Feedback Rating",
                "filter_type": "derived_constraint",
                "value_type": "number",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Seller Rating"},
                    "android": {"mode": "post_filter", "kind": "ui_control", "label": "Seller Rating"},
                    "ios": {"mode": "post_filter", "kind": "ui_control", "label": "Seller Rating"},
                    "browse_api": {"mode": "post_filter", "kind": "local_predicate", "parameter_name": None, "operator": ">="},
                    "taxonomy_api": {"mode": "none", "kind": "none"}
                }
            },
            {
                "filter_id": "bid_count",
                "canonical_name": "Auction Bid Count",
                "filter_type": "standard",
                "value_type": "range",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Bids"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Bids"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Bids"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "bidCount:[{min}..{max}]"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "search_in_description",
                "canonical_name": "Search In Description",
                "filter_type": "standard",
                "value_type": "boolean",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Description"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Description"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Description"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "searchInDescription:true"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "charity_only",
                "canonical_name": "Charity Listings Only",
                "filter_type": "standard",
                "value_type": "boolean",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Charity"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Charity"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Charity"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "charityOnly:true"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "seller_account_types",
                "canonical_name": "Seller Account Type",
                "filter_type": "standard",
                "value_type": "enum",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Seller Type"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Seller Type"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Seller Type"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "sellerAccountTypes:{{{type}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "qualified_programs",
                "canonical_name": "Qualified Programs",
                "filter_type": "standard",
                "value_type": "enum",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Programs"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Programs"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Programs"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "qualifiedPrograms:{{{programs}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "delivery_postal_code",
                "canonical_name": "Delivery Postal Code",
                "filter_type": "standard",
                "value_type": "string",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Delivery Zip"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Delivery Zip"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Delivery Zip"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "deliveryPostalCode:{zip}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "delivery_country",
                "canonical_name": "Delivery Country",
                "filter_type": "standard",
                "value_type": "string",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Delivery Country"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Delivery Country"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Delivery Country"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "deliveryCountry:{country}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "exclude_category_ids",
                "canonical_name": "Exclude Categories",
                "filter_type": "standard",
                "value_type": "multi_value",
                "channels": {
                    "website": {"mode": "none", "kind": "none"},
                    "android": {"mode": "none", "kind": "none"},
                    "ios": {"mode": "none", "kind": "none"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "excludeCategoryIds:{{{category_ids}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "payment_methods",
                "canonical_name": "Payment Methods",
                "filter_type": "standard",
                "value_type": "enum",
                "channels": {
                    "website": {"mode": "native", "kind": "ui_control", "label": "Payment"},
                    "android": {"mode": "native", "kind": "ui_control", "label": "Payment"},
                    "ios": {"mode": "native", "kind": "ui_control", "label": "Payment"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "paymentMethods:{{{methods}}}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            },
            {
                "filter_id": "priority_listing",
                "canonical_name": "Promoted Priority Listing",
                "filter_type": "standard",
                "value_type": "boolean",
                "channels": {
                    "website": {"mode": "none", "kind": "none"},
                    "android": {"mode": "none", "kind": "none"},
                    "ios": {"mode": "none", "kind": "none"},
                    "browse_api": {"mode": "native", "kind": "browse_filter", "parameter_name": "filter", "operator": "priorityListing:{true}"},
                    "taxonomy_api": {"mode": "metadata_only", "kind": "taxonomy_metadata", "aspect_name": None}
                }
            }
        ]

        # Seed global standard filters
        for f in standard_filters:
            fd_id = self.register_filter_definition(
                filter_id=f["filter_id"],
                canonical_name=f["canonical_name"],
                filter_type=f["filter_type"],
                value_type=f["value_type"]
            )
            for ch_id, ch_info in f["channels"].items():
                mode = ch_info["mode"]
                status = "supported" if mode in ("native", "derived", "post_filter", "metadata_only") else ("unsupported" if mode == "none" else "unknown")
                ver_status = "passed" if mode in ("native", "post_filter", "derived", "metadata_only") else "unverified"
                self.upsert_capability(
                    filter_id=f["filter_id"],
                    channel_id=ch_id,
                    marketplace_id="EBAY_US",
                    category_id=None,
                    support_status=status,
                    support_mode=mode,
                    verification_status=ver_status,
                    mapping=ch_info,
                    conditions=["Active eBay US marketplace query"],
                    change_reason="initial_matrix_seed"
                )

        # Category-specific seeds are intentionally disabled by default in runtime.
        # Categories and aspects are discovered dynamically via eBay Taxonomy API +
        # learn_category_from_taxonomy(). Legacy bootstrap seeds are strictly opt-in
        # and are NEVER labeled as live 'taxonomy_api' or 'passed'.
        if include_legacy_category_seeds:
            legacy_nodes = [
                ("9355", "Cell Phones & Smartphones"),
                ("177", "PC Laptops & Netbooks"),
            ]
            for cat_id, cat_name in legacy_nodes:
                self.register_category("EBAY_US", "0", cat_id, cat_name, is_leaf=True)

        # Seed relational mapping tables (universal API contracts & platform UI observations)
        self.relational_mapper.seed_relational_data()

    # =========================================================================
    # Phase 8.8 — Universal Dynamic Category Discovery & Learning
    # =========================================================================

    def learn_category_from_taxonomy(
        self,
        *,
        marketplace_id: str,
        category_id: str,
        category_name: str,
        taxonomy_aspects: List[Dict[str, Any]],
        category_tree_id: str = "0",
        category_tree_version: str = "v1.0",
        browse_refinement_aspects: Optional[Dict[str, Any]] = None,
        compatibility_supported: bool = False,
        is_leaf: bool = True,
        source: str = "taxonomy_api",
    ) -> Dict[str, Any]:
        """Dynamically onboard or refresh ANY eBay category from Taxonomy + Browse evidence.

        - Requires ZERO hardcoded category IDs or predefined attribute lists.
        - Preserves provenance (``source``, ``observed_at``, ``category_tree_version``).
        - Never overwrites existing verified non-empty aspect values with an empty payload.
        - Explicitly separates taxonomy metadata (``taxonomy_api``) from verified Browse API
          searchable aspect filters (``browse_api``).
        """
        now = utc_now_iso()
        mkt = str(marketplace_id or "EBAY_US").upper()
        cat_id = str(category_id).strip()
        tree_id = str(category_tree_id or "0")

        # Ensure marketplace & category node exist with version metadata
        with self._get_connection() as conn:
            conn.execute(
                "INSERT INTO marketplaces (marketplace_id, locale, currency_code, active) "
                "VALUES (?, ?, ?, 1) ON CONFLICT (marketplace_id) DO NOTHING",
                (mkt, "en_US", "USD"),
            )
            conn.execute(
                """
                INSERT INTO categories (
                    marketplace_id, category_tree_id, category_tree_version,
                    category_id, category_name, is_leaf, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (marketplace_id, category_tree_id, category_id) DO UPDATE SET
                    category_tree_version = excluded.category_tree_version,
                    category_name = COALESCE(NULLIF(excluded.category_name, ''), categories.category_name),
                    is_leaf = excluded.is_leaf,
                    observed_at = excluded.observed_at
                """,
                (mkt, tree_id, str(category_tree_version or "v1.0"), cat_id, category_name, int(bool(is_leaf)), now),
            )
            conn.commit()

        # Normalize Browse API refinement aspect map (lowercase name -> observed values)
        browse_map: Dict[str, List[str]] = {}
        for k, v in (browse_refinement_aspects or {}).items():
            k_norm = str(k or "").strip().lower()
            if not k_norm:
                continue
            if isinstance(v, dict):
                vals = [str(x).strip() for x in v.keys() if str(x).strip()]
            elif isinstance(v, (list, tuple, set)):
                vals = [str(x).strip() for x in v if str(x).strip()]
            else:
                vals = []
            browse_map[k_norm] = vals

        verified_browse_filters: List[str] = []
        taxonomy_only_unverified: List[str] = []
        preserved_existing = 0

        for asp in taxonomy_aspects or []:
            if not isinstance(asp, dict):
                continue
            aspect_name = str(asp.get("name") or asp.get("localizedAspectName") or "").strip()
            if not aspect_name:
                continue
            aspect_norm = aspect_name.lower().replace(" ", "_").replace("/", "_").replace("-", "_")
            raw_vals = asp.get("values") or []
            if isinstance(raw_vals, list):
                cleaned_vals = [
                    str(v.get("localizedValue") if isinstance(v, dict) else v).strip()
                    for v in raw_vals
                    if (v.get("localizedValue") if isinstance(v, dict) else v)
                ]
            else:
                cleaned_vals = []

            # Merge observed Browse catalog values without duplicating
            observed_browse_vals = browse_map.get(aspect_name.lower(), [])
            merged_vals = list(dict.fromkeys(cleaned_vals + observed_browse_vals))

            # Protect existing verified non-empty values against empty/incomplete refreshes
            with self._get_connection() as conn:
                existing_row = conn.execute(
                    """
                    SELECT values_metadata FROM category_aspects
                    WHERE marketplace_id = ? AND category_tree_id = ?
                      AND category_id = ? AND aspect_name_normalized = ?
                    """,
                    (mkt, tree_id, cat_id, aspect_norm),
                ).fetchone()
                if existing_row and not merged_vals:
                    try:
                        prev_vals = json.loads(existing_row["values_metadata"] or "[]")
                    except Exception:
                        prev_vals = []
                    if prev_vals:
                        merged_vals = prev_vals
                        preserved_existing += 1

                cardinality = str(asp.get("cardinality") or "single").lower()
                if cardinality not in ("single", "multi", "unknown"):
                    cardinality = "single"
                val_type = str(asp.get("value_type") or ("enum" if merged_vals else "string")).lower()
                if val_type not in ("string", "number", "boolean", "enum", "range", "multi_value", "object", "unknown"):
                    val_type = "string"

                conn.execute(
                    """
                    INSERT INTO category_aspects (
                        id, marketplace_id, category_tree_id, category_id,
                        aspect_name, aspect_name_normalized, cardinality, value_type,
                        values_metadata, source, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (marketplace_id, category_tree_id, category_id, aspect_name_normalized)
                    DO UPDATE SET
                        cardinality = excluded.cardinality,
                        value_type = excluded.value_type,
                        values_metadata = excluded.values_metadata,
                        source = excluded.source,
                        observed_at = excluded.observed_at
                    """,
                    (
                        str(uuid.uuid4()), mkt, tree_id, cat_id,
                        aspect_name, aspect_norm, cardinality, val_type,
                        json.dumps(merged_vals[:50]),
                        "catalog_evidence" if (observed_browse_vals and not cleaned_vals) else source,
                        now,
                    ),
                )
                conn.commit()

            filter_id = f"aspect_{cat_id}_{aspect_norm}"
            self.register_filter_definition(
                filter_id=filter_id,
                canonical_name=aspect_name,
                filter_type="category_aspect",
                value_type=val_type,
            )

            # 1. Taxonomy metadata record (always separate from Browse API filterability)
            self.upsert_capability(
                filter_id=filter_id,
                channel_id="taxonomy_api",
                marketplace_id=mkt,
                category_id=cat_id,
                category_tree_id=tree_id,
                support_status="supported",
                support_mode="metadata_only",
                verification_status="passed",
                mapping={
                    "kind": "taxonomy_metadata",
                    "aspect_name": aspect_name,
                    "required": bool(asp.get("required") or asp.get("aspectRequired")),
                    "enum_values": merged_vals[:50],
                },
                conditions=[f"Observed in eBay Taxonomy tree {tree_id} ({category_tree_version})"],
                change_reason=f"dynamic_taxonomy_learn_{cat_id}",
            )

            # 2. Browse API filterability record (ONLY verified when confirmed in Browse refinements)
            is_browse_verified = aspect_name.lower() in browse_map
            if is_browse_verified:
                verified_browse_filters.append(aspect_name)
                self.upsert_capability(
                    filter_id=filter_id,
                    channel_id="browse_api",
                    marketplace_id=mkt,
                    category_id=cat_id,
                    category_tree_id=tree_id,
                    support_status="supported",
                    support_mode="native",
                    verification_status="passed",
                    mapping={
                        "kind": "aspect_filter",
                        "parameter_name": "aspect_filter",
                        "aspect_name": aspect_name,
                        "enum_values": merged_vals[:50],
                    },
                    conditions=[f"Verified in live Browse API refinements for category {cat_id}"],
                    change_reason=f"dynamic_browse_verified_{cat_id}",
                )
            else:
                taxonomy_only_unverified.append(aspect_name)
                self.upsert_capability(
                    filter_id=filter_id,
                    channel_id="browse_api",
                    marketplace_id=mkt,
                    category_id=cat_id,
                    category_tree_id=tree_id,
                    support_status="unknown",
                    support_mode="none",
                    verification_status="unverified",
                    mapping={
                        "kind": "aspect_filter_unverified",
                        "aspect_name": aspect_name,
                    },
                    conditions=[f"Present in Taxonomy for {cat_id}; Browse API filterability unverified"],
                    change_reason=f"dynamic_taxonomy_unverified_browse_{cat_id}",
                )

            # 3. Dynamic category_filter_map upsert (no hardcoded category lists)
            self.relational_mapper.upsert_category_filter_map(
                category_id=cat_id,
                filter_id=filter_id,
                is_applicable=1,
                mandatory=1 if (asp.get("required") or asp.get("aspectRequired")) else 0,
                observed_at=now,
            )

        if compatibility_supported:
            self.register_filter_definition(
                filter_id="compatibility_filter",
                canonical_name="Compatibility Filter",
                filter_type="standard",
                value_type="object",
            )
            self.upsert_capability(
                filter_id="compatibility_filter",
                channel_id="browse_api",
                marketplace_id=mkt,
                category_id=cat_id,
                category_tree_id=tree_id,
                support_status="supported",
                support_mode="native",
                verification_status="passed",
                mapping={"kind": "compatibility_filter", "parameter_name": "compatibility_filter"},
                conditions=[f"Vehicle/parts compatibility verified for category {cat_id}"],
                change_reason=f"dynamic_compatibility_verified_{cat_id}",
            )

        return {
            "marketplace_id": mkt,
            "category_tree_id": tree_id,
            "category_tree_version": str(category_tree_version or "v1.0"),
            "category_id": cat_id,
            "category_name": category_name,
            "taxonomy_aspect_count": len(verified_browse_filters) + len(taxonomy_only_unverified),
            "verified_browse_aspect_filters": verified_browse_filters,
            "unverified_taxonomy_only_aspects": taxonomy_only_unverified,
            "compatibility_filter_supported": bool(compatibility_supported),
            "preserved_existing_values_count": preserved_existing,
            "observed_at": now,
        }

    def get_separated_category_filters(
        self,
        marketplace_id: str,
        category_id: str,
        category_tree_id: str = "0",
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Return strictly separated filter families for a category:
        taxonomy_aspects, browse_native_filters, browse_aspect_filters,
        compatibility_filters, ui_only_controls, and unverified_or_unsupported.
        """
        mkt = str(marketplace_id or "EBAY_US").upper()
        cat_id = str(category_id)
        with self._get_connection() as conn:
            tax_rows = conn.execute(
                """
                SELECT aspect_name, cardinality, value_type, values_metadata, source, observed_at
                FROM category_aspects
                WHERE marketplace_id = ? AND category_tree_id = ? AND category_id = ?
                ORDER BY aspect_name
                """,
                (mkt, str(category_tree_id), cat_id),
            ).fetchall()

            cap_rows = conn.execute(
                """
                SELECT fd.filter_id, fd.canonical_name, fd.filter_type,
                       c.channel_id, c.support_status, c.support_mode,
                       c.verification_status, c.mapping, c.category_id
                FROM capabilities c
                JOIN filter_definitions fd ON fd.id = c.filter_definition_id
                WHERE c.marketplace_id = ?
                  AND (c.category_id = ? OR c.category_id IS NULL)
                ORDER BY fd.canonical_name
                """,
                (mkt, cat_id),
            ).fetchall()

            ui_rows = conn.execute(
                """
                SELECT DISTINCT filter_id, canonical_name, platform, ui_control_type
                FROM ui_observations
                WHERE filter_id NOT IN (
                    SELECT filter_id FROM api_capabilities WHERE is_supported = 1
                )
                ORDER BY filter_id, platform
                """
            ).fetchall()

        taxonomy_aspects = [dict(r) for r in tax_rows]
        browse_native_filters: List[Dict[str, Any]] = []
        browse_aspect_filters: List[Dict[str, Any]] = []
        compatibility_filters: List[Dict[str, Any]] = []
        unverified_or_unsupported: List[Dict[str, Any]] = []

        for r in cap_rows:
            rec = dict(r)
            if rec["channel_id"] != "browse_api":
                continue
            mapping = {}
            try:
                mapping = json.loads(rec.get("mapping") or "{}")
            except Exception:
                mapping = {}
            kind = mapping.get("kind", "")
            if rec["support_status"] in ("unsupported", "unknown") or rec["verification_status"] == "unverified":
                unverified_or_unsupported.append(rec)
            elif kind == "compatibility_filter" or rec["filter_id"] == "compatibility_filter":
                compatibility_filters.append(rec)
            elif rec["filter_type"] == "category_aspect" or kind == "aspect_filter":
                if rec.get("category_id") == cat_id:
                    browse_aspect_filters.append(rec)
            else:
                browse_native_filters.append(rec)

        return {
            "taxonomy_aspects": taxonomy_aspects,
            "browse_native_filters": browse_native_filters,
            "browse_aspect_filters": browse_aspect_filters,
            "compatibility_filters": compatibility_filters,
            "ui_only_controls": [dict(r) for r in ui_rows],
            "unverified_or_unsupported": unverified_or_unsupported,
        }


