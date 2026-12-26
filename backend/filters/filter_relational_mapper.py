"""
Relational Filter Mapper for eBay: SQL JOIN Types and Channel Reconciliation.

Implements all 12 SQL JOIN types/patterns and 14-field canonical filter mapping criteria
to reconcile filters across Browse API, Taxonomy API, Desktop Website, Android, and iOS.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple, Union

logger = logging.getLogger(__name__)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class FilterMappingRecord:
    """
    Standard 14-field database record representing canonical filter mapping criteria.
    Captures cross-channel relationships, endpoints, join strategies, and support status.
    """
    filter_id: str
    canonical_name: str
    source_name: str
    filter_family: str  # standard, aspect_filter, sort, derived, etc.
    scope_type: str     # global, category, marketplace
    category_id: Optional[str]
    endpoint: str       # e.g. /buy/browse/v1/item_summary/search
    platform: str       # web, android, ios, api
    join_strategy: str  # inner, left, full_outer, cross, anti, semi, etc.
    value_operator: str # equals, in, range, contains
    combination_operator: str  # AND, OR, NOT
    depends_on: Optional[str]  # e.g. priceCurrency
    support_status: str        # documented, tested, unsupported, unknown
    last_verified_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FilterRelationalMapper:
    """
    Relational query and reconciliation engine for the eBay Filter Registry.
    Executes and demonstrates all 12 SQL JOIN types for cross-channel filter reconciliation.
    """

    def __init__(self, connection: sqlite3.Connection):
        """
        Initialize with an active SQLite connection.
        Ensures foreign keys and row factory are properly configured.
        """
        self.conn = connection
        self.conn.row_factory = sqlite3.Row
        self._init_relational_schema()

    def _init_relational_schema(self) -> None:
        """Create relational tables and views if they do not exist."""
        cursor = self.conn.cursor()

        # 1. API Capabilities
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

        # 2. UI Observations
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

        # 3. Price Bands (for non-equi joins)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS price_bands (
                band_id TEXT PRIMARY KEY,
                band_name TEXT NOT NULL,
                min_price REAL NOT NULL,
                max_price REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'USD'
            );
        """)

        # 4. Filter Aliases (for self-joins and synonym resolution)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS filter_aliases (
                id TEXT PRIMARY KEY,
                alias_name TEXT NOT NULL,
                canonical_name TEXT NOT NULL,
                filter_id TEXT NOT NULL,
                scope_category_id TEXT
            );
        """)

        # 5. Category Filter Map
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

        # 6. Filter Registry View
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

        self.conn.commit()

    def upsert_category_filter_map(
        self,
        category_id: str,
        filter_id: str,
        is_applicable: int = 1,
        mandatory: int = 0,
        observed_at: Optional[str] = None,
    ) -> None:
        """Idempotently record a dynamically discovered category-to-filter applicability entry."""
        ts = observed_at or utc_now_iso()
        cursor = self.conn.cursor()
        cursor.execute(
            """
            INSERT INTO category_filter_map (category_id, filter_id, is_applicable, mandatory, observed_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (category_id, filter_id) DO UPDATE SET
                is_applicable = excluded.is_applicable,
                mandatory = excluded.mandatory,
                observed_at = excluded.observed_at;
            """,
            (str(category_id), str(filter_id), int(is_applicable), int(mandatory), ts),
        )
        self.conn.commit()

    @staticmethod
    def compute_dynamic_price_bands(
        prices: List[float],
        *,
        category_id: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
        currency: str = "USD",
        condition: Optional[str] = None,
        min_samples: int = 3,
    ) -> Dict[str, Any]:
        """Compute category-, marketplace-, currency-, and condition-aware price bands
        strictly from observed listing price distributions.

        Never invents fixed universal USD price bands when listing evidence is insufficient.
        """
        valid = sorted(
            float(p) for p in (prices or [])
            if p is not None and isinstance(p, (int, float)) and float(p) > 0.0
        )
        n = len(valid)
        if n < min_samples:
            return {
                "sufficient_evidence": False,
                "reason": "insufficient_listing_evidence",
                "sample_size": n,
                "category_id": category_id,
                "marketplace_id": marketplace_id,
                "currency": currency,
                "condition": condition,
                "bands": [],
            }

        def _pct(pct: float) -> float:
            idx = max(0, min(n - 1, int(round((n - 1) * pct))))
            return round(valid[idx], 2)

        p_min = round(valid[0], 2)
        p25 = _pct(0.25)
        p50 = _pct(0.50)
        p75 = _pct(0.75)
        p_max = round(valid[-1], 2)

        bands = [
            {"band_id": "entry", "band_name": "Entry / Value", "min_price": p_min, "max_price": p25, "currency": currency},
            {"band_id": "mid_range", "band_name": "Mid-Range", "min_price": p25, "max_price": p75, "currency": currency},
            {"band_id": "premium", "band_name": "Premium", "min_price": p75, "max_price": p_max, "currency": currency},
        ]
        return {
            "sufficient_evidence": True,
            "sample_size": n,
            "category_id": category_id,
            "marketplace_id": marketplace_id,
            "currency": currency,
            "condition": condition,
            "min_price": p_min,
            "p25": p25,
            "median": p50,
            "p75": p75,
            "max_price": p_max,
            "bands": bands,
        }

    def seed_relational_data(self, include_bootstrap_category_seeds: bool = False) -> None:
        """Idempotently seed universal eBay Browse API contracts and platform baselines.

        Phase 8.8 policy:
        - Replaces all-or-nothing ``COUNT(*) == 0`` guards with idempotent per-row upserts.
        - Preserves legitimate eBay Browse API contract definitions and UI observations.
        - Does NOT seed hardcoded category-specific filter maps by default; categories
          are discovered and persisted dynamically via ``RegistryStore.learn_category_from_taxonomy()``.
        """
        now = utc_now_iso()
        cursor = self.conn.cursor()

        # 1. Universal spelling alias (category-independent)
        cursor.execute(
            "SELECT 1 FROM filter_aliases WHERE alias_name = ? AND filter_id = ? AND scope_category_id IS NULL",
            ("Colour", "color"),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                "INSERT INTO filter_aliases (id, alias_name, canonical_name, filter_id, scope_category_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), "Colour", "Color", "color", None),
            )

        # 2. Legitimate eBay Browse API contract definitions (idempotent per filter_id)
        api_caps = [
            ("price", "Price Range", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", "priceCurrency"),
            ("price_currency", "Price Currency", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("condition", "Condition", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("buying_option", "Buying Format", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("bid_count", "Bid Count", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("free_shipping", "Free Shipping", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("delivery_postal_code", "Delivery Postal Code", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("returns_accepted", "Returns Accepted", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("sellers", "Sellers", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("exclude_sellers", "Exclude Sellers", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("seller_account_types", "Seller Account Types", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("charity_only", "Charity Only", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("search_in_description", "Search in Description", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("payment_methods", "Payment Methods", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("qualified_programs", "Qualified Programs", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("priority_listing", "Priority Listing", "/buy/browse/v1/item_summary/search", "GET", "filter", 1, "native", "passed", None),
            ("brand", "Brand", "/buy/browse/v1/item_summary/search", "GET", "aspect_filter", 1, "native", "passed", None),
            ("color", "Color", "/buy/browse/v1/item_summary/search", "GET", "aspect_filter", 1, "native", "passed", None),
            ("compatibility_filter", "Compatibility Filter", "/buy/browse/v1/item_summary/search", "GET", "compatibility_filter", 1, "native", "passed", None),
            ("guaranteed_delivery", "Guaranteed Delivery In Days", "/buy/browse/v1/item_summary/search", "GET", "filter", 0, "none", "failed", None),
        ]
        for fid, name, ep, m, param, supp, mode, ver, dep in api_caps:
            cursor.execute("SELECT 1 FROM api_capabilities WHERE filter_id = ? AND endpoint = ?", (fid, ep))
            if cursor.fetchone() is None:
                cursor.execute(
                    """
                    INSERT INTO api_capabilities (
                        id, filter_id, canonical_name, endpoint, http_method, parameter_name,
                        is_supported, support_mode, verification_status, depends_on, last_verified_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (str(uuid.uuid4()), fid, name, ep, m, param, supp, mode, ver, dep, now),
                )

        # 3. Platform UI observations (idempotent per filter_id + platform)
        ui_obs = [
            ("price", "Price Range", "website", "range_slider"),
            ("price", "Price Range", "android", "range_slider"),
            ("price", "Price Range", "ios", "range_slider"),
            ("condition", "Condition", "website", "checkbox_list"),
            ("condition", "Condition", "android", "checkbox_list"),
            ("condition", "Condition", "ios", "checkbox_list"),
            ("buying_option", "Buying Format", "website", "radio"),
            ("buying_option", "Buying Format", "android", "radio"),
            ("buying_option", "Buying Format", "ios", "radio"),
            ("free_shipping", "Free Shipping", "website", "toggle"),
            ("free_shipping", "Free Shipping", "android", "toggle"),
            ("free_shipping", "Free Shipping", "ios", "toggle"),
            ("returns_accepted", "Returns Accepted", "website", "toggle"),
            ("returns_accepted", "Returns Accepted", "android", "toggle"),
            ("returns_accepted", "Returns Accepted", "ios", "toggle"),
            ("sold_items", "Sold Items", "website", "toggle"),
            ("sold_items", "Sold Items", "android", "toggle"),
            ("sold_items", "Sold Items", "ios", "toggle"),
            ("completed_items", "Completed Items", "website", "toggle"),
            ("completed_items", "Completed Items", "android", "toggle"),
            ("completed_items", "Completed Items", "ios", "toggle"),
            ("near_me", "Near Me (Local Distance)", "android", "toggle"),
            ("near_me", "Near Me (Local Distance)", "ios", "toggle"),
            ("deals_savings", "Deals & Savings", "website", "toggle"),
            ("authorized_seller", "Authorized Seller", "website", "checkbox_list"),
            ("top_rated_seller", "Top Rated Plus Sellers", "website", "checkbox_list"),
        ]
        for fid, name, plat, ctype in ui_obs:
            cursor.execute("SELECT 1 FROM ui_observations WHERE filter_id = ? AND platform = ?", (fid, plat))
            if cursor.fetchone() is None:
                cursor.execute(
                    """
                    INSERT INTO ui_observations (
                        id, filter_id, canonical_name, platform, ui_control_type, is_present, observed_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?);
                    """,
                    (str(uuid.uuid4()), fid, name, plat, ctype, now),
                )

        # Optional legacy bootstrap seeds (disabled by default; never authoritative)
        if include_bootstrap_category_seeds:
            for band_id, band_name, mn, mx, curr in [
                ("budget", "Budget Friendly", 0.0, 100.0, "USD"),
                ("mid_range", "Mid-Range", 100.0, 500.0, "USD"),
                ("premium", "Premium Flagship", 500.0, 1200.0, "USD"),
                ("ultra_luxury", "Ultra Luxury", 1200.0, 100000.0, "USD"),
            ]:
                cursor.execute(
                    "INSERT INTO price_bands (band_id, band_name, min_price, max_price, currency) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT (band_id) DO NOTHING",
                    (band_id, band_name, mn, mx, curr),
                )

        self.conn.commit()

    # =========================================================================
    # All 12 SQL JOIN Types & Reconciliation Operations
    # =========================================================================

    # 1. INNER JOIN — verified mappings only
    def inner_join_verified_mappings(
        self,
        endpoint: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        INNER JOIN: Returns only rows that match in both filter_definitions and api_capabilities,
        where the filter is verified as supported.
        """
        query = """
            SELECT
                f.filter_id,
                f.canonical_name,
                f.filter_type,
                a.endpoint,
                a.http_method,
                a.parameter_name,
                a.support_mode,
                a.verification_status,
                a.depends_on
            FROM filter_definitions f
            INNER JOIN api_capabilities a
                ON a.filter_id = f.filter_id
            WHERE a.is_supported = 1
              AND a.verification_status = 'passed'
        """
        params: List[Any] = []
        if endpoint:
            query += " AND a.endpoint = ?"
            params.append(endpoint)
        query += " ORDER BY f.filter_id;"

        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return [dict(r) for r in cursor.fetchall()]

    # 2. LEFT OUTER JOIN — every known filter, including unmapped ones
    def left_outer_join_all_known_filters(self) -> List[Dict[str, Any]]:
        """
        LEFT OUTER JOIN: Returns every row from filter_definitions (left table),
        even if there is no matching record in api_capabilities.
        Ensures unverified and unmapped filters are never silently dropped.
        """
        query = """
            SELECT
                f.filter_id,
                f.canonical_name,
                f.filter_type,
                f.value_type,
                a.endpoint,
                COALESCE(a.is_supported, 0) AS is_supported,
                COALESCE(a.verification_status, 'unverified') AS verification_status,
                COALESCE(a.support_mode, 'none') AS support_mode
            FROM filter_definitions f
            LEFT JOIN api_capabilities a
                ON a.filter_id = f.filter_id
            ORDER BY f.filter_id;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 3. RIGHT OUTER JOIN — find all API-discovered filters, including unmapped ones
    def right_outer_join_api_discovered(self) -> List[Dict[str, Any]]:
        """
        RIGHT OUTER JOIN: Returns all rows from api_capabilities (right table),
        including ones not yet registered in canonical filter_definitions.
        """
        query = """
            SELECT
                f.filter_id AS canonical_filter_id,
                f.canonical_name,
                a.filter_id AS api_filter_id,
                a.endpoint,
                a.parameter_name,
                a.is_supported,
                a.verification_status
            FROM filter_definitions f
            RIGHT JOIN api_capabilities a
                ON a.filter_id = f.filter_id
            ORDER BY a.filter_id;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 4. FULL OUTER JOIN — reconcile UI filters and API filters
    def full_outer_join_reconciliation(self) -> List[Dict[str, Any]]:
        """
        FULL OUTER JOIN: Returns all rows from both ui_observations and api_capabilities,
        matching where possible, to reconcile website/app controls against API parameters.
        Classifies each result into 'shared', 'ui_only', or 'api_only'.
        """
        query = """
            SELECT
                COALESCE(u.filter_id, a.filter_id) AS filter_id,
                COALESCE(u.canonical_name, a.canonical_name, a.filter_id) AS filter_name,
                u.platform AS ui_platform,
                u.ui_control_type,
                a.endpoint AS api_endpoint,
                a.parameter_name AS api_parameter,
                COALESCE(a.is_supported, 0) AS api_supported,
                CASE
                    WHEN u.filter_id IS NOT NULL AND a.filter_id IS NOT NULL THEN 'shared'
                    WHEN u.filter_id IS NOT NULL THEN 'ui_only'
                    ELSE 'api_only'
                END AS mapping_classification
            FROM ui_observations u
            FULL OUTER JOIN api_capabilities a
                ON u.filter_id = a.filter_id
            ORDER BY filter_id, ui_platform;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 5. CROSS JOIN — build a test matrix (Category × Filter × Platform)
    def cross_join_test_matrix(
        self,
        category_ids: Optional[List[str]] = None,
        filter_ids: Optional[List[str]] = None,
        platforms: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        CROSS JOIN: Creates every combination of category × filter × platform.
        Generates full test matrices for cross-channel QA automation.
        """
        query = """
            SELECT
                c.category_id,
                c.category_name,
                f.filter_id,
                f.canonical_name,
                p.channel_id AS platform
            FROM categories c
            CROSS JOIN filter_definitions f
            CROSS JOIN channels p
            WHERE c.is_leaf = 1
        """
        params: List[Any] = []
        if category_ids:
            query += f" AND c.category_id IN ({','.join('?' * len(category_ids))})"
            params.extend(category_ids)
        if filter_ids:
            query += f" AND f.filter_id IN ({','.join('?' * len(filter_ids))})"
            params.extend(filter_ids)
        if platforms:
            query += f" AND p.channel_id IN ({','.join('?' * len(platforms))})"
            params.extend(platforms)

        query += " ORDER BY c.category_id, f.filter_id, p.channel_id;"

        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return [dict(r) for r in cursor.fetchall()]

    # 6. SELF JOIN — find duplicate canonical mappings and aliases
    def self_join_duplicates_and_synonyms(self) -> List[Dict[str, Any]]:
        """
        SELF JOIN: Joins filter_definitions to itself to detect case-insensitive duplicates,
        synonyms, and joins filter_aliases to identify registered alias pairs.
        """
        cursor = self.conn.cursor()
        # Find case-insensitive duplicate definitions
        cursor.execute("""
            SELECT
                a.filter_id AS filter_id_1,
                a.canonical_name AS canonical_name_1,
                b.filter_id AS filter_id_2,
                b.canonical_name AS canonical_name_2,
                'case_insensitive_duplicate' AS relationship_type
            FROM filter_definitions a
            JOIN filter_definitions b
                ON LOWER(a.canonical_name) = LOWER(b.canonical_name)
               AND a.filter_id < b.filter_id
            ORDER BY a.filter_id;
        """)
        duplicates = [dict(r) for r in cursor.fetchall()]

        # Find registered alias pairings
        cursor.execute("""
            SELECT
                fa.alias_name AS source_term,
                fa.canonical_name AS mapped_canonical,
                f.filter_id,
                'registered_alias' AS relationship_type
            FROM filter_aliases fa
            JOIN filter_definitions f
                ON LOWER(fa.canonical_name) = LOWER(f.canonical_name)
                OR fa.filter_id = f.filter_id
            ORDER BY fa.alias_name;
        """)
        aliases = [dict(r) for r in cursor.fetchall()]
        return duplicates + aliases

    # 7. LEFT ANTI JOIN — find UI filters that have NO known API mapping
    def left_anti_join_ui_unmapped_to_api(self) -> List[Dict[str, Any]]:
        """
        LEFT ANTI JOIN (via NOT EXISTS): Returns UI-observed filters that have no
        corresponding supported record in api_capabilities.
        Identifies UI-only capabilities like 'sold_items' or 'near_me'.
        """
        query = """
            SELECT
                u.filter_id,
                u.canonical_name,
                u.platform,
                u.ui_control_type
            FROM ui_observations u
            WHERE NOT EXISTS (
                SELECT 1
                FROM api_capabilities a
                WHERE a.filter_id = u.filter_id
                  AND a.is_supported = 1
            )
            ORDER BY u.filter_id, u.platform;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 8. RIGHT ANTI JOIN — find API filters that have NO canonical registry mapping
    def right_anti_join_api_unmapped_to_canonical(self) -> List[Dict[str, Any]]:
        """
        RIGHT ANTI JOIN (via NOT EXISTS): Returns API capabilities that have no
        corresponding canonical definition in filter_definitions.
        Finds newly discovered API parameters that require canonical registration.
        """
        query = """
            SELECT
                a.filter_id,
                a.endpoint,
                a.parameter_name,
                a.is_supported,
                a.verification_status
            FROM api_capabilities a
            WHERE NOT EXISTS (
                SELECT 1
                FROM filter_definitions f
                WHERE f.filter_id = a.filter_id
            )
            ORDER BY a.filter_id;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 9. SEMI JOIN — find registry filters supported by at least one endpoint
    def semi_join_supported_registry_filters(self) -> List[Dict[str, Any]]:
        """
        SEMI JOIN (via EXISTS): Returns canonical filter definitions supported by
        at least one API endpoint, without returning columns from api_capabilities.
        """
        query = """
            SELECT
                f.filter_id,
                f.canonical_name,
                f.filter_type,
                f.value_type
            FROM filter_definitions f
            WHERE EXISTS (
                SELECT 1
                FROM api_capabilities a
                WHERE a.filter_id = f.filter_id
                  AND a.is_supported = 1
            )
            ORDER BY f.filter_id;
        """
        cursor = self.conn.cursor()
        cursor.execute(query)
        return [dict(r) for r in cursor.fetchall()]

    # 10. NATURAL JOIN — Safety Guard & Column Collision Analyzer
    def natural_join_safety_guard(self) -> Dict[str, Any]:
        """
        NATURAL JOIN Safety Guard:
        Analyzes tables for shared column names (e.g. 'id', 'created_at', 'observed_at')
        that cause catastrophic Cartesian reduction under NATURAL JOIN.
        Confirms why explicit JOIN conditions are mandatory in production.
        """
        cursor = self.conn.cursor()
        if getattr(self.conn, "dialect", "sqlite") == "postgresql":
            cursor.execute(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'filter_definitions';"
            )
            fd_cols = {r["name"] for r in cursor.fetchall()}
            cursor.execute(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'api_capabilities';"
            )
            ac_cols = {r["name"] for r in cursor.fetchall()}
        else:
            cursor.execute("PRAGMA table_info(filter_definitions);")
            fd_cols = {r["name"] for r in cursor.fetchall()}

            cursor.execute("PRAGMA table_info(api_capabilities);")
            ac_cols = {r["name"] for r in cursor.fetchall()}

        shared_columns = sorted(list(fd_cols.intersection(ac_cols)))
        safe_to_natural_join = (shared_columns == ["filter_id"])

        return {
            "is_safe": safe_to_natural_join,
            "shared_columns": shared_columns,
            "recommendation": "DO NOT use NATURAL JOIN in production. It implicitly matches on all shared columns (such as 'id' and 'canonical_name') leading to empty or unintended result sets. Always use explicit ON conditions.",
            "explicit_alternative": "INNER JOIN api_capabilities a ON a.filter_id = f.filter_id"
        }

    # 11. LATERAL JOIN / APPLY — expand JSON arrays of filter options
    def lateral_join_expand_aspect_options(
        self,
        category_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        LATERAL JOIN / CROSS APPLY (dialect-aware: SQLite json_each, PostgreSQL jsonb_array_elements_text):
        Evaluates a table-valued expression for each row, expanding JSON arrays of
        category aspects (values_metadata) into individual relational rows.
        Safely returns zero rows for NULL, empty string, or empty JSON array values.
        """
        dialect = getattr(self.conn, "dialect", "sqlite")
        if dialect == "postgresql":
            query = """
                SELECT
                    ca.category_id,
                    ca.aspect_name,
                    ca.cardinality,
                    ca.value_type,
                    opt.value AS aspect_option
                FROM category_aspects ca
                CROSS JOIN LATERAL jsonb_array_elements_text(
                    CASE
                        WHEN ca.values_metadata IS NOT NULL
                             AND BTRIM(ca.values_metadata) <> ''
                             AND jsonb_typeof(ca.values_metadata::jsonb) = 'array'
                        THEN ca.values_metadata::jsonb
                        ELSE '[]'::jsonb
                    END
                ) AS opt(value)
            """
        else:
            query = """
                SELECT
                    ca.category_id,
                    ca.aspect_name,
                    ca.cardinality,
                    ca.value_type,
                    opt.value AS aspect_option
                FROM category_aspects ca,
                     json_each(
                         CASE
                             WHEN ca.values_metadata IS NOT NULL
                                  AND TRIM(ca.values_metadata) <> ''
                             THEN ca.values_metadata
                             ELSE '[]'
                         END
                     ) opt
            """
        params: List[Any] = []
        if category_id:
            query += " WHERE ca.category_id = ?"
            params.append(category_id)
        query += " ORDER BY ca.category_id, ca.aspect_name, opt.value;"

        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return [dict(r) for r in cursor.fetchall()]

    # 12. NON-EQUI JOIN — price band and range matching
    def non_equi_join_price_bands(
        self,
        items: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        NON-EQUI JOIN: Joins using inequalities (price >= min_price AND price < max_price)
        to assign items to marketing price bands without equality constraints.
        """
        test_items = items or [
            {"item_id": "v1|item1", "title": "Budget Phone Case", "price": 19.99},
            {"item_id": "v1|item2", "title": "Refurbished Galaxy S20", "price": 249.50},
            {"item_id": "v1|item3", "title": "Brand New Galaxy S24 Ultra", "price": 899.99},
            {"item_id": "v1|item4", "title": "Rolex Submariner Watch", "price": 9500.00},
        ]

        cursor = self.conn.cursor()
        cursor.execute("CREATE TEMP TABLE IF NOT EXISTS temp_non_equi_items (item_id TEXT, title TEXT, price REAL);")
        cursor.execute("DELETE FROM temp_non_equi_items;")
        cursor.executemany(
            "INSERT INTO temp_non_equi_items (item_id, title, price) VALUES (?, ?, ?);",
            [(it["item_id"], it["title"], it["price"]) for it in test_items]
        )

        query = """
            SELECT
                t.item_id,
                t.title,
                t.price,
                pb.band_id,
                pb.band_name,
                pb.min_price,
                pb.max_price,
                pb.currency
            FROM temp_non_equi_items t
            JOIN price_bands pb
                ON t.price >= pb.min_price
               AND t.price < pb.max_price
            ORDER BY t.price ASC;
        """
        cursor.execute(query)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.execute("DROP TABLE IF EXISTS temp_non_equi_items;")
        return rows

    # =========================================================================
    # Criteria Record Builder (14 Database Fields)
    # =========================================================================

    def export_canonical_mapping_records(
        self,
        marketplace_id: str = "EBAY_US"
    ) -> List[FilterMappingRecord]:
        """
        Exports a complete collection of canonical FilterMappingRecord objects,
        each capturing the 14 standard database fields.
        """
        records: List[FilterMappingRecord] = []
        cursor = self.conn.cursor()

        cursor.execute("""
            SELECT
                f.filter_id,
                f.canonical_name,
                f.filter_type,
                a.endpoint,
                a.is_supported,
                a.verification_status,
                a.depends_on,
                a.last_verified_at
            FROM filter_definitions f
            LEFT JOIN api_capabilities a ON a.filter_id = f.filter_id
            ORDER BY f.filter_id;
        """)
        rows = cursor.fetchall()
        for r in rows:
            fid = r["filter_id"]
            rec = FilterMappingRecord(
                filter_id=fid,
                canonical_name=r["canonical_name"],
                source_name=fid,
                filter_family=r["filter_type"],
                scope_type="global" if not ("_" in fid and fid.split("_")[-1].isdigit()) else "category",
                category_id=fid.split("_")[-1] if ("_" in fid and fid.split("_")[-1].isdigit()) else None,
                endpoint=r["endpoint"] or "/buy/browse/v1/item_summary/search",
                platform="api",
                join_strategy="inner" if r["is_supported"] else "left",
                value_operator="range" if "price" in fid or "bid" in fid else "equals",
                combination_operator="AND",
                depends_on=r["depends_on"],
                support_status="tested" if r["verification_status"] == "passed" else ("unsupported" if r["is_supported"] == 0 else "documented"),
                last_verified_at=r["last_verified_at"] or utc_now_iso()
            )
            records.append(rec)

        return records
