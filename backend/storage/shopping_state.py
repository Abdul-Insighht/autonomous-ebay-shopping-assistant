"""Additive state migration and immutable display batches for both DB engines."""
from copy import deepcopy
import hashlib
import json
import time
import uuid


class StateConflict(RuntimeError):
    """A result belongs to an intent revision that is no longer current."""


# Runtime/UI metadata must not participate in search identity. This allow-list
# describes protocol fields, not categories, brands, products or example values.
SEARCH_FIELDS = (
    "search_query", "product", "product_subtype", "filter_ast",
    "category_id", "explicit_category_id", "marketplace", "locale", "currency",
    "price_min", "price_max", "conditions", "aspect_filters", "buying_option", "item_location",
    "delivery_location", "location", "region", "sellers", "exclude_sellers", "free_shipping",
    "returns_accepted", "free_returns", "delivery_options", "authorized_seller", "sold_items",
    "completed_items", "deals_and_savings", "sale_items", "listed_as_lots", "search_in_description",
    "benefits_charity", "psa_vault", "sort", "price_preference",
    "requirements", "destination", "canonical_product_text",
    "target_gpu", "condition_grade", "raw_aspects", "explicit_unresolved_constraints",
)


def _normalize_ast_for_fingerprint(ast_val):
    """Normalize FilterAST for deterministic semantic fingerprinting.
    
    Incidental metadata (such as dynamically generated expression_id UUIDs,
    node_id, source_turn strings, or human-readable descriptions) are stripped
    so that semantically identical FilterAST expressions produce identical
    fingerprints without triggering unnecessary cache invalidation.
    """
    if hasattr(ast_val, "model_dump") and callable(ast_val.model_dump):
        ast_dict = ast_val.model_dump(mode="json")
    elif hasattr(ast_val, "to_dict") and callable(ast_val.to_dict):
        ast_dict = ast_val.to_dict()
    elif isinstance(ast_val, dict):
        ast_dict = ast_val
    else:
        return ast_val

    def _strip_incidental(obj):
        if isinstance(obj, dict):
            return {
                k: _strip_incidental(v)
                for k, v in obj.items()
                if k not in {"expression_id", "node_id", "source_turn", "description"}
            }
        elif isinstance(obj, (list, tuple)):
            return [_strip_incidental(x) for x in obj]
        return obj

    return _strip_incidental(ast_dict)


def fingerprint(state):
    fields = {k: state[k] for k in SEARCH_FIELDS if k in state and state[k] is not None}
    if "filter_ast" in fields:
        fields["filter_ast"] = _normalize_ast_for_fingerprint(fields["filter_ast"])
    if "requirements" in fields:
        # Soft advice is ranking context, not a reason to invalidate a batch.
        reqs = fields["requirements"]
        if isinstance(reqs, dict):
            fields["requirements"] = reqs
        elif isinstance(reqs, list):
            fields["requirements"] = [
                r for r in reqs
                if not isinstance(r, dict) or r.get("strength", "hard") == "hard"
            ]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


