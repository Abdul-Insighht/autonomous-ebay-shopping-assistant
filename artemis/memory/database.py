import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from contextlib import nullcontext
from backend.storage.connection import Connection
from backend.storage.shopping_state import ShoppingStateStore
from backend.storage.blueprint_schema import migrate_blueprint_schema
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger
from artemis.core.paths import runtime_directory

logger = get_logger("session_database")

DB_PATH = runtime_directory() / "ebay_assistant.db"

class DatabaseManager(ShoppingStateStore):
    """Session & Audit Database. Supports SQLite out of the box with PostgreSQL connection capability."""
    
    def __init__(self, database_url=None):
        _shop_url = os.getenv("SHOPPING_DATABASE_URL")
        _db_url = os.getenv("DATABASE_URL")
        if (
            not database_url
            and _shop_url
            and _db_url
            and not str(_shop_url).startswith(("postgresql://", "postgres://"))
            and str(_db_url).startswith(("postgresql://", "postgres://"))
        ):
            logger.warning(
                "SHOPPING_DATABASE_URL points to SQLite while DATABASE_URL points to PostgreSQL; "
                "SHOPPING_DATABASE_URL takes precedence. Remove SHOPPING_DATABASE_URL to use PostgreSQL."
            )
        location = (
            database_url
            or _shop_url
            or _db_url
            or str(DB_PATH)
        )
        self.dialect = "postgresql" if str(location).startswith(("postgresql://", "postgres://")) else "sqlite"
        self.db_path = str(location).removeprefix("sqlite:///")
        if self.dialect == "sqlite":
            p = Path(self.db_path)
            if not p.is_absolute():
                p = (runtime_directory() / p.name).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(p)
        
        # Guard against unintended SQLite fallback in production environments.
        from backend.core.env_policy import is_production_env
        if is_production_env() and self.dialect != "postgresql":
            raise RuntimeError(
                "Production environment requires PostgreSQL. "
                "Silent fallback to SQLite is disallowed. Set SHOPPING_DATABASE_URL or DATABASE_URL."
            )
        self._init_db()
        # The blueprint layer is additive and shares the same database. Binding
        # the store here makes the memory services use the configured engine
        # (SQLite locally, PostgreSQL in production) without a second config.
        from backend.memory.store import BlueprintStore, set_store
        self.memory_store = BlueprintStore(self._get_connection, self.dialect)
        set_store(self.memory_store)
        if self.dialect == "postgresql":
            from urllib.parse import urlparse
            _parsed = urlparse(self.db_path)
            _safe_target = f"{_parsed.hostname or 'postgres'}{_parsed.path or ''}"
            logger.info(f"Database backend active: dialect=postgresql target={_safe_target}")
        else:
            logger.info(f"Database backend active: dialect=sqlite target={self.db_path}")

    def _get_connection(self):
        store = getattr(self, "memory_store", None)
        if store is not None:
            conn = store._transaction_connection.get()
            if conn is not None:
                return nullcontext(conn)
        return Connection(self.db_path, self.dialect)

    # ------------------------------------------------------------------
    # Blueprint memory layer helpers
    # ------------------------------------------------------------------
    def _blueprint_marketplace(self) -> str:
        try:
            from artemis.core.config import settings
            return getattr(settings, "EBAY_MARKETPLACE", "EBAY_US") or "EBAY_US"
        except Exception:
            return os.getenv("EBAY_MARKETPLACE", "EBAY_US")

    def _session_row(self, session_id: str):
        with self._get_connection() as conn:
            return conn.execute(
                "SELECT * FROM shopping_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()

    def _conversation_id_for_session(self, session_id: str) -> Optional[str]:
        row = self._session_row(session_id)
        return row["conversation_id"] if row else None

    def get_or_create_conversation_for_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Resolve the persistent conversation behind a transient session.

        Session state is temporary; the conversation and user identity are
        persistent. Creating a conversation never deletes prior tasks.
        """
        row = self._session_row(session_id)
        stored_user = row["user_id"] if row else None
        stored_device = row["device_id"] if row else None
        conversation_id = row["conversation_id"] if row else None
        external = user_id or stored_user or device_id or stored_device or session_id
        store = self.memory_store
        user = store.get_or_create_user(str(external))
        conversation = store.get_or_create_conversation(
            user["id"], conversation_id=conversation_id
        )
        if not conversation_id or conversation_id != conversation["id"] or not stored_user:
            now = time.time()
            with self._get_connection() as conn:
                conn.execute(
                    """INSERT INTO shopping_sessions
                       (session_id, user_id, device_id, conversation_id, status, updated_at)
                       VALUES (?, ?, ?, ?, 'ACTIVE', ?)
                       ON CONFLICT(session_id) DO UPDATE SET
                           user_id = COALESCE(shopping_sessions.user_id, excluded.user_id),
                           device_id = COALESCE(shopping_sessions.device_id, excluded.device_id),
                           conversation_id = excluded.conversation_id,
                           updated_at = excluded.updated_at""",
                    (session_id, user["id"], device_id or stored_device, conversation["id"], now),
                )
                conn.commit()
        return conversation

    def _blueprint_task_id_for_intent(self, intent_id: Optional[str]) -> Optional[str]:
        if not intent_id:
            return None
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT blueprint_task_id FROM shopping_intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
        return row["blueprint_task_id"] if row else None

    def task_has_conflicting_intents(self, task_id: str) -> bool:
        """Quarantine ambiguous legacy ownership at read time, preserving history."""
        from backend.conversation.task_integrity import distinct_product

        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT product_category FROM shopping_intents WHERE blueprint_task_id = ?",
                (task_id,),
            ).fetchall()
        labels = [r["product_category"] for r in rows if r["product_category"]]
        return any(distinct_product(left, right)
                   for index, left in enumerate(labels) for right in labels[index + 1:])

    def _intent_id_for_blueprint_task(self, task_id: Optional[str]) -> Optional[str]:
        if not task_id:
            return None
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT intent_id FROM shopping_intents WHERE blueprint_task_id = ?",
                (task_id,),
            ).fetchone()
        return row["intent_id"] if row else None

    def _ensure_blueprint_task(
        self,
        session_id: str,
        intent_id: str,
        product_category: Optional[str] = None,
        target_query: Optional[str] = None,
        category_id: Optional[str] = None,
    ) -> Optional[str]:
        task_id = self._blueprint_task_id_for_intent(intent_id)
        if task_id:
            return task_id
        conversation = self.get_or_create_conversation_for_session(session_id)
        task = self.memory_store.create_task(
            conversation_id=conversation["id"],
            user_id=conversation["user_id"],
            marketplace_id=self._blueprint_marketplace(),
            search_query=target_query or product_category,
            category_id=category_id,
            category_name=product_category,
        )
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE shopping_intents SET blueprint_task_id = ? WHERE intent_id = ?",
                (task["id"], intent_id),
            )
            conn.commit()
        return task["id"]

    def _persist_constraints_from_state(
        self, task_id: str, state: Dict[str, Any]
    ) -> None:
        """Persist neutral requirements, never runtime/UI metadata.

        The legacy state is authoritative during the transition, so active
        constraints that disappeared from the state are removed rather than
        left behind as stale requirements.
        """
        if not task_id or not isinstance(state, dict):
            return
        store = self.memory_store
        keep_keys = set()
        currency = state.get("currency")
        price_min = state.get("price_min")
        price_max = state.get("price_max")
        if price_min is not None or price_max is not None:
            keep_keys.add("price")
            if price_min is not None and price_max is not None:
                store.set_constraint(
                    task_id,
                    "price",
                    "BETWEEN",
                    {"min": price_min, "max": price_max, "currency": currency},
                    is_hard_constraint=True,
                )
            elif price_max is not None:
                store.set_constraint(
                    task_id,
                    "price",
                    "LESS_THAN_OR_EQUAL",
                    {"max": price_max, "currency": currency},
                    is_hard_constraint=True,
                )
            else:
                store.set_constraint(
                    task_id,
                    "price",
                    "GREATER_THAN_OR_EQUAL",
                    {"min": price_min, "currency": currency},
                    is_hard_constraint=True,
                )
        conditions = state.get("conditions")
        if conditions:
            keep_keys.add("condition")
            if isinstance(conditions, (list, tuple, set)):
                store.set_constraint(task_id, "condition", "IN", list(conditions))
            else:
                store.set_constraint(task_id, "condition", "EQUALS", conditions)
        brand = state.get("brand")
        if brand:
            keep_keys.add("brand")
            brand_operator = "IN" if isinstance(brand, (list, tuple, set)) else "EQUALS"
            store.set_constraint(task_id, "brand", brand_operator, brand)
        # Persist task-local interview facts through the same canonical write path.
        # Product/runtime metadata are not search constraints.
        facts = state.get("known_preferences") or {}
        excluded_fact_keys = {"product", "price", "price_min", "price_max", "budget", "budget_min",
                              "budget_max", "currency", "brand", "brands", "condition", "conditions",
                              "buyer_delegated", "asked_interview_keys", "asked_optional_count",
                              "preference_states"}
        requirements = state.get("requirements") or []
        if isinstance(requirements, dict):
            facts = {**facts, **requirements}
            requirements = []
        for key, value in facts.items():
            if key in excluded_fact_keys:
                continue
            if value not in (None, "", [], {}):
                keep_keys.add(key)
                store.set_constraint(task_id, key, "EQUALS", value,
                                     source_message_id=state.get("source_message_id"))
        for requirement in requirements:
            if not isinstance(requirement, dict):
                continue
            if str(requirement.get("strength", "hard")).lower() == "soft":
                # Soft advice is ranking context, not a Browse filter.
                continue
            key = (
                requirement.get("key")
                or requirement.get("requirement_key")
                or requirement.get("name")
                or requirement.get("aspect")
            )
            value = requirement.get("value")
            if not key or value is None:
                continue
            keep_keys.add(str(key))
            store.set_constraint(
                task_id,
                str(key),
                str(requirement.get("operator") or requirement.get("op") or "EQUALS").upper(),
                value,
                source_text=requirement.get("source_text"),
                source_message_id=requirement.get("source_message_id") or state.get("source_message_id"),
                confidence=requirement.get("confidence", 1.0),
                is_hard_constraint=str(requirement.get("strength", "hard")).lower() == "hard",
            )
        aspect_filters = state.get("aspect_filters")
        if isinstance(aspect_filters, dict):
            for key, value in aspect_filters.items():
                if value is None or key in {"raw_aspects"}:
                    continue
                keep_keys.add(str(key))
                operator = "IN" if isinstance(value, (list, tuple, set)) else "EQUALS"
                store.set_constraint(task_id, str(key), operator, value)
        store.reconcile_constraints(task_id, keep_keys)

    def _sync_blueprint_task_from_state(
        self,
        session_id: str,
        intent_id: str,
        state: Dict[str, Any],
        displayed_items: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Mirror legacy intent state into the structured blueprint task."""
        if not intent_id or not isinstance(state, dict):
            return
        task_id = self._blueprint_task_id_for_intent(intent_id)
        if not task_id:
            task_id = self._ensure_blueprint_task(
                session_id,
                intent_id,
                product_category=state.get("product_category"),
                target_query=state.get("search_query"),
                category_id=state.get("category_id"),
            )
        if not task_id:
            return
        store = self.memory_store
        task = store.get_task(task_id)
        if not task:
            return
        from backend.conversation.task_integrity import validate_task_identity
        validate_task_identity(task, state)
        new_category_id = state.get("category_id") or state.get("explicit_category_id")
        new_category_name = state.get("category_name") or state.get("product_category")
        updates: Dict[str, Any] = {}
        if state.get("search_query") and state.get("search_query") != task.get("search_query"):
            updates["search_query"] = state.get("search_query")
        if new_category_id and str(new_category_id) != str(task.get("resolved_category_id") or ""):
            store.change_category(task_id, str(new_category_id), new_category_name)
        elif new_category_name and new_category_name != task.get("resolved_category_name"):
            updates["resolved_category_name"] = new_category_name
        if state.get("currency") and state.get("currency") != task.get("currency"):
            updates["currency"] = state.get("currency")
        if updates:
            store.update_task(task_id, updates)
        self._persist_constraints_from_state(task_id, state)
        items = displayed_items
        if items is None:
            items = state.get("items") or state.get("candidates") or []
        run = store.get_latest_search_run(task_id)
        if items:
            store.record_selected_products(
                task_id,
                items,
                search_run_id=run["id"] if run else None,
                selection_type="DISPLAYED",
                limit=20,
            )
        top_item = state.get("top_item")
        if isinstance(top_item, dict):
            store.record_selected_products(
                task_id,
                [top_item],
                search_run_id=run["id"] if run else None,
                selection_type="SELECTED",
                limit=1,
            )

    def _sync_blueprint_search_evidence(
        self,
        intent_id: str,
        session_id: str,
        search_query: str,
        category_clusters: List[Dict[str, Any]],
        aspect_distributions: Dict[str, Any],
        popular_brands: List[str],
        price_histogram: Dict[str, float],
        deals: Dict[str, Any],
        cached_items: List[Dict[str, Any]],
    ) -> None:
        if not intent_id:
            return
        task_id = self._blueprint_task_id_for_intent(intent_id)
        if not task_id:
            task_id = self._ensure_blueprint_task(
                session_id, intent_id, target_query=search_query
            )
        if not task_id:
            return
        category_id = None
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT category_id FROM shopping_intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
            category_id = row["category_id"] if row else None
        fingerprint_payload = json.dumps(
            {
                "query": search_query,
                "clusters": category_clusters,
                "aspects": aspect_distributions,
                "brands": popular_brands,
                "prices": price_histogram,
            },
            sort_keys=True,
            default=str,
        )
        idempotency_key = (
            "search:" + hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()[:32]
        )
        self.memory_store.record_search_snapshot(
            task_id,
            query_text=search_query,
            marketplace_id=self._blueprint_marketplace(),
            category_id=category_id,
            category_clusters=category_clusters,
            aspect_distributions=aspect_distributions,
            popular_brands=popular_brands,
            price_histogram=price_histogram,
            deals=deals,
            cached_items=cached_items,
            idempotency_key=idempotency_key,
        )

    def restore_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Restore temporary session state from persistent conversation/task rows."""
        try:
            restored = self.memory_store.restore_session(session_id)
            if restored:
                return restored
        except Exception:
            logger.debug("Blueprint session restore notice", exc_info=True)
        try:
            conversation = self.get_or_create_conversation_for_session(session_id)
            intent = self.get_active_intent(session_id)
            task_id = intent.get("blueprint_task_id") if intent else None
            if not task_id and intent:
                task_id = self._ensure_blueprint_task(
                    session_id,
                    intent["intent_id"],
                    product_category=intent.get("product_category"),
                    target_query=intent.get("target_query"),
                    category_id=intent.get("category_id"),
                )
            task = self.memory_store.get_task(task_id) if task_id else self.memory_store.get_active_task(conversation["id"])
            session = self.memory_store.create_or_touch_session(
                session_id=session_id,
                user_id=conversation["user_id"],
                conversation_id=conversation["id"],
                active_task_id=task["id"] if task else None,
            )
            return {"session": session, "conversation": conversation, "task": task}
        except Exception:
            logger.debug("Session restore failed", exc_info=True)
            return None

    def run_memory_maintenance(self) -> Dict[str, int]:
        """Clean expired temporary records without deleting persistent state."""
        try:
            return self.memory_store.run_maintenance()
        except Exception:
            logger.debug("Memory maintenance failed", exc_info=True)
            return {}

    def refresh_conversation_summary(
        self, session_id: str, min_new_messages: int = 6
    ) -> Optional[Dict[str, Any]]:
        """Fold new turns into the conversation's rolling summary.

        The summary is only used to keep the LLM context bounded; it never
        replaces or deletes the original messages.
        """
        try:
            conversation_id = self._conversation_id_for_session(session_id)
            if not conversation_id:
                conversation = self.get_or_create_conversation_for_session(session_id)
                conversation_id = conversation["id"]
            return self.memory_store.maybe_update_summary(
                conversation_id, min_new_messages=min_new_messages
            )
        except Exception:
            logger.debug("Conversation summary refresh failed", exc_info=True)
            return None

    def build_context(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        intent_id: Optional[str] = None,
        current_message: str = "",
        token_budget: Optional[int] = None,
        relevant_preference_keys: Optional[List[str]] = None,
    ):
        """Assemble the bounded LLM context for one shopping turn.

        Returns a ``ShoppingContext`` (or ``None`` if the layer is unavailable).
        The caller still controls what is sent to the model; this method only
        retrieves recent relevant turns, the rolling summary, task state,
        relevant preferences, selected products and minimized evidence.
        """
        try:
            conversation = self.get_or_create_conversation_for_session(
                session_id, user_id=user_id
            )
            task_id = self._blueprint_task_id_for_intent(intent_id) if intent_id else None
            if not task_id and intent_id:
                task_id = self._ensure_blueprint_task(session_id, intent_id)
            if not task_id:
                active = self.memory_store.get_active_task(conversation["id"])
                task_id = active["id"] if active else None
            from backend.memory.context_builder import ContextBuilder

            kwargs: Dict[str, Any] = {}
            if token_budget is not None:
                kwargs["token_budget"] = token_budget
            if relevant_preference_keys:
                kwargs["relevant_preference_keys"] = relevant_preference_keys
            return ContextBuilder(self.memory_store).build(
                user_id=user_id or conversation["user_id"],
                conversation_id=conversation["id"],
                task_id=task_id,
                current_message=current_message,
                **kwargs,
            )
        except Exception:
            logger.debug("Context build failed", exc_info=True)
            return None

    def _migrate_columns(self, conn: sqlite3.Connection):
        def _add_col(table: str, col: str, col_def: str):
            if self.dialect == "postgresql":
                conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {col_def}")
            else:
                cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
                if col not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
        _add_col("shopping_sessions", "user_id", "TEXT")
        _add_col("shopping_sessions", "active_connection_id", "TEXT")
        _add_col("shopping_sessions", "active_intent_id", "TEXT")
        _add_col("shopping_sessions", "conversation_id", "TEXT")
        _add_col("shopping_sessions", "state_version", "INTEGER DEFAULT 1")
        _add_col("shopping_sessions", "status", "TEXT DEFAULT 'ACTIVE'")
        _add_col("shopping_intents", "state_version", "INTEGER DEFAULT 1")
        _add_col("shopping_intents", "query_version", "INTEGER DEFAULT 1")
        _add_col("shopping_intents", "blueprint_task_id", "TEXT")
        _add_col("conversation_turns", "confidence", "REAL")
        _add_col("mobile_commands", "command_category", "TEXT DEFAULT 'MOBILE_ACTION'")

    def _init_db(self):
        with self._get_connection() as conn:
            if self.dialect == "postgresql":
                conn.execute("SELECT pg_advisory_xact_lock(84976123)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS session_connections (
                    connection_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    device_id TEXT,
                    ip_address TEXT,
                    connected_at REAL,
                    disconnected_at REAL,
                    status TEXT DEFAULT 'CONNECTED'
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS shopping_sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT,
                    device_id TEXT,
                    active_connection_id TEXT,
                    active_intent_id TEXT,
                    current_state TEXT,
                    status TEXT DEFAULT 'ACTIVE',
                    updated_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS shopping_intents (
                    intent_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    product_category TEXT,
                    target_query TEXT,
                    category_id TEXT,
                    query_version INTEGER DEFAULT 1,
                    explicit_constraints TEXT,
                    category_taxonomy TEXT,
                    cached_catalog TEXT,
                    use_case TEXT,
                    pending_slot TEXT,
                    status TEXT DEFAULT 'INTERVIEWING',
                    created_at REAL,
                    updated_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    turn_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    intent_id TEXT,
                    role TEXT,
                    utterance TEXT,
                    message_type TEXT,
                    confidence REAL,
                    created_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS intent_catalog_cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    intent_id TEXT,
                    query_version INTEGER DEFAULT 1,
                    item_id TEXT,
                    title TEXT,
                    price REAL,
                    condition TEXT,
                    product_data TEXT,
                    status TEXT DEFAULT 'ACTIVE',
                    invalidated_reason TEXT,
                    fetched_at REAL,
                    expires_at REAL,
                    UNIQUE(intent_id, query_version, item_id)
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS mobile_commands (
                    command_id TEXT PRIMARY KEY,
                    intent_id TEXT,
                    turn_id INTEGER,
                    command_type TEXT,
                    payload TEXT,
                    status TEXT DEFAULT 'CREATED',
                    screen_verified INTEGER DEFAULT 0,
                    result_data TEXT,
                    created_at REAL,
                    updated_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    prompt TEXT,
                    latency_ms REAL,
                    verified_count INTEGER,
                    top_price REAL,
                    created_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_personas (
                    user_id TEXT PRIMARY KEY,
                    persona_json TEXT,
                    updated_at REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS intent_search_evidence (
                    intent_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    search_query TEXT,
                    category_clusters_json TEXT,
                    aspect_distributions_json TEXT,
                    popular_brands_json TEXT,
                    price_histogram_json TEXT,
                    deals_json TEXT,
                    cached_items_json TEXT,
                    created_at REAL
                );
            """)
            try:
                self._migrate_columns(conn)
                self.migrate_shopping_state(conn)
                migrate_blueprint_schema(conn)
                conn.commit()
            except Exception as mig_err:
                logger.error(
                    "Required database migration failed during startup (dialect=%s): %s",
                    self.dialect,
                    mig_err,
                    exc_info=True,
                )
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise RuntimeError(
                    f"Database schema migration failed ({self.dialect}): {mig_err}"
                ) from mig_err
            logger.info("Database initialized with relational schema v2.1 (blueprint v3).")

    def save_session_state(self, session_id: str, device_id: str, state: Dict[str, Any]) -> None:
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO shopping_sessions (session_id, device_id, current_state, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    current_state = excluded.current_state,
                    updated_at = excluded.updated_at;
            """, (session_id, device_id, json.dumps(state), now))
            conn.commit()

    def get_session_state(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.execute("SELECT current_state FROM shopping_sessions WHERE session_id = ?", (session_id,))
            row = cur.fetchone()
            if row and row["current_state"]:
                return json.loads(row["current_state"])
        return None

    def get_latest_session_state(self) -> Optional[Dict[str, Any]]:
        """Retrieves the most recently updated shopping session state across devices."""
        with self._get_connection() as conn:
            cur = conn.execute("SELECT current_state FROM shopping_sessions ORDER BY updated_at DESC LIMIT 1")
            row = cur.fetchone()
            if row and row["current_state"]:
                try:
                    return json.loads(row["current_state"])
                except Exception:
                    pass
        return None

    def log_audit(self, session_id: str, prompt: str, latency_ms: float, verified_count: int, top_price: float) -> None:
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO audit_logs (session_id, prompt, latency_ms, verified_count, top_price, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (session_id, prompt, latency_ms, verified_count, top_price, now))
            conn.commit()

    def save_persona(self, user_id: str, persona: Dict[str, Any]) -> None:
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO user_personas (user_id, persona_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    persona_json = excluded.persona_json,
                    updated_at = excluded.updated_at;
            """, (user_id, json.dumps(persona), now))
            conn.commit()

    def get_persona(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.execute("SELECT persona_json FROM user_personas WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            if row and row["persona_json"]:
                return json.loads(row["persona_json"])
        return None

    def create_shopping_intent(self, *args, **kwargs) -> str:
        with self.memory_store.transaction():
            return self._create_shopping_intent(*args, **kwargs)

    def _create_shopping_intent(
        self,
        session_id: str,
        product_category: str,
        target_query: str,
        category_id: Optional[str] = None,
        explicit_constraints: Optional[Dict[str, Any]] = None,
        use_case: Optional[str] = None,
        pending_slot: Optional[Dict[str, Any]] = None,
        status: str = "INTERVIEWING",
        task_id: Optional[str] = None,
        user_id: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        if task_id:
            from backend.conversation.task_integrity import validate_task_identity
            from backend.storage.shopping_state import StateConflict
            task = self.memory_store.get_task(task_id)
            if not task:
                raise StateConflict("Unknown shopping task")
            conversation = self.get_or_create_conversation_for_session(session_id, user_id=user_id)
            if task["conversation_id"] != conversation["id"]:
                raise StateConflict("Task does not belong to this conversation")
            validate_task_identity(task, {
                "product": target_query or product_category,
                "search_query": target_query,
                "product_category": product_category,
                "category_id": category_id,
                "current_task_id": task["id"],
            })
        intent_id = f"intent-{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("INSERT INTO shopping_sessions(session_id, updated_at) VALUES (?, ?) ON CONFLICT(session_id) DO NOTHING", (session_id, now))
            # Suspend only this session's previous active intent.
            conn.execute(
                "UPDATE shopping_intents SET status = 'SUSPENDED', updated_at = ? WHERE session_id = ? AND status IN ('INTERVIEWING', 'SEARCH_READY', 'ACTIVE')",
                (now, session_id)
            )
            conn.execute("""
                INSERT INTO shopping_intents (
                    intent_id, session_id, product_category, target_query, category_id,
                    explicit_constraints, category_taxonomy, cached_catalog, use_case,
                    pending_slot, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                intent_id,
                session_id,
                product_category,
                target_query,
                category_id,
                json.dumps(explicit_constraints or {}),
                json.dumps({}),
                json.dumps([]),
                use_case,
                json.dumps(pending_slot) if pending_slot else None,
                status,
                now,
                now
            ))
            # Update shopping session with active_intent_id
            conn.execute(
                "UPDATE shopping_sessions SET active_intent_id = ?, updated_at = ? WHERE session_id = ?",
                (intent_id, now, session_id)
            )
        try:
            conversation = self.get_or_create_conversation_for_session(session_id, user_id=user_id)
            if task_id:
                task = self.memory_store.get_task(task_id)
            else:
                active_t = self.memory_store.get_active_task(conversation["id"])
                # Task ownership and versioned state are primary identity.
                # A new task is spawned when:
                # 1. An explicitly distinct category is requested (cat_differs), OR
                # 2. A distinct product objective / brand / model is requested within the same category (product_differs).
                # Refinements (budget, aspect, condition, sorting) preserve the active task.
                active_cat = str((active_t.get("resolved_category_name") if active_t else None) or (active_t.get("category_name") if active_t else None) or "").strip().lower()
                target_cat = str(product_category or "").strip().lower()
                cat_differs = bool(target_cat and active_cat and target_cat != active_cat)

                product_differs = False
                active_q = str((active_t.get("search_query") if active_t else "") or "").strip().lower()
                target_q = str(target_query or "").strip().lower()
                if active_t and target_q and active_q and target_q != active_q:
                    from backend.conversation.task_resolver import TaskResolver
                    product_differs = TaskResolver.is_distinct_product_objective(
                        active_query=active_q,
                        new_text=target_q,
                        active_cat_name=active_cat,
                        new_cat_name=target_cat,
                    )

                if active_t and not cat_differs and not product_differs:
                    task = active_t
                else:
                    if active_t and (cat_differs or product_differs):
                        self.memory_store.pause_task(active_t["id"])
                    task = self.memory_store.create_task(
                        conversation_id=conversation["id"],
                        user_id=conversation["user_id"],
                        marketplace_id=self._blueprint_marketplace(),
                        search_query=target_query,
                        category_id=category_id,
                        category_name=product_category,
                    )
            with self._get_connection() as conn:
                conn.execute(
                    "UPDATE shopping_intents SET blueprint_task_id = ? WHERE intent_id = ?",
                    (task["id"], intent_id),
                )
            if explicit_constraints:
                self._persist_constraints_from_state(task["id"], explicit_constraints)
        except Exception:
            logger.debug(
                "Blueprint task creation failed for intent %s", intent_id, exc_info=True
            )
            raise
        return intent_id

    create_intent = create_shopping_intent

    def get_active_intent(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.execute(
                "SELECT * FROM shopping_intents WHERE session_id = ? AND status IN ('INTERVIEWING', 'SEARCH_READY', 'ACTIVE') ORDER BY updated_at DESC LIMIT 1",
                (session_id,)
            )
            row = cur.fetchone()
            if row:
                d = dict(row)
                d["explicit_constraints"] = json.loads(d["explicit_constraints"] or "{}")
                d["category_taxonomy"] = json.loads(d["category_taxonomy"] or "{}")
                d["cached_catalog"] = json.loads(d["cached_catalog"] or "[]")
                d["pending_slot"] = json.loads(d["pending_slot"]) if d["pending_slot"] else None
                return d
        return None

    def update_shopping_intent(self, intent_id: str, updates: Dict[str, Any]) -> None:
        now = time.time()
        fields = []
        vals = []
        for k, v in updates.items():
            if k in ("explicit_constraints", "category_taxonomy", "cached_catalog", "pending_slot"):
                fields.append(f"{k} = ?")
                vals.append(json.dumps(v) if v is not None else None)
            elif k in ("product_category", "target_query", "category_id", "use_case", "status"):
                fields.append(f"{k} = ?")
                vals.append(v)
        if not fields:
            return
        fields.append("updated_at = ?")
        vals.append(now)
        vals.append(intent_id)
        sql = f"UPDATE shopping_intents SET {', '.join(fields)} WHERE intent_id = ?"
        with self._get_connection() as conn:
            conn.execute(sql, vals)
            conn.commit()

    def save_turn(
        self,
        session_id: str,
        intent_id: Optional[str],
        role: str,
        utterance: str,
        message_type: str = "NEW_INTENT",
        idempotency_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist a full conversation turn in the blueprint messages table.

        The legacy ``conversation_turns`` table is retained only as a fallback
        when blueprint persistence is unavailable, so the same turn is not
        duplicated in both stores during normal operation.
        """
        try:
            conversation = self.get_or_create_conversation_for_session(session_id)
            task_id = self._blueprint_task_id_for_intent(intent_id) if intent_id else None
            if not task_id and intent_id:
                task_id = self._ensure_blueprint_task(session_id, intent_id)
            msg_meta = dict(metadata or {})
            if message_type and message_type != "TEXT":
                msg_meta.setdefault("intent_type", message_type)
            self.memory_store.append_message(
                conversation_id=conversation["id"],
                role=role,
                content=utterance,
                task_id=task_id,
                message_type="TEXT",
                metadata=msg_meta or None,
                idempotency_key=idempotency_key,
            )
            # Rolling summaries are a bounded retrieval aid; the original
            # message rows remain the source of truth.
            try:
                self.memory_store.maybe_update_summary(conversation["id"])
            except Exception:
                logger.debug("Rolling summary refresh notice", exc_info=True)
            return
        except Exception:
            logger.debug(
                "Blueprint message persistence failed; using legacy conversation_turns",
                exc_info=True,
            )
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO conversation_turns (session_id, intent_id, role, utterance, message_type, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (session_id, intent_id, role, utterance, message_type, now))
            conn.commit()

    def get_session_turns(self, session_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Read persistent messages first, then fall back to legacy turns."""
        conversation_id = self._conversation_id_for_session(session_id)
        if conversation_id:
            try:
                messages = self.memory_store.get_messages(
                    conversation_id, limit=limit, ascending=True
                )
                if messages:
                    task_ids = {m.get("task_id") for m in messages if m.get("task_id")}
                    intent_map: Dict[str, str] = {}
                    if task_ids:
                        placeholders = ",".join("?" for _ in task_ids)
                        with self._get_connection() as conn:
                            rows = conn.execute(
                                f"""SELECT intent_id, blueprint_task_id FROM shopping_intents
                                    WHERE blueprint_task_id IN ({placeholders})""",
                                tuple(task_ids),
                            ).fetchall()
                            intent_map = {
                                r["blueprint_task_id"]: r["intent_id"] for r in rows
                            }
                    return [
                        {
                            "turn_id": m.get("sequence_number"),
                            "session_id": session_id,
                            "intent_id": intent_map.get(m.get("task_id")),
                            "role": str(m.get("role") or "").lower(),
                            "utterance": m.get("content"),
                            "message_type": m.get("message_type"),
                            "confidence": None,
                            "created_at": m.get("created_at"),
                            "message_id": m.get("id"),
                            "task_id": m.get("task_id"),
                        }
                        for m in messages
                    ]
            except Exception:
                logger.debug(
                    "Blueprint message read failed; using legacy conversation_turns",
                    exc_info=True,
                )
        with self._get_connection() as conn:
            cur = conn.execute(
                "SELECT * FROM conversation_turns WHERE session_id = ? ORDER BY turn_id DESC LIMIT ?",
                (session_id, limit)
            )
            rows = cur.fetchall()
            return [dict(r) for r in reversed(rows)]


    def resume_intent(self, session_id, target_category_or_query, task_id=None):
        with self.memory_store.transaction():
            return self._resume_intent(session_id, target_category_or_query, task_id)

    def _resume_intent(self, session_id, target_category_or_query, task_id=None):
        """Resume one unambiguous suspended intent, preserving unrelated state."""
        target = str(target_category_or_query or "").strip().casefold().rstrip(".!?,;")
        from artemis.gateway.turn_classifier import TurnIntentClassifier
        from artemis.ebay.aspect_compiler import AspectCompiler
        target_cat = TurnIntentClassifier.detect_product_category(target) if target else None
        target_cat_id = AspectCompiler.infer_category_id(target) if target else None
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM shopping_intents WHERE session_id=? AND status='SUSPENDED' ORDER BY updated_at DESC", (session_id,)).fetchall()
            def _row_matches(r):
                if not target:
                    return False
                if target == r["intent_id"]:
                    return True
                rcat = str(r["product_category"] or "").strip().casefold()
                rqry = str(r["target_query"] or "").strip().casefold()
                if (target in rcat or target in rqry or
                        (rcat and rcat in target) or (rqry and rqry in target)):
                    return True
                row_cat = TurnIntentClassifier.detect_product_category(rcat or rqry)
                if target_cat and row_cat and target_cat == row_cat:
                    return True
                row_cat_id = r["category_id"] or AspectCompiler.infer_category_id(rcat or rqry)
                if target_cat_id and row_cat_id and str(target_cat_id) == str(row_cat_id):
                    return True
                return False
            matches = [r for r in rows if
                       (r.get("blueprint_task_id") == task_id if task_id else _row_matches(r))]
            if not task_id and len({r.get("blueprint_task_id") for r in matches}) > 1:
                return None
            if not matches:
                return None
            selected = matches[0]
            bound_task = self.memory_store.get_task(selected.get("blueprint_task_id"))
            if not bound_task:
                return None
            from backend.conversation.task_integrity import validate_task_identity
            validate_task_identity(bound_task, {"product": selected["product_category"]})
            intent_id = selected["intent_id"]
            now = time.time()
            conn.execute("UPDATE shopping_intents SET status='SUSPENDED', updated_at=? WHERE session_id=? AND status IN ('ACTIVE','INTERVIEWING','SEARCH_READY')", (now, session_id))
            conn.execute("UPDATE shopping_intents SET status='ACTIVE', updated_at=? WHERE intent_id=? AND session_id=?", (now, intent_id, session_id))
            conn.execute("UPDATE shopping_sessions SET active_intent_id=?, updated_at=? WHERE session_id=?", (intent_id, now, session_id))
        task_id = self._blueprint_task_id_for_intent(intent_id)
        if task_id:
            self.memory_store.resume_task(task_id)
        return self.get_active_intent(session_id)

    def save_catalog_cache(self, intent_id: str, query_version: int, items: List[Dict[str, Any]], ttl_seconds: float = 900.0) -> None:
        """Alias for store_catalog_cache."""
        return self.store_catalog_cache(intent_id, query_version, items, ttl_seconds)

    def store_catalog_cache(self, intent_id: str, query_version: int, items: List[Dict[str, Any]], ttl_seconds: float = 900.0) -> None:
        """Stores candidate items in intent_catalog_cache with TTL."""
        now = time.time()
        expires_at = now + ttl_seconds
        with self._get_connection() as conn:
            for it in items:
                item_id = it.get("itemId", "")
                if not item_id:
                    continue
                price_val = 0.0
                p_obj = it.get("price")
                if isinstance(p_obj, dict):
                    try:
                        price_val = float(p_obj.get("value", 0.0))
                    except Exception:
                        pass
                elif isinstance(p_obj, (int, float)):
                    price_val = float(p_obj)
                
                conn.execute("""
                    INSERT INTO intent_catalog_cache (intent_id, query_version, item_id, title, price, condition, product_data, status, fetched_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
                    ON CONFLICT(intent_id, query_version, item_id) DO UPDATE SET
                        product_data = excluded.product_data,
                        expires_at = excluded.expires_at;
                """, (intent_id, query_version, item_id, it.get("title", ""), price_val, it.get("condition", ""), json.dumps(it), now, expires_at))
            conn.commit()

    def invalidate_catalog_cache(self, intent_id: str, current_version: int, reason: str = "QUERY_MODIFIED") -> None:
        """Invalidates older query versions in catalog cache upon user constraint modification."""
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE intent_catalog_cache SET status = 'INVALIDATED', invalidated_reason = ? WHERE intent_id = ? AND query_version < ?",
                (reason, intent_id, current_version)
            )
            conn.commit()

    def get_cached_catalog(self, intent_id: str, query_version: Optional[int] = None) -> List[Dict[str, Any]]:
        """Retrieves active cached listings for the intent."""
        now = time.time()
        sql = "SELECT product_data FROM intent_catalog_cache WHERE intent_id = ? AND status = 'ACTIVE' AND expires_at > ?"
        params = [intent_id, now]
        if query_version is not None:
            sql += " AND query_version = ?"
            params.append(query_version)
        sql += " ORDER BY id ASC"
        with self._get_connection() as conn:
            cur = conn.execute(sql, params)
            return [json.loads(r["product_data"]) for r in cur.fetchall()]

    def record_mobile_command(
        self,
        command_id: str,
        intent_id: Optional[str],
        turn_id: Optional[int],
        command_type: str,
        payload: Dict[str, Any],
        status: str = "DISPATCHED",
        command_category: str = "MOBILE_ACTION"
    ) -> None:
        """Records a new mobile execution command with category separation."""
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO mobile_commands (command_id, intent_id, turn_id, command_type, command_category, payload, status, screen_verified, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(command_id) DO UPDATE SET
                    status = excluded.status,
                    command_category = excluded.command_category,
                    updated_at = excluded.updated_at;
            """, (command_id, intent_id, turn_id, command_type, command_category, json.dumps(payload), status, now, now))
            conn.commit()

    def get_mobile_command(self, command_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a mobile command record by command_id."""
        with self._get_connection() as conn:
            cur = conn.execute("SELECT * FROM mobile_commands WHERE command_id = ?", (command_id,))
            row = cur.fetchone()
            if row:
                d = dict(row)
                d["payload"] = json.loads(d["payload"] or "{}")
                d["result_data"] = json.loads(d["result_data"] or "{}")
                return d
        return None

    def get_pending_mobile_commands(self, session_id: str) -> List[Dict[str, Any]]:
        """Retrieves non-final mobile commands for a session."""
        with self._get_connection() as conn:
            cur = conn.execute("""
                SELECT mc.* FROM mobile_commands mc
                JOIN shopping_intents si ON mc.intent_id = si.intent_id
                WHERE si.session_id = ? AND mc.status IN ('DISPATCHED', 'EXECUTING')
                ORDER BY mc.created_at ASC
            """, (session_id,))
            rows = cur.fetchall()
            res = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d["payload"] or "{}")
                d["result_data"] = json.loads(d["result_data"] or "{}")
                res.append(d)
            return res

    def update_mobile_command_status(self, command_id: str, status: str, screen_verified: bool = False, result_data: Optional[Dict[str, Any]] = None) -> None:
        """Updates mobile command execution status across the 6-state lifecycle."""
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                UPDATE mobile_commands SET status = ?, screen_verified = ?, result_data = ?, updated_at = ?
                WHERE command_id = ?
            """, (status, 1 if screen_verified else 0, json.dumps(result_data or {}), now, command_id))
            conn.commit()

    def bind_connection(
        self,
        connection_id: str,
        session_id: str,
        device_id: Optional[str] = None,
        ip_address: Optional[str] = None
    ) -> None:
        """Binds a transient WebSocket connection instance to a persistent session."""
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO shopping_sessions (session_id, device_id, active_connection_id, status, updated_at)
                VALUES (?, ?, ?, 'ACTIVE', ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    active_connection_id = excluded.active_connection_id,
                    device_id = COALESCE(excluded.device_id, shopping_sessions.device_id),
                    status = 'ACTIVE',
                    updated_at = excluded.updated_at;
            """, (session_id, device_id, connection_id, now))
            
            conn.execute("""
                INSERT INTO session_connections (connection_id, session_id, device_id, ip_address, connected_at, status)
                VALUES (?, ?, ?, ?, ?, 'CONNECTED')
                ON CONFLICT(connection_id) DO UPDATE SET
                    status = 'CONNECTED',
                    connected_at = excluded.connected_at;
            """, (connection_id, session_id, device_id, ip_address, now))
            conn.commit()
        # Temporary session state is created/touched separately from the
        # persistent conversation and shopping task. Failure here never breaks
        # the connection binding itself.
        try:
            conversation = self.get_or_create_conversation_for_session(
                session_id, device_id=device_id
            )
            intent = self.get_active_intent(session_id)
            task_id = intent.get("blueprint_task_id") if intent else None
            if not task_id and intent:
                task_id = self._ensure_blueprint_task(
                    session_id,
                    intent["intent_id"],
                    product_category=intent.get("product_category"),
                    target_query=intent.get("target_query"),
                    category_id=intent.get("category_id"),
                )
            self.memory_store.create_or_touch_session(
                session_id=session_id,
                user_id=conversation["user_id"],
                conversation_id=conversation["id"],
                active_task_id=task_id,
                device_id=device_id,
                connection_id=connection_id,
            )
        except Exception:
            logger.debug("Blueprint session bind notice", exc_info=True)

    def disconnect_connection(self, connection_id: str) -> None:
        """Marks connection as disconnected without destroying persistent session state."""
        now = time.time()
        session_id: Optional[str] = None
        still_connected = True
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE session_connections SET status = 'DISCONNECTED', disconnected_at = ? WHERE connection_id = ?",
                (now, connection_id)
            )
            cur = conn.execute("SELECT session_id FROM session_connections WHERE connection_id = ?", (connection_id,))
            row = cur.fetchone()
            if row:
                session_id = row["session_id"]
                c_cur = conn.execute(
                    "SELECT COUNT(*) as cnt FROM session_connections WHERE session_id = ? AND status = 'CONNECTED'",
                    (session_id,)
                )
                c_row = c_cur.fetchone()
                still_connected = bool(c_row and c_row["cnt"] > 0)
                if not still_connected:
                    conn.execute("UPDATE shopping_sessions SET status = 'DISCONNECTED', updated_at = ? WHERE session_id = ?", (now, session_id))
            conn.commit()
        if session_id and not still_connected:
            try:
                self.memory_store.mark_session_disconnected(session_id)
            except Exception:
                logger.debug("Blueprint session disconnect notice", exc_info=True)

    def get_session_by_connection(self, connection_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.execute("""
                SELECT s.* FROM shopping_sessions s
                JOIN session_connections c ON s.session_id = c.session_id
                WHERE c.connection_id = ?
            """, (connection_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def suspend_active_intent(self, session_id: str) -> None:
        now = time.time()
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE shopping_intents SET status = 'SUSPENDED', updated_at = ? WHERE session_id = ? AND status IN ('INTERVIEWING', 'SEARCH_READY', 'ACTIVE')",
                (now, session_id)
            )
            conn.commit()

    def update_intent_atomic(
        self,
        intent_id: str,
        updates: Dict[str, Any],
        expected_state_version: Optional[int] = None,
        increment_query_version: bool = False
    ) -> bool:
        """
        Updates shopping intent with optimistic concurrency locking.
        Increments state_version on every update.
        Increments query_version ONLY if search-defining parameters change.
        Returns True if successful, False if version collision.
        """
        now = time.time()
        fields = []
        vals = []
        for k, v in updates.items():
            if k in ("explicit_constraints", "category_taxonomy", "cached_catalog", "pending_slot"):
                fields.append(f"{k} = ?")
                vals.append(json.dumps(v) if v is not None else None)
            elif k in ("product_category", "target_query", "category_id", "use_case", "status"):
                fields.append(f"{k} = ?")
                vals.append(v)
        if not fields:
            return True
            
        fields.append("updated_at = ?")
        vals.append(now)
        fields.append("state_version = state_version + 1")
        if increment_query_version:
            fields.append("query_version = query_version + 1")
            
        vals.append(intent_id)
        where_clause = "WHERE intent_id = ?"
        if expected_state_version is not None:
            where_clause += " AND state_version = ?"
            vals.append(expected_state_version)
            
        sql = f"UPDATE shopping_intents SET {', '.join(fields)} {where_clause}"
        with self._get_connection() as conn:
            cur = conn.execute(sql, vals)
            conn.commit()
            return cur.rowcount > 0

    def save_search_evidence(
        self,
        intent_id: str,
        session_id: str,
        search_query: str,
        category_clusters: List[Dict[str, Any]],
        aspect_distributions: Dict[str, Any],
        popular_brands: List[str],
        price_histogram: Dict[str, float],
        deals: Dict[str, Any],
        cached_items: List[Dict[str, Any]]
    ) -> None:
        def _json_default(obj: Any) -> Any:
            if hasattr(obj, "to_dict") and callable(obj.to_dict):
                return obj.to_dict()
            if hasattr(obj, "model_dump") and callable(obj.model_dump):
                return obj.model_dump(mode="json")
            from dataclasses import asdict, is_dataclass

            if is_dataclass(obj) and not isinstance(obj, type):
                return asdict(obj)
            return str(obj)

        now = time.time()
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    INSERT INTO intent_search_evidence (
                        intent_id, session_id, search_query,
                        category_clusters_json, aspect_distributions_json,
                        popular_brands_json, price_histogram_json,
                        deals_json, cached_items_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (intent_id) DO UPDATE SET
                        session_id = excluded.session_id,
                        search_query = excluded.search_query,
                        category_clusters_json = excluded.category_clusters_json,
                        aspect_distributions_json = excluded.aspect_distributions_json,
                        popular_brands_json = excluded.popular_brands_json,
                        price_histogram_json = excluded.price_histogram_json,
                        deals_json = excluded.deals_json,
                        cached_items_json = excluded.cached_items_json,
                        created_at = excluded.created_at
                """, (
                    intent_id, session_id, search_query,
                    json.dumps(category_clusters, default=_json_default),
                    json.dumps(aspect_distributions, default=_json_default),
                    json.dumps(popular_brands, default=_json_default),
                    json.dumps(price_histogram, default=_json_default),
                    json.dumps(deals, default=_json_default),
                    json.dumps(cached_items, default=_json_default),
                    now
                ))
                conn.commit()
        except Exception as _e:
            logger.warning(f"save_search_evidence skipped (non-critical): {_e}")
        try:
            self._sync_blueprint_search_evidence(
                intent_id,
                session_id,
                search_query,
                category_clusters,
                aspect_distributions,
                popular_brands,
                price_histogram,
                deals,
                cached_items,
            )
        except Exception:
            logger.debug("Blueprint search evidence sync notice", exc_info=True)

    def get_search_evidence(self, intent_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cur = conn.execute("""
                SELECT intent_id, session_id, search_query,
                       category_clusters_json, aspect_distributions_json,
                       popular_brands_json, price_histogram_json,
                       deals_json, cached_items_json, created_at
                FROM intent_search_evidence WHERE intent_id = ?
            """, (intent_id,))
            row = cur.fetchone()
            if not row:
                return None
            return {
                "intent_id": row[0],
                "session_id": row[1],
                "search_query": row[2],
                "category_clusters": json.loads(row[3]) if row[3] else [],
                "aspect_distributions": json.loads(row[4]) if row[4] else {},
                "popular_brands": json.loads(row[5]) if row[5] else [],
                "price_histogram": json.loads(row[6]) if row[6] else {},
                "deals": json.loads(row[7]) if row[7] else {},
                "cached_items": json.loads(row[8]) if row[8] else [],
                "created_at": row[9]
            }


db_manager = DatabaseManager()
