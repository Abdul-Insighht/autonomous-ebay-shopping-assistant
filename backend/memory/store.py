"""Persistent implementation of the Database and Memory blueprint.

``BlueprintStore`` owns the five separated layers described in the blueprint:

1. Identity and conversation history (``users``, ``conversations``, ``messages``).
2. Shopping tasks and normalized constraints (``shopping_tasks``,
   ``task_constraints``).
3. Selected product references and minimized search evidence
   (``selected_products``, ``search_runs``, ``search_evidence``).
4. Long-term memory (``user_preferences``) and rolling summaries
   (``conversation_summaries``).
5. Temporary caches and sessions (``cache_entries``, ``taxonomy_cache``,
   ``active_sessions``).

The store is deliberately independent of the legacy shopping-state tables. It
accepts any connection factory that returns a context-managed DB-API
connection, which keeps SQLite and PostgreSQL on the same code path.

Rules encoded here:

- Session expiry never deletes a conversation or a shopping task.
- A new shopping task never overwrites an existing task.
- A task-specific request never becomes a permanent preference automatically.
- Explicit preferences outrank inferred preferences.
- Only normalized product fields are persisted, never full Browse payloads.
- Message and search writes are idempotent when an idempotency key is supplied.
- Task updates use optimistic versioning.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from backend.memory.normalization import (
    minimize_search_evidence,
    normalize_item_details,
    normalize_product,
    product_summary,
)

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
EXPLICIT = "EXPLICIT"
INFERRED = "INFERRED"

PROVENANCE_USER_STATED = "USER_STATED"
PROVENANCE_USER_CONFIRMED = "USER_CONFIRMED"
PROVENANCE_BEHAVIORAL_INFERENCE = "BEHAVIORAL_INFERENCE"
PROVENANCE_IMPORTED = "IMPORTED"

PREF_STATUS_ACTIVE = "ACTIVE"
PREF_STATUS_SUPERSEDED = "SUPERSEDED"
PREF_STATUS_FORGOTTEN = "FORGOTTEN"
PREF_STATUS_EXPIRED = "EXPIRED"

TASK_STATUS_ACTIVE = "ACTIVE"
TASK_STATUS_PAUSED = "PAUSED"
TASK_STATUS_COMPLETED = "COMPLETED"
TASK_STATUS_CANCELLED = "CANCELLED"
TASK_STATUS_EXPIRED = "EXPIRED"

CONSTRAINT_STATUS_ACTIVE = "ACTIVE"
CONSTRAINT_STATUS_SUPERSEDED = "SUPERSEDED"
CONSTRAINT_STATUS_REMOVED = "REMOVED"
CONSTRAINT_STATUS_UNRESOLVED = "UNRESOLVED"

CONSTRAINT_OPERATORS = (
    "EQUALS",
    "CONTAINS",
    "BETWEEN",
    "GREATER_THAN_OR_EQUAL",
    "LESS_THAN_OR_EQUAL",
    "NOT_EQUALS",
    "IN",
)

MESSAGE_ROLES = ("USER", "ASSISTANT", "SYSTEM")

# Constraints that belong to the shopping objective as a whole and survive a
# category change. Category-specific aspects (RAM, Storage, Color, ...) do not.
TASK_SCOPED_CONSTRAINTS = {
    "price",
    "budget",
    "brand",
    "condition",
    "conditions",
    "buying_option",
    "item_location",
    "free_shipping",
    "seller",
    "currency",
    "marketplace",
    "sort",
    "returns_accepted",
    "delivery_options",
}

import os
# Default sliding session inactivity timeout (20 minutes = 1200s, consistent with architecture blueprint)
DEFAULT_SESSION_TTL_SECONDS = int(os.environ.get("SESSION_SLIDING_TTL_SECONDS", 20 * 60))
DEFAULT_SESSION_MAX_LIFETIME_SECONDS = 24 * 60 * 60
DEFAULT_CANDIDATE_TTL_SECONDS = 30 * 60
DEFAULT_BROWSE_REFINEMENT_TTL_SECONDS = 15 * 60
DEFAULT_ITEM_DETAIL_TTL_SECONDS = 60 * 60
DEFAULT_TAXONOMY_TTL_SECONDS = 24 * 60 * 60
DEFAULT_CATEGORY_SUGGESTION_TTL_SECONDS = 6 * 60 * 60


class TaskVersionConflict(RuntimeError):
    """The task changed while a caller was applying a stale update."""


class BlueprintStoreError(RuntimeError):
    """Invalid input to a blueprint operation."""


class _BorrowedConnection:
    """Prevent legacy helpers from committing or starting nested transactions early."""

    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, sql, params=()):
        if isinstance(sql, str) and sql.strip().upper().startswith("BEGIN"):
            return None
        return self.connection.execute(sql, params)

    def commit(self):
        pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _load_json(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def infer_constraint_scope(requirement_key: str) -> str:
    key = str(requirement_key or "").strip().lower()
    return "TASK" if key in TASK_SCOPED_CONSTRAINTS else "CATEGORY"


class BlueprintStore:
    """Repository facade over the additive blueprint schema."""

    def __init__(self, connection_factory: Callable[[], Any], dialect: str = "sqlite") -> None:
        self._connection_factory = connection_factory
        self._transaction_connection = ContextVar("shopping_transaction", default=None)
        self.dialect = dialect

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------
    def _connect(self):
        conn = self._transaction_connection.get()
        return nullcontext(conn) if conn is not None else self._connection_factory()

    @contextmanager
    def transaction(self, connection=None):
        """Share one transaction across canonical operations; nested calls never commit."""
        if self._transaction_connection.get() is not None:
            yield self._transaction_connection.get()
            return
        boundary = nullcontext(connection) if connection is not None else self._connection_factory()
        with boundary as conn:
            if connection is None:
                self._begin_write(conn)
            token = self._transaction_connection.set(_BorrowedConnection(conn))
            try:
                yield conn
            finally:
                self._transaction_connection.reset(token)

    def _begin_write(self, conn) -> None:
        if self._transaction_connection.get() is not None:
            return
        if self.dialect == "sqlite":
            try:
                conn.execute("BEGIN IMMEDIATE")
            except Exception:
                # The connection may already be inside an implicit transaction.
                pass

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def get_or_create_user(self, external_user_id: str, display_name: Optional[str] = None) -> Dict[str, Any]:
        external = str(external_user_id or "").strip()
        if not external:
            raise BlueprintStoreError("external_user_id is required")
        now = _now_iso()
        with self._connect() as conn:
            # Accept either an internal user ID or an external identity. This
            # keeps preference lookups coherent whether the caller has the
            # blueprint ``users.id`` or the device/session identifier.
            row = conn.execute("SELECT * FROM users WHERE id = ?", (external,)).fetchone()
            if row:
                return dict(row)
            row = conn.execute(
                "SELECT * FROM users WHERE external_user_id = ?", (external,)
            ).fetchone()
            if row:
                return dict(row)
            user_id = _new_id("user")
            conn.execute(
                """INSERT INTO users (id, external_user_id, display_name, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(external_user_id) DO NOTHING""",
                (user_id, external, display_name, now, now),
            )
            row = conn.execute(
                "SELECT * FROM users WHERE external_user_id = ?", (external,)
            ).fetchone()
            if row:
                return dict(row)
        # Extremely defensive fallback: the row was inserted and then removed.
        return {
            "id": user_id,
            "external_user_id": external,
            "display_name": display_name,
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
        }

    def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def delete_user(self, user_id: str, purge: bool = False) -> None:
        """Apply the blueprint deletion workflow.

        ``purge=False`` performs a soft delete: the account, conversations,
        tasks and preferences are marked inactive so they are no longer
        retrieved. ``purge=True`` removes the user's blueprint rows in
        dependency order. Legacy shopping-state tables are outside this store's
        ownership and are handled by their own migration/retention process.
        """
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            raw_user_row = conn.execute(
                "SELECT external_user_id FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            user_row = dict(raw_user_row) if raw_user_row else None
            # Preferences written through the public API may be keyed by the
            # external identity (device/session) while conversations use the
            # internal user ID. Deletion must cover both.
            preference_user_ids = {user_id}
            if user_row and user_row.get("external_user_id"):
                preference_user_ids.add(str(user_row["external_user_id"]))
            if not purge:
                conn.execute(
                    "UPDATE users SET deleted_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, user_id),
                )
                conn.execute(
                    """UPDATE conversations SET status = 'DELETED', deleted_at = ?, updated_at = ?
                       WHERE user_id = ?""",
                    (now, now, user_id),
                )
                conn.execute(
                    "UPDATE shopping_tasks SET status = ?, updated_at = ? WHERE user_id = ?",
                    (TASK_STATUS_CANCELLED, now, user_id),
                )
                for preference_user_id in preference_user_ids:
                    conn.execute(
                        "UPDATE user_preferences SET status = ?, updated_at = ? WHERE user_id = ?",
                        (PREF_STATUS_FORGOTTEN, now, preference_user_id),
                    )
                conn.execute("DELETE FROM active_sessions WHERE user_id = ?", (user_id,))
                return

            conversation_ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM conversations WHERE user_id = ?", (user_id,)
                ).fetchall()
            ]
            task_ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM shopping_tasks WHERE user_id = ?", (user_id,)
                ).fetchall()
            ]
            if task_ids:
                placeholders = ",".join("?" for _ in task_ids)
                conn.execute(
                    f"""DELETE FROM search_evidence
                        WHERE search_run_id IN (
                            SELECT id FROM search_runs WHERE task_id IN ({placeholders})
                        )""",
                    tuple(task_ids),
                )
                conn.execute(
                    f"DELETE FROM search_runs WHERE task_id IN ({placeholders})",
                    tuple(task_ids),
                )
                conn.execute(
                    f"DELETE FROM selected_products WHERE task_id IN ({placeholders})",
                    tuple(task_ids),
                )
                conn.execute(
                    f"DELETE FROM task_constraints WHERE task_id IN ({placeholders})",
                    tuple(task_ids),
                )
                conn.execute(
                    f"DELETE FROM shopping_tasks WHERE id IN ({placeholders})",
                    tuple(task_ids),
                )
            if conversation_ids:
                placeholders = ",".join("?" for _ in conversation_ids)
                conn.execute(
                    f"DELETE FROM messages WHERE conversation_id IN ({placeholders})",
                    tuple(conversation_ids),
                )
                conn.execute(
                    f"DELETE FROM conversation_summaries WHERE conversation_id IN ({placeholders})",
                    tuple(conversation_ids),
                )
                conn.execute(
                    f"DELETE FROM conversations WHERE id IN ({placeholders})",
                    tuple(conversation_ids),
                )
            for preference_user_id in preference_user_ids:
                conn.execute(
                    "DELETE FROM user_preferences WHERE user_id = ?", (preference_user_id,)
                )
            conn.execute("DELETE FROM active_sessions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    def create_conversation(self, user_id: str, title: Optional[str] = None) -> Dict[str, Any]:
        conversation_id = _new_id("conv")
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO conversations
                   (id, user_id, title, status, active_task_id, created_at, updated_at, last_message_at)
                   VALUES (?, ?, ?, 'ACTIVE', NULL, ?, ?, NULL)""",
                (conversation_id, user_id, title, now, now),
            )
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            return dict(row)

    def get_conversation(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_or_create_conversation(
        self, user_id: str, conversation_id: Optional[str] = None, title: Optional[str] = None
    ) -> Dict[str, Any]:
        if conversation_id:
            existing = self.get_conversation(conversation_id)
            # A soft-deleted conversation stays in storage for audit purposes
            # but is never silently resurrected for new turns.
            if existing and not existing.get("deleted_at"):
                return existing
        return self.create_conversation(user_id, title=title)

    def list_conversations(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM conversations
                   WHERE user_id = ? AND deleted_at IS NULL
                   ORDER BY COALESCE(last_message_at, updated_at) DESC LIMIT ?""",
                (user_id, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def set_conversation_title(self, conversation_id: str, title: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title, _now_iso(), conversation_id),
            )

    def set_conversation_active_task(self, conversation_id: str, task_id: Optional[str]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET active_task_id = ?, updated_at = ? WHERE id = ?",
                (task_id, _now_iso(), conversation_id),
            )

    def delete_conversation(self, conversation_id: str) -> None:
        """Soft-delete a conversation without deleting its task history."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET status = 'DELETED', deleted_at = ?, updated_at = ? WHERE id = ?",
                (_now_iso(), _now_iso(), conversation_id),
            )

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def append_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        task_id: Optional[str] = None,
        message_type: str = "TEXT",
        metadata: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        normalized_role = str(role or "USER").strip().upper()
        if normalized_role not in MESSAGE_ROLES:
            raise BlueprintStoreError(f"Unsupported message role: {role}")
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            if idempotency_key:
                existing = conn.execute(
                    """SELECT * FROM messages
                       WHERE conversation_id = ? AND idempotency_key = ?""",
                    (conversation_id, idempotency_key),
                ).fetchone()
                if existing:
                    existing_dict = dict(existing)
                    # Enrich existing turn row metadata (e.g. intent_type) without creating a duplicate message row
                    if metadata or (message_type and message_type != "TEXT" and existing_dict.get("message_type") == "TEXT"):
                        try:
                            cur_meta = json.loads(existing_dict.get("metadata_json") or "{}") if existing_dict.get("metadata_json") else {}
                        except Exception:
                            cur_meta = {}
                        if isinstance(metadata, dict):
                            cur_meta.update(metadata)
                        if message_type and message_type != "TEXT":
                            cur_meta.setdefault("intent_type", message_type)
                        conn.execute(
                            """UPDATE messages
                               SET metadata_json = ?, task_id = COALESCE(task_id, ?)
                               WHERE id = ?""",
                            (_json(cur_meta), task_id, existing_dict["id"]),
                        )
                        updated = conn.execute("SELECT * FROM messages WHERE id = ?", (existing_dict["id"],)).fetchone()
                        return dict(updated) if updated else existing_dict
                    return existing_dict
            if self.dialect == "postgresql":
                conn.execute(
                    "SELECT id FROM conversations WHERE id = ? FOR UPDATE", (conversation_id,)
                )
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence_number), 0) AS max_seq FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            sequence = int((dict(row) if row else {}).get("max_seq") or 0) + 1
            message_id = _new_id("msg")
            conn.execute(
                """INSERT INTO messages
                   (id, conversation_id, sequence_number, role, content, message_type,
                    task_id, metadata_json, idempotency_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    message_id,
                    conversation_id,
                    sequence,
                    normalized_role,
                    str(content or ""),
                    message_type or "TEXT",
                    task_id,
                    _json(metadata) if metadata else None,
                    idempotency_key,
                    now,
                ),
            )
            conn.execute(
                """UPDATE conversations
                   SET last_message_at = ?, updated_at = ?
                   WHERE id = ?""",
                (now, now, conversation_id),
            )
            inserted = conn.execute(
                "SELECT * FROM messages WHERE id = ?", (message_id,)
            ).fetchone()
            return dict(inserted)

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            return dict(row) if row else None

    def get_messages(
        self,
        conversation_id: str,
        limit: int = 100,
        before_sequence: Optional[int] = None,
        ascending: bool = True,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM messages WHERE conversation_id = ?"
        params: List[Any] = [conversation_id]
        if before_sequence is not None:
            sql += " AND sequence_number < ?"
            params.append(int(before_sequence))
        sql += " ORDER BY sequence_number DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        rows.reverse()
        return rows if ascending else list(reversed(rows))

    def get_messages_after(
        self, conversation_id: str, sequence_number: int, limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Return messages newer than a summary checkpoint, oldest first."""
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM messages
                   WHERE conversation_id = ? AND sequence_number > ?
                   ORDER BY sequence_number ASC LIMIT ?""",
                (conversation_id, int(sequence_number), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_messages(self, conversation_id: str, limit: int = 8) -> List[Dict[str, Any]]:
        return self.get_messages(conversation_id, limit=limit, ascending=True)

    def get_relevant_recent_messages(
        self, conversation_id: str, task_id: Optional[str] = None, limit: int = 8
    ) -> List[Dict[str, Any]]:
        """Retrieve messages strictly scoped to task_id, eliminating cross-task bleed."""
        limit = max(1, int(limit))
        if not task_id:
            return self.get_recent_messages(conversation_id, limit=limit)
        with self._connect() as conn:
            task_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT * FROM messages
                       WHERE conversation_id = ? AND task_id = ?
                       ORDER BY sequence_number DESC LIMIT ?""",
                    (conversation_id, task_id, limit),
                ).fetchall()
            ]
        if task_rows:
            ordered = sorted(task_rows, key=lambda r: int(r["sequence_number"]))
            return ordered[-limit:]
        return []

    def count_messages(self, conversation_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            return int((dict(row) if row else {}).get("total") or 0)

    # ------------------------------------------------------------------
    # Shopping tasks
    # ------------------------------------------------------------------
    def create_task(
        self,
        conversation_id: str,
        user_id: str,
        marketplace_id: str = "EBAY_US",
        search_query: Optional[str] = None,
        task_type: str = "PRODUCT_SEARCH",
        parent_task_id: Optional[str] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        currency: Optional[str] = None,
        budget_min: Optional[float] = None,
        budget_max: Optional[float] = None,
        pause_other_tasks: bool = True,
        intent: str = "product_discovery",
        purchase_stage: str = "exploring",
        selected_product_id: Optional[str] = None,
        active_product_ids: Optional[List[str]] = None,
        comparison_product_ids: Optional[List[str]] = None,
        state_json: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        task_id = _new_id("task")
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            if pause_other_tasks:
                conn.execute(
                    """UPDATE shopping_tasks SET status = ?, updated_at = ?
                       WHERE conversation_id = ? AND status = ?""",
                    (TASK_STATUS_PAUSED, now, conversation_id, TASK_STATUS_ACTIVE),
                )
            conn.execute(
                """INSERT INTO shopping_tasks
                   (id, conversation_id, user_id, parent_task_id, task_type, status,
                    marketplace_id, search_query, resolved_category_id, resolved_category_name,
                    currency, budget_min, budget_max, current_search_run_id, version,
                    intent, purchase_stage, selected_product_id, active_product_ids_json,
                    comparison_product_ids_json, state_json,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1,
                           ?, ?, ?, ?, ?, ?,
                           ?, ?)""",
                (
                    task_id,
                    conversation_id,
                    user_id,
                    parent_task_id,
                    task_type or "PRODUCT_SEARCH",
                    TASK_STATUS_ACTIVE,
                    marketplace_id or "EBAY_US",
                    search_query,
                    category_id,
                    category_name,
                    currency,
                    budget_min,
                    budget_max,
                    intent or "product_discovery",
                    purchase_stage or "exploring",
                    selected_product_id,
                    _json(active_product_ids) if active_product_ids is not None else None,
                    _json(comparison_product_ids) if comparison_product_ids is not None else None,
                    _json(state_json) if state_json is not None else None,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE conversations SET active_task_id = ?, updated_at = ? WHERE id = ?",
                (task_id, now, conversation_id),
            )
            row = conn.execute("SELECT * FROM shopping_tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(row)

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shopping_tasks WHERE id = ?", (task_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_active_task(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM shopping_tasks
                   WHERE conversation_id = ? AND status IN (?, ?)
                   ORDER BY CASE status WHEN ? THEN 0 ELSE 1 END, updated_at DESC LIMIT 1""",
                (conversation_id, TASK_STATUS_ACTIVE, TASK_STATUS_PAUSED, TASK_STATUS_ACTIVE),
            ).fetchone()
            if row:
                return dict(row)
            conversation = conn.execute(
                "SELECT active_task_id FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if conversation and conversation.get("active_task_id"):
                task = conn.execute(
                    """SELECT * FROM shopping_tasks
                       WHERE id = ? AND status IN (?, ?)""",
                    (
                        conversation["active_task_id"],
                        TASK_STATUS_ACTIVE,
                        TASK_STATUS_PAUSED,
                    ),
                ).fetchone()
                return dict(task) if task else None
            return None

    def list_tasks(self, conversation_id: str, statuses: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM shopping_tasks WHERE conversation_id = ?"
        params: List[Any] = [conversation_id]
        status_list = list(statuses or [])
        if status_list:
            sql += " AND status IN (" + ",".join("?" for _ in status_list) + ")"
            params.extend(status_list)
        sql += " ORDER BY created_at ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    _TASK_UPDATABLE = {
        "parent_task_id",
        "task_type",
        "status",
        "marketplace_id",
        "search_query",
        "resolved_category_id",
        "resolved_category_name",
        "currency",
        "budget_min",
        "budget_max",
        "current_search_run_id",
        "completed_at",
        "expires_at",
        "intent",
        "purchase_stage",
        "selected_product_id",
        "active_product_ids_json",
        "comparison_product_ids_json",
        "state_json",
    }

    def update_task(
        self,
        task_id: str,
        updates: Dict[str, Any],
        expected_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        fields: List[str] = []
        values: List[Any] = []
        for key, value in (updates or {}).items():
            if key not in self._TASK_UPDATABLE:
                continue
            fields.append(f"{key} = ?")
            values.append(value)
        if not fields:
            task = self.get_task(task_id)
            if not task:
                raise BlueprintStoreError(f"Unknown task: {task_id}")
            return task
        fields.extend(["updated_at = ?", "version = version + 1"])
        values.extend([_now_iso(), task_id])
        where = "id = ?"
        if expected_version is not None:
            where += " AND version = ?"
            values.append(int(expected_version))
        with self._connect() as conn:
            self._begin_write(conn)
            cursor = conn.execute(f"UPDATE shopping_tasks SET {', '.join(fields)} WHERE {where}", values)
            if cursor.rowcount != 1:
                raise TaskVersionConflict(
                    f"Task {task_id} changed while applying an update"
                )
            row = conn.execute("SELECT * FROM shopping_tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(row)

    def pause_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.get_task(task_id)
        if not task:
            return None
        return self.update_task(task_id, {"status": TASK_STATUS_PAUSED})

    def complete_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.get_task(task_id)
        if not task:
            return None
        updated = self.update_task(
            task_id,
            {"status": TASK_STATUS_COMPLETED, "completed_at": _now_iso()},
        )
        with self._connect() as conn:
            conn.execute(
                """UPDATE conversations SET active_task_id = NULL, updated_at = ?
                   WHERE id = ? AND active_task_id = ?""",
                (_now_iso(), task["conversation_id"], task_id),
            )
        return updated

    def resume_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.get_task(task_id)
        if not task:
            return None
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            conn.execute(
                """UPDATE shopping_tasks SET status = ?, updated_at = ?
                   WHERE conversation_id = ? AND status = ? AND id <> ?""",
                (TASK_STATUS_PAUSED, now, task["conversation_id"], TASK_STATUS_ACTIVE, task_id),
            )
            conn.execute(
                """UPDATE shopping_tasks SET status = ?, updated_at = ?, version = version + 1
                   WHERE id = ?""",
                (TASK_STATUS_ACTIVE, now, task_id),
            )
            conn.execute(
                "UPDATE conversations SET active_task_id = ?, updated_at = ? WHERE id = ?",
                (task_id, now, task["conversation_id"]),
            )
            row = conn.execute("SELECT * FROM shopping_tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(row)

    def get_task_state(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Return the canonical structured task state dictionary."""
        task = self.get_task(task_id)
        if not task:
            return None
        constraints = self.get_constraints(task_id, active_only=True)
        requirements: Dict[str, Any] = {}
        for c in constraints:
            val = _load_json(c.get("value_json"))
            requirements[c["requirement_key"]] = val
        if task.get("budget_max") is not None and "budget" not in requirements:
            requirements["budget"] = task["budget_max"]

        active_products = _load_json(task.get("active_product_ids_json"), default=[])
        comparison_products = _load_json(task.get("comparison_product_ids_json"), default=[])
        state_payload = _load_json(task.get("state_json"), default={})
        if not isinstance(state_payload, dict):
            state_payload = {}

        return {
            "task_id": task["id"],
            "conversation_id": task["conversation_id"],
            "category": task.get("resolved_category_name") or task.get("search_query") or "General",
            "category_id": task.get("resolved_category_id"),
            "intent": task.get("intent") or "product_discovery",
            "purchase_stage": task.get("purchase_stage") or "exploring",
            "status": str(task.get("status") or "ACTIVE").lower(),
            "requirements": requirements,
            "filter_ast": state_payload.get("filter_ast"),
            "state_json": state_payload,
            "pending_slot": state_payload.get("pending_slot"),
            "pending_question": state_payload.get("pending_question"),
            "interview_stage": state_payload.get("interview_stage"),
            "workflow_status": state_payload.get("workflow_status"),
            "category_taxonomy": state_payload.get("category_taxonomy"),
            "taxonomy_aspects": state_payload.get("taxonomy_aspects"),
            "asked_interview_keys": state_payload.get("asked_interview_keys") or [],
            "preference_states": state_payload.get("preference_states") or {},
            "readiness_outcome": state_payload.get("readiness_outcome"),
            "known_preferences": dict(requirements),
            "search_evidence": state_payload.get("search_evidence"),
            "recommendation_decision": state_payload.get("recommendation_decision"),
            "consultation_history": state_payload.get("consultation_history") or [],
            "verified_items": state_payload.get("verified_items") or [],
            "aspect_filters": state_payload.get("aspect_filters") or {},
            "resolved_filters": state_payload.get("resolved_filters") or {},
            "uncertainty_disclosure": state_payload.get("uncertainty_disclosure"),
            "recommendation_allowed": state_payload.get("recommendation_allowed"),
            "active_product_ids": active_products if isinstance(active_products, list) else [],
            "selected_product_id": task.get("selected_product_id"),
            "comparison_product_ids": comparison_products if isinstance(comparison_products, list) else [],
            "last_activity_at": task.get("updated_at") or task.get("created_at"),
            "state_version": int(task.get("version") or 1),
        }

    def update_task_state(
        self,
        task_id: str,
        intent: Optional[str] = None,
        purchase_stage: Optional[str] = None,
        selected_product_id: Optional[str] = None,
        active_product_ids: Optional[List[str]] = None,
        comparison_product_ids: Optional[List[str]] = None,
        requirements: Optional[Dict[str, Any]] = None,
        budget: Optional[float] = None,
        state_json: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update structured task state components and increment version in one shared transaction."""
        with self.transaction():
            task_updates: Dict[str, Any] = {}
            if intent is not None:
                task_updates["intent"] = str(intent).lower()
            if purchase_stage is not None:
                task_updates["purchase_stage"] = str(purchase_stage).lower()
            if selected_product_id is not None:
                task_updates["selected_product_id"] = selected_product_id
            if active_product_ids is not None:
                task_updates["active_product_ids_json"] = _json(active_product_ids)
            if comparison_product_ids is not None:
                task_updates["comparison_product_ids_json"] = _json(comparison_product_ids)
            if budget is not None:
                task_updates["budget_max"] = float(budget)
            if state_json is not None:
                task = self.get_task(task_id) or {}
                existing_payload = _load_json(task.get("state_json"), default={})
                if not isinstance(existing_payload, dict):
                    existing_payload = {}
                merged_payload = {**existing_payload, **state_json}
                # Requirements are read from task_constraints, never a stale JSON copy.
                merged_payload.pop("known_preferences", None)
                for k, v in state_json.items():
                    if v is None:
                        merged_payload.pop(k, None)
                task_updates["state_json"] = _json(merged_payload)

            if task_updates:
                self.update_task(task_id, task_updates)

            if requirements:
                for k, v in requirements.items():
                    self.set_constraint(
                        task_id=task_id,
                        requirement_key=k,
                        operator="EQUALS",
                        value=v,
                    )
                if not task_updates:
                    with self._connect() as conn:
                        self._begin_write(conn)
                        conn.execute(
                            "UPDATE shopping_tasks SET updated_at = ?, version = version + 1 WHERE id = ?",
                            (_now_iso(), task_id),
                        )
            return self.get_task_state(task_id)

    def change_category(
        self,
        task_id: str,
        category_id: Optional[str],
        category_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Change the resolved category and invalidate category-specific constraints.

        Task-level constraints (budget, brand, condition, ...) are preserved.
        Category-scoped constraints are retained for traceability but marked
        ``UNRESOLVED`` until they are revalidated against the new taxonomy.
        """
        task = self.get_task(task_id)
        if not task:
            raise BlueprintStoreError(f"Unknown task: {task_id}")
        updated = self.update_task(
            task_id,
            {
                "resolved_category_id": category_id,
                "resolved_category_name": category_name,
            },
        )
        with self._connect() as conn:
            conn.execute(
                """UPDATE task_constraints SET status = ?, updated_at = ?
                   WHERE task_id = ? AND status = ? AND scope = 'CATEGORY'""",
                (CONSTRAINT_STATUS_UNRESOLVED, _now_iso(), task_id, CONSTRAINT_STATUS_ACTIVE),
            )
        return updated

    # ------------------------------------------------------------------
    # Task constraints
    # ------------------------------------------------------------------
    def set_constraint(
        self,
        task_id: str,
        requirement_key: str,
        operator: str,
        value: Any,
        source_text: Optional[str] = None,
        source_message_id: Optional[str] = None,
        confidence: float = 1.0,
        is_hard_constraint: bool = False,
        scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        key = str(requirement_key or "").strip()
        if not key:
            raise BlueprintStoreError("requirement_key is required")
        normalized_operator = str(operator or "EQUALS").strip().upper()
        if normalized_operator not in CONSTRAINT_OPERATORS:
            raise BlueprintStoreError(f"Unsupported constraint operator: {operator}")
        confidence_value = max(0.0, min(1.0, float(confidence)))
        value_json = _json(value)
        constraint_scope = (scope or infer_constraint_scope(key)).upper()
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            existing = conn.execute(
                """SELECT * FROM task_constraints
                   WHERE task_id = ? AND requirement_key = ? AND status = ?
                   ORDER BY updated_at DESC LIMIT 1""",
                (task_id, key, CONSTRAINT_STATUS_ACTIVE),
            ).fetchone()
            if existing:
                same = (
                    existing.get("operator") == normalized_operator
                    and _load_json(existing.get("value_json")) == _load_json(value_json)
                )
                if same:
                    conn.execute(
                        """UPDATE task_constraints
                           SET confidence = ?, is_hard_constraint = ?, source_text = COALESCE(source_text, ?),
                               source_message_id = COALESCE(source_message_id, ?), scope = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            confidence_value,
                            1 if is_hard_constraint else 0,
                            source_text,
                            source_message_id,
                            constraint_scope,
                            now,
                            existing["id"],
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM task_constraints WHERE id = ?", (existing["id"],)
                    ).fetchone()
                    return dict(row)
                conn.execute(
                    """UPDATE task_constraints SET status = ?, updated_at = ?
                       WHERE task_id = ? AND requirement_key = ? AND status = ?""",
                    (CONSTRAINT_STATUS_SUPERSEDED, now, task_id, key, CONSTRAINT_STATUS_ACTIVE),
                )
            constraint_id = _new_id("constraint")
            conn.execute(
                """INSERT INTO task_constraints
                   (id, task_id, requirement_key, operator, value_json, source_text,
                    source_message_id, confidence, is_hard_constraint, status, scope,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    constraint_id,
                    task_id,
                    key,
                    normalized_operator,
                    value_json,
                    source_text,
                    source_message_id,
                    confidence_value,
                    1 if is_hard_constraint else 0,
                    CONSTRAINT_STATUS_ACTIVE,
                    constraint_scope,
                    now,
                    now,
                ),
            )
            self._sync_task_budget(conn, task_id, key, normalized_operator, value)
            row = conn.execute(
                "SELECT * FROM task_constraints WHERE id = ?", (constraint_id,)
            ).fetchone()
            return dict(row)

    def get_constraints(
        self, task_id: str, active_only: bool = True, scope: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM task_constraints WHERE task_id = ?"
        params: List[Any] = [task_id]
        if active_only:
            sql += " AND status = ?"
            params.append(CONSTRAINT_STATUS_ACTIVE)
        if scope:
            sql += " AND scope = ?"
            params.append(scope.upper())
        sql += " ORDER BY created_at ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_constraint(self, task_id: str, requirement_key: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM task_constraints
                   WHERE task_id = ? AND requirement_key = ? AND status = ?
                   ORDER BY updated_at DESC LIMIT 1""",
                (task_id, requirement_key, CONSTRAINT_STATUS_ACTIVE),
            ).fetchone()
            return dict(row) if row else None

    def remove_constraint(self, task_id: str, requirement_key: str) -> bool:
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            cursor = conn.execute(
                """UPDATE task_constraints SET status = ?, updated_at = ?
                   WHERE task_id = ? AND requirement_key = ? AND status = ?""",
                (
                    CONSTRAINT_STATUS_REMOVED,
                    now,
                    task_id,
                    requirement_key,
                    CONSTRAINT_STATUS_ACTIVE,
                ),
            )
            if str(requirement_key).lower() in {"price", "budget"}:
                conn.execute(
                    """UPDATE shopping_tasks
                       SET budget_min = NULL, budget_max = NULL, updated_at = ?, version = version + 1
                       WHERE id = ?""",
                    (now, task_id),
                )
            return cursor.rowcount > 0

    def reconcile_constraints(self, task_id: str, keep_keys: Iterable[str]) -> int:
        """Remove active constraints no longer present in the authoritative state.

        The legacy intent state is the source of truth during the transition.
        When a user clears a budget or removes an aspect, the corresponding
        blueprint constraint must stop being active as well.
        """
        keys = {
            str(key).strip().lower()
            for key in (keep_keys or [])
            if str(key).strip()
        }
        now = _now_iso()
        removed = 0
        with self._connect() as conn:
            self._begin_write(conn)
            rows = conn.execute(
                """SELECT id, requirement_key FROM task_constraints
                   WHERE task_id = ? AND status = ?""",
                (task_id, CONSTRAINT_STATUS_ACTIVE),
            ).fetchall()
            for row in rows:
                key = str(row.get("requirement_key") or "").strip().lower()
                if key in keys:
                    continue
                conn.execute(
                    "UPDATE task_constraints SET status = ?, updated_at = ? WHERE id = ?",
                    (CONSTRAINT_STATUS_REMOVED, now, row["id"]),
                )
                removed += 1
            if "price" not in keys and "budget" not in keys:
                conn.execute(
                    """UPDATE shopping_tasks
                       SET budget_min = NULL, budget_max = NULL,
                           updated_at = ?, version = version + 1
                       WHERE id = ? AND (budget_min IS NOT NULL OR budget_max IS NOT NULL)""",
                    (now, task_id),
                )
        return removed

    def _sync_task_budget(self, conn, task_id: str, key: str, operator: str, value: Any) -> None:
        if key.lower() not in {"price", "budget", "budget_min", "budget_max", "price_min", "price_max"}:
            return
        minimum = None
        maximum = None
        if key.lower() in {"budget_min", "price_min"}:
            minimum = value
        elif key.lower() in {"budget_max", "price_max"}:
            maximum = value
        elif operator == "BETWEEN":
            if isinstance(value, dict):
                minimum = value.get("min", value.get("minimum"))
                maximum = value.get("max", value.get("maximum"))
            elif isinstance(value, (list, tuple)) and len(value) == 2:
                minimum, maximum = value[0], value[1]
        elif operator == "LESS_THAN_OR_EQUAL":
            maximum = value.get("max") if isinstance(value, dict) else value
        elif operator == "GREATER_THAN_OR_EQUAL":
            minimum = value.get("min") if isinstance(value, dict) else value
        elif operator == "EQUALS":
            if key.lower() == "budget":
                # A user's shopping budget is an upper bound ceiling (maximum), not an exact equality
                maximum = value.get("max") if isinstance(value, dict) else value
            else:
                minimum = maximum = value.get("max") if isinstance(value, dict) else value
        try:
            minimum = float(minimum) if minimum is not None else None
            maximum = float(maximum) if maximum is not None else None
        except (TypeError, ValueError):
            return
        conn.execute(
            """UPDATE shopping_tasks
               SET budget_min = ?, budget_max = ?, updated_at = ?, version = version + 1
               WHERE id = ?""",
            (minimum, maximum, _now_iso(), task_id),
        )

    def task_state(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Return the blueprint-shaped structured task state for the LLM layer."""
        task = self.get_task(task_id)
        if not task:
            return None
        constraints = self.get_constraints(task_id, active_only=True)
        selected = self.get_selected_products(task_id, limit=50)
        budget = None
        if task.get("budget_min") is not None or task.get("budget_max") is not None:
            budget = {
                "minimum": task.get("budget_min"),
                "maximum": task.get("budget_max"),
                "currency": task.get("currency"),
            }
        return {
            "task_id": task["id"],
            "intent": task.get("task_type") or "PRODUCT_SEARCH",
            "query": task.get("search_query"),
            "marketplace_id": task.get("marketplace_id"),
            "status": task.get("status"),
            "category": {
                "id": task.get("resolved_category_id"),
                "name": task.get("resolved_category_name"),
                "resolution_status": "VERIFIED" if task.get("resolved_category_id") else "UNRESOLVED",
            },
            "budget": budget,
            "constraints": [
                {
                    "requirement_key": c["requirement_key"],
                    "operator": c["operator"],
                    "value": _load_json(c.get("value_json")),
                    "scope": c.get("scope"),
                    "confidence": c.get("confidence"),
                    "is_hard_constraint": bool(c.get("is_hard_constraint")),
                }
                for c in constraints
            ],
            "selected_item_ids": [p["ebay_item_id"] for p in selected],
            "last_search_run_id": task.get("current_search_run_id"),
            "version": task.get("version"),
        }

    # ------------------------------------------------------------------
    # Selected products
    # ------------------------------------------------------------------
    def record_selected_product(
        self,
        task_id: str,
        item: Dict[str, Any],
        search_run_id: Optional[str] = None,
        selection_type: str = "DISPLAYED",
    ) -> Optional[Dict[str, Any]]:
        records = self.record_selected_products(
            task_id,
            [item],
            search_run_id=search_run_id,
            selection_type=selection_type,
            limit=1,
        )
        return records[0] if records else None

    def record_selected_products(
        self,
        task_id: str,
        items: Iterable[Dict[str, Any]],
        search_run_id: Optional[str] = None,
        selection_type: str = "DISPLAYED",
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Persist normalized references for displayed/selected listings.

        Only normalized fields are written. Complete raw Browse payloads are
        never stored. The batch uses one short transaction and one upsert per
        listing, keyed by the eBay item ID.
        """
        normalized_items: List[Dict[str, Any]] = []
        seen = set()
        for item in items or []:
            normalized = normalize_product(item)
            if not normalized:
                continue
            item_id = normalized["ebay_item_id"]
            if item_id in seen:
                continue
            seen.add(item_id)
            normalized_items.append(normalized)
            if len(normalized_items) >= max(1, int(limit)):
                break
        if not normalized_items:
            return []
        now = _now_iso()
        records: List[Dict[str, Any]] = []
        with self._connect() as conn:
            self._begin_write(conn)
            for normalized in normalized_items:
                conn.execute(
                    """INSERT INTO selected_products
                       (id, task_id, search_run_id, ebay_item_id, title, item_url, image_url,
                        price_amount, currency, condition_name, seller_username,
                        seller_feedback_score, seller_feedback_percentage,
                        normalized_product_json, selection_type, selected_at, last_verified_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(task_id, ebay_item_id) DO UPDATE SET
                           search_run_id = COALESCE(excluded.search_run_id, selected_products.search_run_id),
                           title = COALESCE(excluded.title, selected_products.title),
                           item_url = COALESCE(excluded.item_url, selected_products.item_url),
                           image_url = COALESCE(excluded.image_url, selected_products.image_url),
                           price_amount = COALESCE(excluded.price_amount, selected_products.price_amount),
                           currency = COALESCE(excluded.currency, selected_products.currency),
                           condition_name = COALESCE(excluded.condition_name, selected_products.condition_name),
                           seller_username = COALESCE(excluded.seller_username, selected_products.seller_username),
                           seller_feedback_score = COALESCE(excluded.seller_feedback_score, selected_products.seller_feedback_score),
                           seller_feedback_percentage = COALESCE(excluded.seller_feedback_percentage, selected_products.seller_feedback_percentage),
                           normalized_product_json = excluded.normalized_product_json,
                           selection_type = CASE
                               WHEN selected_products.selection_type = 'SELECTED'
                               THEN selected_products.selection_type
                               ELSE excluded.selection_type END,
                           last_verified_at = excluded.last_verified_at""",
                    (
                        _new_id("product"),
                        task_id,
                        search_run_id,
                        normalized["ebay_item_id"],
                        normalized.get("title"),
                        normalized.get("item_url"),
                        normalized.get("image_url"),
                        normalized.get("price_amount"),
                        normalized.get("currency"),
                        normalized.get("condition_name"),
                        normalized.get("seller_username"),
                        normalized.get("seller_feedback_score"),
                        normalized.get("seller_feedback_percentage"),
                        _json(normalized),
                        selection_type or "DISPLAYED",
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    """SELECT * FROM selected_products
                       WHERE task_id = ? AND ebay_item_id = ?""",
                    (task_id, normalized["ebay_item_id"]),
                ).fetchone()
                if row:
                    records.append(dict(row))
        return records

    def get_selected_product(self, task_id: str, ebay_item_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM selected_products
                   WHERE task_id = ? AND ebay_item_id = ?""",
                (task_id, str(ebay_item_id)),
            ).fetchone()
            return dict(row) if row else None

    def get_selected_products(self, task_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM selected_products
                   WHERE task_id = ?
                   ORDER BY selected_at DESC LIMIT ?""",
                (task_id, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_selected_product_verified(self, task_id: str, ebay_item_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE selected_products SET last_verified_at = ?
                   WHERE task_id = ? AND ebay_item_id = ?""",
                (_now_iso(), task_id, str(ebay_item_id)),
            )

    def record_task_products(
        self,
        task_id: str,
        items: Iterable[Dict[str, Any]],
        search_run_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Record lightweight candidate product references associated with a search run.

        Stores only primary identifiers and reference metadata (item_id, rank, title,
        price, currency, condition, item_url) in PostgreSQL/SQLite task_products,
        keeping the complete raw payload in Redis ephemeral cache.
        """
        now = _now_iso()
        records: List[Dict[str, Any]] = []
        with self._connect() as conn:
            self._begin_write(conn)
            for idx, item in enumerate(items or []):
                if idx >= max(1, int(limit)):
                    break
                item_id = str(item.get("itemId") or item.get("item_id") or "").strip()
                if not item_id:
                    continue
                title = str(item.get("title") or "")
                price = item.get("price")
                if isinstance(price, dict):
                    price_amount = float(price.get("value", 0.0) or 0.0)
                    currency = price.get("currency", "USD")
                elif price is not None:
                    try:
                        price_amount = float(price)
                    except Exception:
                        price_amount = 0.0
                    currency = item.get("currency", "USD")
                else:
                    price_amount = float(item.get("base_price", 0.0) or 0.0)
                    currency = item.get("currency", "USD")

                condition_name = item.get("condition") or item.get("condition_name")
                item_url = item.get("itemWebUrl") or item.get("item_url") or item.get("itemAffiliateWebUrl")

                rec_id = _new_id("tprod")
                from datetime import datetime, timezone, timedelta
                expires_at = (datetime.now(timezone.utc) + timedelta(seconds=24*3600)).isoformat()
                conn.execute(
                    """INSERT INTO task_products
                       (id, task_id, search_run_id, ebay_item_id, rank_order, title,
                        price_amount, currency, condition_name, item_url, cached_at, expires_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(task_id, ebay_item_id) DO UPDATE SET
                           search_run_id = COALESCE(excluded.search_run_id, task_products.search_run_id),
                           rank_order = excluded.rank_order,
                           title = COALESCE(excluded.title, task_products.title),
                           price_amount = COALESCE(excluded.price_amount, task_products.price_amount),
                           currency = COALESCE(excluded.currency, task_products.currency),
                           condition_name = COALESCE(excluded.condition_name, task_products.condition_name),
                           item_url = COALESCE(excluded.item_url, task_products.item_url),
                           cached_at = excluded.cached_at,
                           expires_at = excluded.expires_at""",
                    (rec_id, task_id, search_run_id, item_id, idx, title, price_amount, currency, condition_name, item_url, now, expires_at),
                )
                records.append({
                    "id": rec_id,
                    "task_id": task_id,
                    "search_run_id": search_run_id,
                    "ebay_item_id": item_id,
                    "rank_order": idx,
                    "title": title,
                    "price_amount": price_amount,
                    "currency": currency,
                    "condition_name": condition_name,
                    "item_url": item_url,
                    "cached_at": now,
                })
        return records

    def get_task_products(self, task_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieve lightweight candidate product references for a task."""
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM task_products
                   WHERE task_id = ?
                   ORDER BY rank_order ASC LIMIT ?""",
                (task_id, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def purge_expired_task_products(self, now: Optional[str] = None) -> int:
        """Purge stale candidate product references whose expires_at is past."""
        cutoff = now or _now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM task_products WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (cutoff,),
            )
            return cursor.rowcount if hasattr(cursor, "rowcount") else 0

    # ------------------------------------------------------------------
    # Search runs and minimized evidence
    # ------------------------------------------------------------------
    def create_search_run(
        self,
        task_id: str,
        query_text: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        compiled_filter: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            if idempotency_key:
                existing = conn.execute(
                    """SELECT * FROM search_runs
                       WHERE task_id = ? AND idempotency_key = ?""",
                    (task_id, idempotency_key),
                ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE shopping_tasks SET current_search_run_id = ?, updated_at = ? WHERE id = ?",
                        (existing["id"], now, task_id),
                    )
                    return dict(existing)
            run_id = _new_id("run")
            conn.execute(
                """INSERT INTO search_runs
                   (id, task_id, query_text, marketplace_id, category_id,
                    compiled_filter_json, result_count, fetched_count,
                    valid_candidate_count, status, idempotency_key, created_at, completed_at)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'RUNNING', ?, ?, NULL)""",
                (
                    run_id,
                    task_id,
                    query_text,
                    marketplace_id or "EBAY_US",
                    category_id,
                    _json(compiled_filter) if compiled_filter is not None else None,
                    idempotency_key,
                    now,
                ),
            )
            conn.execute(
                "UPDATE shopping_tasks SET current_search_run_id = ?, updated_at = ? WHERE id = ?",
                (run_id, now, task_id),
            )
            row = conn.execute("SELECT * FROM search_runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row)

    def complete_search_run(
        self,
        run_id: str,
        result_count: Optional[int] = None,
        fetched_count: Optional[int] = None,
        valid_candidate_count: Optional[int] = None,
        status: str = "COMPLETED",
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            conn.execute(
                """UPDATE search_runs
                   SET result_count = ?, fetched_count = ?, valid_candidate_count = ?,
                       status = ?, completed_at = ?
                   WHERE id = ?""",
                (
                    result_count,
                    fetched_count,
                    valid_candidate_count,
                    status,
                    _now_iso(),
                    run_id,
                ),
            )
            row = conn.execute("SELECT * FROM search_runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def add_search_evidence(
        self,
        search_run_id: str,
        evidence_type: str,
        evidence: Any,
        source: str = "BROWSE",
    ) -> Dict[str, Any]:
        evidence_id = _new_id("evidence")
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO search_evidence
                   (id, search_run_id, evidence_type, evidence_json, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    evidence_id,
                    search_run_id,
                    evidence_type,
                    _json(evidence),
                    source,
                    _now_iso(),
                ),
            )
            row = conn.execute(
                "SELECT * FROM search_evidence WHERE id = ?", (evidence_id,)
            ).fetchone()
            return dict(row)

    def record_search_snapshot(
        self,
        task_id: str,
        query_text: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        compiled_filter: Optional[Dict[str, Any]] = None,
        category_clusters: Any = None,
        aspect_distributions: Any = None,
        popular_brands: Any = None,
        price_histogram: Any = None,
        deals: Any = None,
        cached_items: Any = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist one search run plus minimized evidence.

        Reusing an idempotency key refreshes the evidence for the same search
        instead of creating a duplicate run. Evidence is reduced to counts,
        distributions and item IDs; full cached listing JSON is not stored.
        """
        run = self.create_search_run(
            task_id,
            query_text=query_text,
            marketplace_id=marketplace_id,
            category_id=category_id,
            compiled_filter=compiled_filter,
            idempotency_key=idempotency_key,
        )
        evidence = minimize_search_evidence(
            category_clusters=category_clusters,
            aspect_distributions=aspect_distributions,
            popular_brands=popular_brands,
            price_histogram=price_histogram,
            deals=deals,
            cached_items=cached_items,
        )
        with self._connect() as conn:
            self._begin_write(conn)
            conn.execute(
                "DELETE FROM search_evidence WHERE search_run_id = ?", (run["id"],)
            )
            now = _now_iso()
            for evidence_type, payload in evidence.items():
                conn.execute(
                    """INSERT INTO search_evidence
                       (id, search_run_id, evidence_type, evidence_json, source, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        _new_id("evidence"),
                        run["id"],
                        evidence_type,
                        _json(payload),
                        "BROWSE",
                        now,
                    ),
                )
        cached_count = evidence["cached_items"]["count"]
        return self.complete_search_run(
            run["id"],
            result_count=cached_count,
            fetched_count=cached_count,
            valid_candidate_count=cached_count,
            status="COMPLETED",
        ) or run

    def get_latest_search_run(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM search_runs
                   WHERE task_id = ? ORDER BY created_at DESC LIMIT 1""",
                (task_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_latest_evidence(self, task_id: str) -> Dict[str, Any]:
        run = self.get_latest_search_run(task_id)
        if not run:
            return {}
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT evidence_type, evidence_json, source, created_at
                   FROM search_evidence WHERE search_run_id = ?
                   ORDER BY created_at ASC""",
                (run["id"],),
            ).fetchall()
        result: Dict[str, Any] = {
            "search_run_id": run["id"],
            "query": run.get("query_text"),
            "status": run.get("status"),
            "result_count": run.get("result_count"),
            "fetched_count": run.get("fetched_count"),
            "valid_candidate_count": run.get("valid_candidate_count"),
            "created_at": run.get("created_at"),
        }
        for row in rows:
            result[row["evidence_type"]] = _load_json(row["evidence_json"])
        return result

    # ------------------------------------------------------------------
    # Rolling summaries
    # ------------------------------------------------------------------
    def upsert_summary(
        self,
        conversation_id: str,
        summary_text: str,
        covers_through_sequence: int,
        summary_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            if summary_version is None:
                row = conn.execute(
                    """SELECT COALESCE(MAX(summary_version), 0) AS version
                       FROM conversation_summaries WHERE conversation_id = ?""",
                    (conversation_id,),
                ).fetchone()
                summary_version = int((dict(row) if row else {}).get("version") or 0) + 1
            existing = conn.execute(
                """SELECT * FROM conversation_summaries
                   WHERE conversation_id = ? AND summary_version = ?""",
                (conversation_id, int(summary_version)),
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE conversation_summaries
                       SET summary_text = ?, covers_through_sequence = ?, updated_at = ?
                       WHERE id = ?""",
                    (summary_text, int(covers_through_sequence), now, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM conversation_summaries WHERE id = ?", (existing["id"],)
                ).fetchone()
                return dict(row)
            summary_id = _new_id("summary")
            conn.execute(
                """INSERT INTO conversation_summaries
                   (id, conversation_id, summary_text, summary_version,
                    covers_through_sequence, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    summary_id,
                    conversation_id,
                    summary_text,
                    int(summary_version),
                    int(covers_through_sequence),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM conversation_summaries WHERE id = ?", (summary_id,)
            ).fetchone()
            return dict(row)

    def get_latest_summary(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM conversation_summaries
                   WHERE conversation_id = ?
                   ORDER BY summary_version DESC LIMIT 1""",
                (conversation_id,),
            ).fetchone()
            return dict(row) if row else None

    def build_rolling_summary(
        self,
        conversation_id: str,
        max_chars: int = 2200,
        max_new_messages: int = 40,
    ) -> Optional[Dict[str, Any]]:
        """Fold un-summarized messages into a new rolling summary version.

        Summaries are retrieval aids only: the original rows in ``messages``
        are never deleted or rewritten. This extractive implementation keeps
        the most recent dialogue that fits the character budget.
        """
        latest = self.get_latest_summary(conversation_id)
        covered = int((latest or {}).get("covers_through_sequence") or 0)
        messages = self.get_messages_after(
            conversation_id, covered, limit=max(1, int(max_new_messages))
        )
        if not messages:
            return latest
        lines: List[str] = []
        for message in messages:
            text = " ".join(str(message.get("content") or "").split())
            if not text:
                continue
            role = "User" if str(message.get("role")).upper() == "USER" else "Assistant"
            lines.append(f"{role}: {text[:400]}")
        if not lines:
            return latest
        previous = str((latest or {}).get("summary_text") or "").strip()
        combined = "\n".join(filter(None, [previous, *lines]))
        if len(combined) > max_chars:
            combined = combined[-max_chars:]
            newline = combined.find("\n")
            if newline != -1:
                combined = combined[newline + 1 :]
        return self.upsert_summary(
            conversation_id,
            combined,
            covers_through_sequence=int(messages[-1]["sequence_number"]),
        )

    def maybe_update_summary(
        self,
        conversation_id: str,
        min_new_messages: int = 6,
        max_chars: int = 2200,
    ) -> Optional[Dict[str, Any]]:
        """Refresh the summary only after enough new turns have accumulated."""
        latest = self.get_latest_summary(conversation_id)
        covered = int((latest or {}).get("covers_through_sequence") or 0)
        total = self.count_messages(conversation_id)
        if total - covered < max(1, int(min_new_messages)):
            return latest
        return self.build_rolling_summary(conversation_id, max_chars=max_chars)

    # ------------------------------------------------------------------
    # Long-term preferences
    # ------------------------------------------------------------------
    def insert_preference(self, record: Dict[str, Any]) -> Dict[str, Any]:
        user_id = str(record.get("user_id") or "").strip()
        key = str(record.get("preference_key") or "").strip()
        scope = str(record.get("scope") or "global").strip().lower()
        if not user_id or not key:
            raise BlueprintStoreError("user_id and preference_key are required")
        preference_type = str(record.get("preference_type") or EXPLICIT).upper()
        if preference_type not in (EXPLICIT, INFERRED):
            raise BlueprintStoreError(f"Unsupported preference_type: {preference_type}")
        provenance = str(record.get("provenance") or PROVENANCE_USER_STATED).upper()
        confidence = max(0.0, min(1.0, float(record.get("confidence", 1.0))))
        value_json = record.get("preference_value_json")
        if not isinstance(value_json, str):
            value_json = _json(value_json)
        now = _now_iso()
        with self._connect() as conn:
            self._begin_write(conn)
            # A newer explicit value supersedes every active value for the key.
            # An inferred value only supersedes older inferred values; it never
            # silently overrides a direct user statement.
            if preference_type == EXPLICIT:
                conn.execute(
                    """UPDATE user_preferences SET status = ?, updated_at = ?
                       WHERE user_id = ? AND preference_key = ? AND scope = ? AND status = ?""",
                    (PREF_STATUS_SUPERSEDED, now, user_id, key, scope, PREF_STATUS_ACTIVE),
                )
            else:
                conn.execute(
                    """UPDATE user_preferences SET status = ?, updated_at = ?
                       WHERE user_id = ? AND preference_key = ? AND scope = ? AND status = ?
                         AND preference_type = ?""",
                    (
                        PREF_STATUS_SUPERSEDED,
                        now,
                        user_id,
                        key,
                        scope,
                        PREF_STATUS_ACTIVE,
                        INFERRED,
                    ),
                )
            preference_id = _new_id("pref")
            conn.execute(
                """INSERT INTO user_preferences
                   (id, user_id, preference_key, scope, preference_value_json, preference_type,
                    provenance, confidence, status, source_message_id, created_at,
                    updated_at, last_confirmed_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    preference_id,
                    user_id,
                    key,
                    scope,
                    value_json,
                    preference_type,
                    provenance,
                    confidence,
                    str(record.get("status") or PREF_STATUS_ACTIVE).upper(),
                    record.get("source_message_id"),
                    now,
                    now,
                    record.get("last_confirmed_at") or (now if preference_type == EXPLICIT else None),
                    record.get("expires_at"),
                ),
            )
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE id = ?", (preference_id,)
            ).fetchone()
            return dict(row)

    def update_preference(self, record: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(record)
        merged["preference_type"] = EXPLICIT
        merged["provenance"] = merged.get("provenance") or PROVENANCE_USER_CONFIRMED
        return self.insert_preference(merged)

    def forget_preference(self, user_id: str, preference_key: str, scope: Optional[str] = None) -> bool:
        now = _now_iso()
        with self._connect() as conn:
            if scope:
                cursor = conn.execute(
                    """UPDATE user_preferences SET status = ?, updated_at = ?
                       WHERE user_id = ? AND preference_key = ? AND scope = ? AND status = ?""",
                    (PREF_STATUS_FORGOTTEN, now, user_id, preference_key, str(scope).strip().lower(), PREF_STATUS_ACTIVE),
                )
            else:
                cursor = conn.execute(
                    """UPDATE user_preferences SET status = ?, updated_at = ?
                       WHERE user_id = ? AND preference_key = ? AND status = ?""",
                    (PREF_STATUS_FORGOTTEN, now, user_id, preference_key, PREF_STATUS_ACTIVE),
                )
            return cursor.rowcount > 0

    def _active_preferences(self, user_id: str, scope: Optional[str] = None) -> List[Dict[str, Any]]:
        now = _now_iso()
        with self._connect() as conn:
            if scope:
                scope_clean = str(scope).strip().lower()
                rows = conn.execute(
                    """SELECT * FROM user_preferences
                       WHERE user_id = ? AND status = ? AND scope IN ('global', ?)
                         AND (expires_at IS NULL OR expires_at > ?)""",
                    (user_id, PREF_STATUS_ACTIVE, scope_clean, now),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM user_preferences
                       WHERE user_id = ? AND status = ?
                         AND (expires_at IS NULL OR expires_at > ?)""",
                    (user_id, PREF_STATUS_ACTIVE, now),
                ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _choose_preference(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not rows:
            return None
        explicit = [r for r in rows if r.get("preference_type") == EXPLICIT]
        candidates = explicit or rows
        return sorted(
            candidates,
            key=lambda r: (
                float(r.get("confidence") or 0.0),
                str(r.get("updated_at") or ""),
            ),
            reverse=True,
        )[0]

    def get_preference(self, user_id: str, preference_key: str, scope: Optional[str] = None) -> Optional[Dict[str, Any]]:
        rows = [
            r
            for r in self._active_preferences(user_id, scope=scope)
            if r.get("preference_key") == preference_key
        ]
        if scope:
            scoped = [r for r in rows if r.get("scope") == str(scope).strip().lower()]
            if scoped:
                return self._choose_preference(scoped)
        return self._choose_preference(rows)

    def get_relevant_preferences(
        self,
        user_id: str,
        category: Optional[str] = None,
        relevant_keys: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        target_scope = str(category).strip().lower() if category else None
        for row in self._active_preferences(user_id, scope=target_scope):
            grouped.setdefault(str(row.get("preference_key")), []).append(row)
        allowed = {str(k).lower() for k in (relevant_keys or []) if k}
        selected: List[Dict[str, Any]] = []
        for key in sorted(grouped):
            if allowed and key.lower() not in allowed:
                continue
            chosen = self._choose_preference(grouped[key])
            if chosen:
                selected.append(chosen)
        return selected

    def expire_preferences(self, now: Optional[str] = None) -> int:
        cutoff = now or _now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """UPDATE user_preferences SET status = ?, updated_at = ?
                   WHERE status = ? AND expires_at IS NOT NULL AND expires_at <= ?""",
                (PREF_STATUS_EXPIRED, cutoff, PREF_STATUS_ACTIVE, cutoff),
            )
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Temporary cache (Redis replacement for the local MVP)
    # ------------------------------------------------------------------
    def _cache_backend(self):
        """Redis-first ephemeral cache backend; BlueprintStore local tables as fallback."""
        adapter = getattr(self, "_redis_cache_adapter", None)
        if adapter is None:
            try:
                from backend.storage.redis_adapter import RedisCacheAdapter

                adapter = RedisCacheAdapter(fallback_store=self)
                self._redis_cache_adapter = adapter
            except Exception:
                return None
        return adapter

    def _db_cache_put(self, namespace: str, key: str, payload: Any, ttl_seconds: float) -> str:
        cache_key = f"{namespace}:{key}"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO cache_entries
                   (cache_key, namespace, payload_json, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(cache_key) DO UPDATE SET
                       payload_json = excluded.payload_json,
                       created_at = excluded.created_at,
                       expires_at = excluded.expires_at""",
                (cache_key, namespace, _json(payload), now, now + float(ttl_seconds)),
            )
        return cache_key

    def _db_cache_get(self, namespace: str, key: str) -> Optional[Any]:
        cache_key = f"{namespace}:{key}"
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM cache_entries WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            if float(row.get("expires_at") or 0) <= time.time():
                conn.execute("DELETE FROM cache_entries WHERE cache_key = ?", (cache_key,))
                return None
            return _load_json(row.get("payload_json"))

    def _db_cache_delete(self, namespace: str, key: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM cache_entries WHERE cache_key = ?", (f"{namespace}:{key}",)
            )

    def cache_put(self, namespace: str, key: str, payload: Any, ttl_seconds: float) -> str:
        cache_key = f"{namespace}:{key}"
        cache = self._cache_backend()
        if cache is not None and cache.is_redis_available:
            cache.set(namespace, key, payload, ttl_seconds=int(float(ttl_seconds)))
            return cache_key
        return self._db_cache_put(namespace, key, payload, ttl_seconds)

    def cache_get(self, namespace: str, key: str) -> Optional[Any]:
        cache = self._cache_backend()
        if cache is not None and cache.is_redis_available:
            return cache.get(namespace, key)
        return self._db_cache_get(namespace, key)

    def cache_delete(self, namespace: str, key: str) -> None:
        cache = self._cache_backend()
        if cache is not None and cache.is_redis_available:
            cache.delete(namespace, key)
            return
        self._db_cache_delete(namespace, key)

    # Explicit cache families from the blueprint's cache matrix. Each helper
    # keeps the recommended TTL and stores normalized data only.
    def put_browse_refinements(
        self,
        cache_key: str,
        refinements: Any,
        ttl_seconds: float = DEFAULT_BROWSE_REFINEMENT_TTL_SECONDS,
    ) -> str:
        return self.cache_put("browse:refinements", cache_key, refinements, ttl_seconds)

    def get_browse_refinements(self, cache_key: str) -> Optional[Any]:
        return self.cache_get("browse:refinements", cache_key)

    def put_browse_candidates(
        self,
        search_run_id: str,
        candidates: Iterable[Dict[str, Any]],
        ttl_seconds: float = DEFAULT_CANDIDATE_TTL_SECONDS,
    ) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for item in candidates or []:
            summary = product_summary(item)
            if summary.get("item_id"):
                normalized.append(summary)
        self.cache_put(
            "browse:candidates",
            search_run_id,
            {"search_run_id": search_run_id, "candidates": normalized},
            ttl_seconds,
        )
        return normalized

    def get_browse_candidates(self, search_run_id: str) -> List[Dict[str, Any]]:
        payload = self.cache_get("browse:candidates", search_run_id)
        return (payload or {}).get("candidates") or []

    def put_item_details(
        self,
        marketplace_id: str,
        item_id: str,
        details: Dict[str, Any],
        ttl_seconds: float = DEFAULT_ITEM_DETAIL_TTL_SECONDS,
    ) -> Optional[str]:
        normalized = normalize_item_details(details)
        if not normalized:
            return None
        normalized.setdefault("cached_at", time.time())
        return self.cache_put(
            f"ebay:item:{marketplace_id}", str(item_id), normalized, ttl_seconds
        )

    def get_item_details(self, marketplace_id: str, item_id: str) -> Optional[Dict[str, Any]]:
        return self.cache_get(f"ebay:item:{marketplace_id}", str(item_id))

    @staticmethod
    def _suggestion_key(marketplace_id: str, query: str) -> str:
        digest = hashlib.sha256(str(query or "").strip().lower().encode("utf-8")).hexdigest()[:24]
        return f"{marketplace_id}:{digest}"

    def put_category_suggestions(
        self,
        marketplace_id: str,
        query: str,
        suggestions: Any,
        ttl_seconds: float = DEFAULT_CATEGORY_SUGGESTION_TTL_SECONDS,
    ) -> str:
        return self.cache_put(
            "taxonomy:suggestions",
            self._suggestion_key(marketplace_id, query),
            suggestions,
            ttl_seconds,
        )

    def get_category_suggestions(self, marketplace_id: str, query: str) -> Optional[Any]:
        return self.cache_get(
            "taxonomy:suggestions", self._suggestion_key(marketplace_id, query)
        )

    def purge_expired_cache(self) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM cache_entries WHERE expires_at <= ?", (time.time(),)
            )
            return cursor.rowcount

    def put_taxonomy(
        self,
        marketplace_id: str,
        category_id: Optional[str],
        payload: Any,
        ttl_seconds: float = DEFAULT_TAXONOMY_TTL_SECONDS,
        category_tree_id: str = "0",
        category_tree_version: str = "v1.0",
        category_name: Optional[str] = None,
        source: str = "live",
        response_hash: Optional[str] = None,
    ) -> str:
        cache_key = f"taxonomy:aspects:{marketplace_id}:{category_tree_id}:{category_tree_version}:{category_id or 'tree'}"
        legacy_key = f"taxonomy:aspects:{marketplace_id}:{category_id or 'tree'}"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO taxonomy_cache
                   (cache_key, marketplace_id, category_tree_id, category_tree_version, category_id, category_name, payload_json, fetched_at, expires_at, source, response_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(cache_key) DO UPDATE SET
                       marketplace_id = excluded.marketplace_id,
                       category_tree_id = excluded.category_tree_id,
                       category_tree_version = excluded.category_tree_version,
                       category_id = excluded.category_id,
                       category_name = excluded.category_name,
                       payload_json = excluded.payload_json,
                       fetched_at = excluded.fetched_at,
                       expires_at = excluded.expires_at,
                       source = excluded.source,
                       response_hash = excluded.response_hash""",
                (cache_key, marketplace_id, category_tree_id, category_tree_version, category_id, category_name, _json(payload), now, now + float(ttl_seconds), source, response_hash),
            )
            if legacy_key != cache_key:
                conn.execute(
                    """INSERT INTO taxonomy_cache
                       (cache_key, marketplace_id, category_tree_id, category_tree_version, category_id, category_name, payload_json, fetched_at, expires_at, source, response_hash)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(cache_key) DO UPDATE SET
                           payload_json = excluded.payload_json,
                           fetched_at = excluded.fetched_at,
                           expires_at = excluded.expires_at""",
                    (legacy_key, marketplace_id, category_tree_id, category_tree_version, category_id, category_name, _json(payload), now, now + float(ttl_seconds), source, response_hash),
                )
        return cache_key

    def get_taxonomy(
        self,
        marketplace_id: str,
        category_id: Optional[str],
        category_tree_id: Optional[str] = None,
        category_tree_version: Optional[str] = None,
    ) -> Optional[Any]:
        tree_id = category_tree_id or "0"
        version = category_tree_version or "v1.0"
        cache_key = f"taxonomy:aspects:{marketplace_id}:{tree_id}:{version}:{category_id or 'tree'}"
        legacy_key = f"taxonomy:aspects:{marketplace_id}:{category_id or 'tree'}"
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM taxonomy_cache WHERE cache_key = ? OR cache_key = ? ORDER BY CASE WHEN cache_key = ? THEN 0 ELSE 1 END LIMIT 1",
                (cache_key, legacy_key, cache_key),
            ).fetchone()
            if not row:
                return None
            r_dict = dict(row)
            if float(r_dict.get("expires_at") or 0) <= now:
                conn.execute("DELETE FROM taxonomy_cache WHERE cache_key IN (?, ?)", (cache_key, legacy_key))
                return None
            return _load_json(r_dict.get("payload_json"))

    def purge_expired_taxonomy(self) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM taxonomy_cache WHERE expires_at <= ?", (time.time(),)
            )
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Sessions (temporary, never the source of truth)
    # ------------------------------------------------------------------
    def create_or_touch_session(
        self,
        session_id: str,
        user_id: str,
        conversation_id: str,
        active_task_id: Optional[str] = None,
        device_id: Optional[str] = None,
        connection_id: Optional[str] = None,
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        max_lifetime_seconds: float = DEFAULT_SESSION_MAX_LIFETIME_SECONDS,
    ) -> Dict[str, Any]:
        now = time.time()
        expires_at = now + float(ttl_seconds)
        max_expires_at = now + float(max_lifetime_seconds)
        with self._connect() as conn:
            self._begin_write(conn)
            existing = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if existing:
                created_at = float(existing.get("created_at") or now)
                absolute_max = min(
                    float(existing.get("max_expires_at") or max_expires_at),
                    created_at + float(max_lifetime_seconds),
                )
                if absolute_max <= now:
                    # The absolute session lifetime elapsed. Start a new lifetime
                    # for the reconnecting user; persistent state is untouched.
                    absolute_max = max_expires_at
                conn.execute(
                    """UPDATE active_sessions
                       SET user_id = ?, conversation_id = ?, active_task_id = ?,
                           device_id = COALESCE(?, device_id),
                           connection_id = COALESCE(?, connection_id),
                           status = 'ACTIVE', last_activity_at = ?,
                           expires_at = ?, max_expires_at = ?
                       WHERE session_id = ?""",
                    (
                        user_id,
                        conversation_id,
                        active_task_id,
                        device_id,
                        connection_id,
                        now,
                        min(expires_at, absolute_max),
                        absolute_max,
                        session_id,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO active_sessions
                       (session_id, user_id, conversation_id, active_task_id, device_id,
                        connection_id, status, created_at, last_activity_at,
                        expires_at, max_expires_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?)""",
                    (
                        session_id,
                        user_id,
                        conversation_id,
                        active_task_id,
                        device_id,
                        connection_id,
                        now,
                        now,
                        expires_at,
                        max_expires_at,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            return dict(row)

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._connect() as conn:
            raw_row = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if not raw_row:
                return None
            row = dict(raw_row)
            if row.get("status") != "ACTIVE":
                return None
            if float(row.get("expires_at") or 0) <= now or float(row.get("max_expires_at") or 0) <= now:
                conn.execute(
                    "UPDATE active_sessions SET status = 'EXPIRED' WHERE session_id = ?",
                    (session_id,),
                )
                return None
            return row

    def touch_session(
        self, session_id: str, ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS
    ) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._connect() as conn:
            raw_row = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if not raw_row:
                return None
            row = dict(raw_row)
            max_expires = float(row.get("max_expires_at") or 0)
            if max_expires <= now:
                conn.execute(
                    "UPDATE active_sessions SET status = 'EXPIRED' WHERE session_id = ?",
                    (session_id,),
                )
                return None
            conn.execute(
                """UPDATE active_sessions
                   SET status = 'ACTIVE', last_activity_at = ?, expires_at = ?
                   WHERE session_id = ?""",
                (now, min(now + float(ttl_seconds), max_expires), session_id),
            )
            updated = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def mark_session_disconnected(self, session_id: str) -> None:
        """Mark a connection closed without expiring or deleting persistent state."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE active_sessions SET status = 'DISCONNECTED', last_activity_at = ? WHERE session_id = ?",
                (time.time(), session_id),
            )

    def expire_session(self, session_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE active_sessions SET status = 'EXPIRED' WHERE session_id = ?",
                (session_id,),
            )

    def restore_session(
        self,
        session_id: str,
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        max_lifetime_seconds: float = DEFAULT_SESSION_MAX_LIFETIME_SECONDS,
    ) -> Optional[Dict[str, Any]]:
        """Restore a session from persistent conversation/task state.

        An expired temporary session may be recreated; the conversation and
        shopping task are loaded from the persistent database, never deleted.
        """
        with self._connect() as conn:
            raw_row = conn.execute(
                "SELECT * FROM active_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if not raw_row:
            return None
        row = dict(raw_row)
        conversation = self.get_conversation(row["conversation_id"])
        if not conversation:
            return None
        task_id = row.get("active_task_id") or conversation.get("active_task_id")
        task = self.get_task(task_id) if task_id else None
        if not task and conversation.get("active_task_id"):
            task = self.get_task(conversation["active_task_id"])
        session = self.create_or_touch_session(
            session_id=session_id,
            user_id=row["user_id"],
            conversation_id=row["conversation_id"],
            active_task_id=task["id"] if task else None,
            device_id=row.get("device_id"),
            connection_id=row.get("connection_id"),
            ttl_seconds=ttl_seconds,
            max_lifetime_seconds=max_lifetime_seconds,
        )
        return {"session": session, "conversation": conversation, "task": task}

    def purge_expired_sessions(self, retention_seconds: float = 7 * 24 * 60 * 60) -> int:
        """Remove old temporary session rows only; conversations/tasks stay."""
        cutoff = time.time() - float(retention_seconds)
        with self._connect() as conn:
            cursor = conn.execute(
                """DELETE FROM active_sessions
                   WHERE status IN ('EXPIRED', 'DISCONNECTED') AND last_activity_at <= ?""",
                (cutoff,),
            )
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------
    def run_maintenance(self) -> Dict[str, int]:
        return {
            "expired_cache_entries": self.purge_expired_cache(),
            "expired_taxonomy_entries": self.purge_expired_taxonomy(),
            "expired_preferences": self.expire_preferences(),
            "expired_sessions": self.purge_expired_sessions(),
            "expired_task_products": self.purge_expired_task_products(),
        }

    def vacuum(self) -> None:
        """Reclaim SQLite pages during controlled maintenance only."""
        if self.dialect != "sqlite":
            return
        with self._connect() as conn:
            conn.execute("VACUUM")


# ----------------------------------------------------------------------
# Process-wide default store (bound by DatabaseManager at startup)
# ----------------------------------------------------------------------
_DEFAULT_STORE: Optional[BlueprintStore] = None


def set_store(store: Optional[BlueprintStore]) -> None:
    global _DEFAULT_STORE
    _DEFAULT_STORE = store


def get_store() -> BlueprintStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        try:
            from artemis.memory.database import db_manager
            _DEFAULT_STORE = BlueprintStore(db_manager._get_connection, db_manager.dialect)
        except Exception as init_err:
            import os
            app_env = (
                os.getenv("APP_ENV")
                or os.getenv("ENVIRONMENT")
                or os.getenv("ARTEMIS_ENV")
                or ""
            ).strip().lower()
            configured_url = (
                os.getenv("SHOPPING_DATABASE_URL")
                or os.getenv("DATABASE_URL")
                or ""
            ).strip()
            pg_configured = configured_url.startswith(("postgresql://", "postgres://"))
            if app_env in ("production", "prod") or pg_configured:
                raise RuntimeError(
                    "DatabaseManager initialization failed with PostgreSQL/production "
                    f"configuration; silent fallback to SQLite is forbidden: {init_err}"
                ) from init_err

            from artemis.core.paths import runtime_directory
            from backend.storage.connection import Connection
            from backend.storage.blueprint_schema import migrate_blueprint_schema
            db_path = runtime_directory() / "ebay_assistant.db"

            def _conn_factory():
                return Connection.open(str(db_path), dialect="sqlite")

            with _conn_factory() as c:
                migrate_blueprint_schema(c)
                c.commit()
            _DEFAULT_STORE = BlueprintStore(_conn_factory, dialect="sqlite")
    return _DEFAULT_STORE