class ShoppingStateStore:
    """Mixin using the manager's transactional connection boundary."""

    def migrate_shopping_state(self, conn):
        if self.dialect == "postgresql":
            conn.execute("SELECT pg_advisory_xact_lock(84976123)")
        for ddl in (
            "CREATE TABLE IF NOT EXISTS shopping_schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)",
            """CREATE TABLE IF NOT EXISTS intent_state (
                intent_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, state_version INTEGER NOT NULL,
                query_version INTEGER NOT NULL, search_fingerprint TEXT NOT NULL,
                state_json TEXT NOT NULL, updated_at REAL NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS display_batches (
                batch_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, intent_id TEXT NOT NULL,
                query_version INTEGER NOT NULL, items_json TEXT NOT NULL, source TEXT NOT NULL,
                screen_revision INTEGER, status TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS turn_decisions (
                decision_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, intent_id TEXT,
                decision_json TEXT NOT NULL, outcome_json TEXT, created_at REAL NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS shopping_evidence (
                fact_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, intent_id TEXT NOT NULL,
                fact_json TEXT NOT NULL, observed_at REAL NOT NULL, expires_at REAL)""",
            """CREATE TABLE IF NOT EXISTS command_outbox (
                command_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, intent_id TEXT,
                decision_id TEXT NOT NULL, payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL,
                status TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)""",
            "CREATE INDEX IF NOT EXISTS display_batch_scope ON display_batches(session_id, intent_id, query_version)",
        ):
            conn.execute(ddl)
        conn.execute("INSERT INTO shopping_schema_migrations(version, applied_at) VALUES (1, ?) ON CONFLICT(version) DO NOTHING", (time.time(),))

    def restore_intent_state(self, session_id, intent_id):
        with self._get_connection() as conn:
            row = conn.execute("SELECT state_json FROM intent_state WHERE session_id = ? AND intent_id = ?",
                               (session_id, intent_id)).fetchone()
            return json.loads(row["state_json"]) if row else None

    def commit_intent_state(self, session_id, intent_id, state, expected_version=None,
                            decision=None, displayed_items=None, source="catalog", screen_revision=None,
                            ttl_seconds=900.0, outbox=None):
        """Atomic state/version/batch/decision/outbox update; no network work.

        New searches invalidate old active caches only when their normalized
        search fingerprint changes. UI records without listing IDs stay in the
        display batch; snapshot IDs are never substituted for eBay item IDs.
        """
        now = time.time()
        updated = deepcopy(state)
        if outbox and not decision:
            raise ValueError("A transactional outbox entry requires its decision")
        with self._get_connection() as conn:
            if self.dialect == "sqlite":
                conn.execute("BEGIN IMMEDIATE")
            owner_sql = "SELECT session_id, status, blueprint_task_id FROM shopping_intents WHERE intent_id = ?"
            if self.dialect == "postgresql":
                owner_sql += " FOR UPDATE"
            owner = conn.execute(owner_sql, (intent_id,)).fetchone()
            if not owner or owner["session_id"] != session_id or owner["status"] not in {"INTERVIEWING", "SEARCH_READY", "ACTIVE"}:
                raise StateConflict("Intent is not active in this session")
            task_id = owner.get("blueprint_task_id")
            if task_id:
                from backend.conversation.task_integrity import validate_task_identity
                task = conn.execute("SELECT * FROM shopping_tasks WHERE id = ?", (task_id,)).fetchone()
                if not task or task["status"] != "ACTIVE":
                    raise StateConflict("Shopping task is no longer active")
                validate_task_identity(task, updated)
                updated["current_task_id"] = task_id
            row = conn.execute("SELECT * FROM intent_state WHERE intent_id = ? AND session_id = ?", (intent_id, session_id)).fetchone()
            old_version = row["state_version"] if row else 0
            if expected_version is not None and expected_version != old_version:
                raise StateConflict("Intent state changed while this turn was executing")
            search_hash = fingerprint(updated)
            changed = bool(row and search_hash != row["search_fingerprint"])
            query_version = (row["query_version"] if row else 1) + int(changed)
            updated.update(intent_id=intent_id, state_version=old_version + 1, query_version=query_version)
            if changed:
                conn.execute("UPDATE display_batches SET status = 'SUPERSEDED' WHERE intent_id = ? AND status = 'ACTIVE'", (intent_id,))
                conn.execute("UPDATE intent_catalog_cache SET status = 'INVALIDATED', invalidated_reason = 'QUERY_MODIFIED' WHERE intent_id = ? AND status = 'ACTIVE'", (intent_id,))
                for key in ("display_batch_id", "active_selected_item", "selected_item_id", "active_selected_item_id", "selected_item_details"):
                    updated.pop(key, None)
                updated["is_item_screen_open"] = False
                if displayed_items is None:
                    updated.update(items=[], candidates=[], screen_items=[])
            def _json_default(obj):
                if hasattr(obj, "to_dict") and callable(obj.to_dict):
                    return obj.to_dict()
                if hasattr(obj, "model_dump") and callable(obj.model_dump):
                    return obj.model_dump(mode="json")
                from dataclasses import asdict, is_dataclass

                if is_dataclass(obj) and not isinstance(obj, type):
                    return asdict(obj)
                return str(obj)

            if displayed_items is not None:
                batch_id = "batch-" + uuid.uuid4().hex
                items = deepcopy(displayed_items)
                for index, item in enumerate(items, 1):
                    item["position"] = index
                    item["index"] = index
                    item["snapshot_id"] = f"{batch_id}:{index}"
                conn.execute("UPDATE display_batches SET status = 'SUPERSEDED' WHERE intent_id = ? AND status = 'ACTIVE'", (intent_id,))
                conn.execute("""INSERT INTO display_batches
                    (batch_id, session_id, intent_id, query_version, items_json, source, screen_revision, status, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)""",
                    (batch_id, session_id, intent_id, query_version, json.dumps(items, default=_json_default), source, screen_revision, now, now + ttl_seconds))
                updated.update(display_batch_id=batch_id, items=items, candidates=items)
                updated["screen_items"] = items if source == "device" else []
            # Canonical requirements and legacy projection commit or roll back together.
            sync = getattr(self, "_sync_blueprint_task_from_state", None)
            if sync is not None and task_id:
                with self.memory_store.transaction(connection=conn):
                    sync(session_id, intent_id, updated, displayed_items)
                    canonical = self.memory_store.get_task_state(task_id)
                    updated["known_preferences"] = dict(canonical["requirements"])
            state_json = json.dumps(updated, default=_json_default)
            # Compact copy for legacy mirror columns so heavy blobs aren't duplicated 3-4x per turn
            _compact_omit = {"items", "candidates", "displayed_items", "screen_items", "llm_context", "catalog_intelligence", "taxonomy_aspects", "discovery_report"}
            compact_state_json = json.dumps({k: v for k, v in updated.items() if k not in _compact_omit}, default=_json_default)
            if row:
                cur = conn.execute("""UPDATE intent_state SET state_version = ?, query_version = ?,
                    search_fingerprint = ?, state_json = ?, updated_at = ? WHERE intent_id = ? AND state_version = ?""",
                    (old_version + 1, query_version, search_hash, state_json, now, intent_id, old_version))
                if cur.rowcount != 1:
                    raise StateConflict("Concurrent intent update")
            else:
                conn.execute("INSERT INTO intent_state VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (intent_id, session_id, 1, query_version, search_hash, state_json, now))
            conn.execute("""UPDATE shopping_intents SET explicit_constraints = ?, target_query = ?, category_id = ?,
                category_taxonomy = ?, cached_catalog = ?, pending_slot = ?, use_case = ?, state_version = ?, query_version = ?, updated_at = ?
                WHERE intent_id = ? AND session_id = ?""",
                (compact_state_json, updated.get("search_query", ""), updated.get("category_id"),
                 json.dumps(updated.get("discovery_report") or {}, default=_json_default),
                 json.dumps(updated.get("items") or [], default=_json_default),
                 json.dumps(updated.get("pending_slot"), default=_json_default) if updated.get("pending_slot") else None,
                 updated.get("use_case"), old_version + 1, query_version, now, intent_id, session_id))
            conn.execute("""INSERT INTO shopping_sessions(session_id, active_intent_id, current_state, state_version, updated_at)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET active_intent_id=excluded.active_intent_id,
                current_state=excluded.current_state, state_version=excluded.state_version, updated_at=excluded.updated_at""",
                (session_id, intent_id, compact_state_json, old_version + 1, now))
            if decision:
                conn.execute("""INSERT INTO turn_decisions(decision_id, session_id, intent_id, decision_json, created_at)
                    VALUES (?, ?, ?, ?, ?) ON CONFLICT(decision_id) DO UPDATE SET decision_json=excluded.decision_json""",
                    (decision["decision_id"], session_id, intent_id, json.dumps(decision), now))
            if outbox:
                payload = json.dumps(outbox["payload"], sort_keys=True)
                payload_hash = hashlib.sha256(payload.encode()).hexdigest()
                existing = conn.execute("SELECT payload_hash FROM command_outbox WHERE command_id=?", (outbox["command_id"],)).fetchone()
                if existing and existing["payload_hash"] != payload_hash:
                    raise StateConflict("Command ID cannot be reused with a different payload")
                conn.execute("""INSERT INTO command_outbox VALUES (?, ?, ?, ?, ?, ?, 'CREATED', ?, ?)
                    ON CONFLICT(command_id) DO NOTHING""", (outbox["command_id"], session_id, intent_id,
                    decision["decision_id"], payload, payload_hash, now, now))
        return updated

    def get_display_batch(self, session_id, intent_id, batch_id=None):
        with self._get_connection() as conn:
            sql = """SELECT b.* FROM display_batches b JOIN intent_state s ON b.intent_id=s.intent_id
                     WHERE b.session_id = ? AND b.intent_id = ? AND b.status='ACTIVE'
                     AND b.expires_at > ? AND b.query_version=s.query_version"""
            params = [session_id, intent_id, time.time()]
            if batch_id:
                sql += " AND b.batch_id = ?"
                params.append(batch_id)
            row = conn.execute(sql + " ORDER BY b.created_at DESC LIMIT 1", params).fetchone()
            if not row:
                return None
            result = dict(row)
            result["items"] = json.loads(result.pop("items_json"))
            return result

    def record_decision_outcome(self, session_id, decision, result):
        safe_outcome = {key: result.get(key) for key in ("action", "status", "speech_response", "display_batch_id")}
        with self._get_connection() as conn:
            conn.execute("""INSERT INTO turn_decisions(decision_id, session_id, intent_id, decision_json, outcome_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(decision_id) DO UPDATE SET outcome_json=excluded.outcome_json""",
                (decision["decision_id"], session_id, result.get("constraints", {}).get("intent_id"),
                 json.dumps(decision), json.dumps(safe_outcome), time.time()))

    def stable_device_session(self, device_id, connection_id):
        with self._get_connection() as conn:
            row = conn.execute("SELECT session_id FROM shopping_sessions WHERE device_id = ? ORDER BY updated_at DESC LIMIT 1", (device_id,)).fetchone()
        session_id = row["session_id"] if row else "session-" + uuid.uuid4().hex
        self.bind_connection(connection_id, session_id, device_id=device_id)
        return session_id

    def close_shopping_intent(self, session_id, intent_id):
        with self._get_connection() as conn:
            conn.execute("UPDATE shopping_intents SET status='COMPLETED', updated_at=? WHERE session_id=? AND intent_id=?", (time.time(), session_id, intent_id))
            conn.execute("UPDATE display_batches SET status='CLOSED' WHERE session_id=? AND intent_id=?", (session_id, intent_id))
            conn.execute("UPDATE shopping_sessions SET active_intent_id=NULL, current_state='{}', updated_at=? WHERE session_id=? AND active_intent_id=?", (time.time(), session_id, intent_id))
        task_lookup = getattr(self, "_blueprint_task_id_for_intent", None)
        if task_lookup is not None:
            try:
                task_id = task_lookup(intent_id)
                if task_id:
                    self.memory_store.complete_task(task_id)
            except Exception:
                pass

    def find_intent_reference(self, session_id, reference):
        target = str(reference).strip().casefold()
        with self._get_connection() as conn:
            rows = conn.execute("SELECT intent_id, product_category, target_query FROM shopping_intents WHERE session_id=? AND status IN ('ACTIVE','INTERVIEWING','SEARCH_READY','SUSPENDED')", (session_id,)).fetchall()
        exact = [row for row in rows if target in {str(row['intent_id']).casefold(), str(row['product_category']).casefold(), str(row['target_query']).casefold()}]
        matches = exact or [row for row in rows if target and (target in str(row['product_category']).casefold() or target in str(row['target_query']).casefold())]
        return matches[0]['intent_id'] if len(matches) == 1 else None
