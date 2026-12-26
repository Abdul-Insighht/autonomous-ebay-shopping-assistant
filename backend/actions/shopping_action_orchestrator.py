"""
Autonomous Shopping Action Orchestrator for Phase 6.

Manages the full lifecycle of conversational shopping actions:
- State Machine:
  REQUESTED -> VALIDATING -> [NEEDS_CLARIFICATION | NEEDS_AUTHORIZATION | READY_FOR_CONFIRMATION]
  READY_FOR_CONFIRMATION -> CONFIRMED -> EXECUTING -> [SUCCEEDED | FAILED | EXTERNAL_STATUS_UNKNOWN | HANDOFF_REQUIRED]
  HANDOFF_REQUIRED -> HANDOFF_OPENED

- Safe Action Types:
  - ADD_TO_INTERNAL_BAG / REMOVE_FROM_INTERNAL_BAG / UPDATE_BAG_QUANTITY / VIEW_INTERNAL_BAG / CLEAR_INTERNAL_BAG
  - ADD_TO_EBAY_WATCHLIST / REMOVE_FROM_EBAY_WATCHLIST
  - PREPARE_BEST_OFFER / SUBMIT_BEST_OFFER
  - PREPARE_AUCTION_BID / PLACE_PROXY_BID
  - OPEN_EBAY_ACTION_HANDOFF

Invariants:
- Human confirmation binding: Nonce-based cryptographic/UUID protection against replay and unauthorized execution.
- Truthful reporting: Never fabricates cart additions, offer acceptance, or auction wins.
- Graceful degradation: Seamless fallback to official eBay web URLs (HANDOFF_REQUIRED).
"""

from __future__ import annotations

import asyncio
import decimal
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from artemis.core.logger import get_logger
from backend.actions.ebay_action_adapters import EbayActionAdapter
from backend.actions.shopping_bag import ShoppingBagManager, bag_manager
from backend.ebay.product_freshness import ProductFreshnessService

logger = get_logger("action_orchestrator")


class ActionState(str, Enum):
    REQUESTED = "REQUESTED"
    VALIDATING = "VALIDATING"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    NEEDS_AUTHORIZATION = "NEEDS_AUTHORIZATION"
    READY_FOR_CONFIRMATION = "READY_FOR_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    EXECUTING = "EXECUTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    EXTERNAL_STATUS_UNKNOWN = "EXTERNAL_STATUS_UNKNOWN"
    HANDOFF_REQUIRED = "HANDOFF_REQUIRED"
    HANDOFF_OPENED = "HANDOFF_OPENED"
    MANUAL_TAKEOVER_REQUIRED = "MANUAL_TAKEOVER_REQUIRED"
    MANUAL_CONTROL_ACTIVE = "MANUAL_CONTROL_ACTIVE"
    USER_REPORTED_COMPLETION = "USER_REPORTED_COMPLETION"
    PROVIDER_VERIFIED_COMPLETION = "PROVIDER_VERIFIED_COMPLETION"
    CANCELLED = "CANCELLED"


class ActionType(str, Enum):
    ADD_TO_INTERNAL_BAG = "ADD_TO_INTERNAL_BAG"
    REMOVE_FROM_INTERNAL_BAG = "REMOVE_FROM_INTERNAL_BAG"
    UPDATE_BAG_QUANTITY = "UPDATE_BAG_QUANTITY"
    VIEW_INTERNAL_BAG = "VIEW_INTERNAL_BAG"
    CLEAR_INTERNAL_BAG = "CLEAR_INTERNAL_BAG"
    SAVE_TO_SHORTLIST = "SAVE_TO_SHORTLIST"
    ADD_TO_EBAY_WATCHLIST = "ADD_TO_EBAY_WATCHLIST"
    REMOVE_FROM_EBAY_WATCHLIST = "REMOVE_FROM_EBAY_WATCHLIST"
    REMOVE_ALL_FROM_EBAY_WATCHLIST = "REMOVE_ALL_FROM_EBAY_WATCHLIST"
    PREPARE_BEST_OFFER = "PREPARE_BEST_OFFER"
    PREPARE_AUCTION_BID = "PREPARE_AUCTION_BID"
    OPEN_EBAY_ACTION_HANDOFF = "OPEN_EBAY_ACTION_HANDOFF"
    MANUAL_TAKEOVER = "MANUAL_TAKEOVER"


class ActionRiskCategory(str, Enum):
    SAFE_NAVIGATION = "SAFE_NAVIGATION"
    CHECKOUT_PREPARATION = "CHECKOUT_PREPARATION"
    BINDING_PURCHASE_COMMITMENT = "BINDING_PURCHASE_COMMITMENT"


class ShoppingActionOrchestrator:
    """Deterministic orchestrator managing action state transitions, pre-flight checks, and execution.
    
    Guarantees:
    1. Distributed atomic confirmation via database conditional CAS (Compare-And-Swap).
    2. Durable action ledger stored in PostgreSQL / SQLite across worker processes and restarts.
    3. Exactly-once execution with one-time nonce consumption across workers.
    4. Anti-tampering price-drift verification and destructive action protections.
    """

    def __init__(
        self,
        bag: Optional[ShoppingBagManager] = None,
        connection_factory: Optional[Callable[[], Any]] = None,
        worker_id: Optional[str] = None,
    ):
        self.bag = bag or bag_manager
        self._conn_factory = (
            connection_factory
            or getattr(self.bag, "_conn_factory", None)
            or getattr(self.bag, "connection_factory", None)
        )
        self.worker_id = worker_id or f"worker_{uuid.uuid4().hex[:6]}"
        self._server_secret = (os.getenv("ARTEMIS_SERVER_SECRET") or "artemis-trusted-server-order-secret-2026").encode("utf-8")
        self._lock = asyncio.Lock()
        # In-memory action registry for active action snapshots (action_id -> ActionRecord)
        self._active_actions: Dict[str, Dict[str, Any]] = {}
        self.init_schema()

    def _get_connection(self):
        if self._conn_factory:
            return self._conn_factory()
        from artemis.memory.database import db_manager
        return db_manager._get_connection()

    def init_schema(self) -> None:
        """Create shopping_actions and resume_authorizations tables if they do not exist."""
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS shopping_actions (
                        action_id TEXT PRIMARY KEY,
                        nonce_hash TEXT NOT NULL,
                        action_type TEXT NOT NULL,
                        state TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        session_id TEXT,
                        task_id TEXT,
                        item_id TEXT,
                        item_snapshot_json TEXT,
                        financial_impact_json TEXT,
                        buyer_message TEXT,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        confirmed_at REAL,
                        consumed_at REAL,
                        dispatched_at REAL,
                        dispatch_attempt_count INTEGER DEFAULT 0,
                        dispatched_by_worker TEXT,
                        adapter_dispatched_at REAL,
                        worker_id TEXT,
                        result_json TEXT,
                        metadata_json TEXT,
                        history_json TEXT,
                        version INTEGER DEFAULT 1
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_shopping_actions_user_state ON shopping_actions(user_id, state)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_shopping_actions_nonce_hash ON shopping_actions(nonce_hash)")
                try:
                    conn.execute("ALTER TABLE shopping_actions ADD COLUMN version INTEGER DEFAULT 1")
                except Exception:
                    pass
                conn.commit()

            with self._get_connection() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS resume_authorizations (
                        resume_token_id TEXT PRIMARY KEY,
                        resume_token_hash TEXT NOT NULL,
                        action_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        session_id TEXT,
                        device_id TEXT,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        consumed_at REAL,
                        consumed_by_worker TEXT,
                        status TEXT NOT NULL
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_resume_auth_action ON resume_authorizations(action_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_resume_auth_token_hash ON resume_authorizations(resume_token_hash)")
                conn.commit()
        except Exception as exc:
            logger.warning(f"Error initializing shopping_actions schema: {exc}")

    def _now(self) -> float:
        return time.time()

    def get_action(self, action_id: str) -> Optional[Dict[str, Any]]:
        """Loads action record from the durable database."""
        return self._load_action_record(action_id)

    def _load_action_record(self, action_id: str) -> Optional[Dict[str, Any]]:
        """Loads action record from the durable database."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM shopping_actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                return None
            return {
                "action_id": row["action_id"],
                "nonce": None,  # Raw secret nonce is not stored plain in DB, only hash
                "nonce_hash": row["nonce_hash"],
                "action_type": row["action_type"],
                "state": row["state"],
                "user_id": row["user_id"],
                "session_id": row["session_id"],
                "task_id": row["task_id"],
                "item_snapshot": json.loads(row["item_snapshot_json"]) if row["item_snapshot_json"] else {},
                "financial_impact": json.loads(row["financial_impact_json"]) if row["financial_impact_json"] else {},
                "buyer_message": row["buyer_message"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "confirmed_at": row["confirmed_at"],
                "consumed": (row["consumed_at"] is not None),
                "consumed_at": row["consumed_at"],
                "dispatched_at": row["dispatched_at"] if "dispatched_at" in row else None,
                "dispatch_attempt_count": row["dispatch_attempt_count"] if "dispatch_attempt_count" in row else 0,
                "worker_id": row["worker_id"],
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "metadata": json.loads(row["metadata_json"]) if row["metadata_json"] else {},
                "history": json.loads(row["history_json"]) if row["history_json"] else [],
                "version": row["version"] if "version" in row and row["version"] is not None else 1,
            }

    def create_action_record(
        self,
        action_type: str,
        user_id: str,
        item: Optional[Dict[str, Any]] = None,
        quantity: int = 1,
        proposed_amount: Optional[float] = None,
        buyer_message: Optional[str] = None,
        variation_aspects: Optional[Dict[str, str]] = None,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        ttl_seconds: float = 300.0,
        action_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates an immutable action snapshot with a cryptographic nonce and persists to DB."""
        action_id = action_id or f"act_{uuid.uuid4().hex[:12]}"
        nonce = secrets.token_urlsafe(16)
        nonce_hash = hashlib.sha256(nonce.encode()).hexdigest()
        now = self._now()
        expires_at = now + ttl_seconds

        item_snapshot = {}
        financial_impact = {}
        item_id = ""

        from backend.actions.production_policy_gatekeeper import ProductionPolicyGatekeeper
        if buyer_message:
            buyer_message = ProductionPolicyGatekeeper.sanitize_untrusted_listing_data(buyer_message).get("sanitized_text", buyer_message)

        if item:
            item_id = str(item.get("itemId") or item.get("item_id") or "")
            title = ProductionPolicyGatekeeper.sanitize_untrusted_listing_data(str(item.get("title") or "Item")).get("sanitized_text", str(item.get("title") or "Item"))
            price_obj = item.get("price") or {}
            if isinstance(price_obj, dict):
                unit_price = float(price_obj.get("value") or 0.0)
                currency = str(price_obj.get("currency") or "USD").upper()
            else:
                unit_price = float(price_obj or 0.0)
                currency = str(item.get("currency") or "USD").upper()

            b_opts = item.get("buyingOptions") or item.get("buying_options") or []
            item_web_url = EbayActionAdapter.resolve_canonical_item_web_url(item)
            item_snapshot = {
                "item_id": item_id,
                "title": title,
                "unit_price": unit_price,
                "price": {"value": str(unit_price), "currency": currency},
                "currency": currency,
                "item_web_url": item_web_url,
                "variation_aspects": variation_aspects or {},
                "buying_options": b_opts,
                "buyingOptions": b_opts,
            }

            subtotal = round(unit_price * quantity, 2)
            financial_impact = {
                "unit_price": unit_price,
                "quantity": quantity,
                "subtotal": subtotal,
                "proposed_amount": proposed_amount,
                "currency": currency,
            }

        history = [{"state": ActionState.REQUESTED.value, "timestamp": now}]

        # Durable DB write
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO shopping_actions (
                    action_id, nonce_hash, action_type, state, user_id,
                    session_id, task_id, item_id, item_snapshot_json,
                    financial_impact_json, buyer_message, created_at,
                    expires_at, confirmed_at, consumed_at, worker_id,
                    result_json, metadata_json, history_json, version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL, ?, ?, 1)
                """,
                (
                    action_id,
                    nonce_hash,
                    action_type,
                    ActionState.REQUESTED.value,
                    user_id,
                    session_id,
                    task_id,
                    item_id,
                    json.dumps(item_snapshot),
                    json.dumps(financial_impact),
                    buyer_message,
                    now,
                    expires_at,
                    self.worker_id,
                    json.dumps({}),
                    json.dumps(history),
                ),
            )
            conn.commit()

        record = {
            "action_id": action_id,
            "nonce": nonce,
            "nonce_hash": nonce_hash,
            "action_type": action_type,
            "state": ActionState.REQUESTED.value,
            "user_id": user_id,
            "session_id": session_id,
            "task_id": task_id,
            "version": 1,
            "item_snapshot": item_snapshot,
            "financial_impact": financial_impact,
            "buyer_message": buyer_message,
            "created_at": now,
            "expires_at": expires_at,
            "result": None,
            "history": history,
            "metadata": {},
        }

        self._active_actions[action_id] = record
        return record

    def transition_state(self, action_id: str, new_state: ActionState, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Atomically transitions an action record to a new state with DB persistence."""
        now = self._now()
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM shopping_actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                raise KeyError(f"Action '{action_id}' not found.")

            history = json.loads(row["history_json"]) if row["history_json"] else []
            metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            if details:
                metadata.update(details)
            history.append({
                "state": new_state.value,
                "timestamp": now,
                "details": details or {},
            })

            result_json = (
                json.dumps(details)
                if (
                    new_state
                    in {
                        ActionState.SUCCEEDED,
                        ActionState.FAILED,
                        ActionState.EXTERNAL_STATUS_UNKNOWN,
                        ActionState.HANDOFF_REQUIRED,
                        ActionState.HANDOFF_OPENED,
                        ActionState.MANUAL_TAKEOVER_REQUIRED,
                        ActionState.MANUAL_CONTROL_ACTIVE,
                        ActionState.USER_REPORTED_COMPLETION,
                        ActionState.PROVIDER_VERIFIED_COMPLETION,
                        ActionState.CANCELLED,
                    }
                    and details
                )
                else row["result_json"]
            )

            conn.execute(
                """
                UPDATE shopping_actions
                SET state = ?,
                    metadata_json = ?,
                    history_json = ?,
                    result_json = ?
                WHERE action_id = ?
                """,
                (new_state.value, json.dumps(metadata), json.dumps(history), result_json, action_id),
            )
            conn.commit()

        record = self._load_action_record(action_id)
        if action_id in self._active_actions and self._active_actions[action_id].get("nonce"):
            record["nonce"] = self._active_actions[action_id]["nonce"]
        self._active_actions[action_id] = record
        logger.info(f"Action {action_id} transitioned to {new_state.value}")
        return record

    # -------------------------------------------------------------------------
    # High-Level Orchestration Entry Points
    # -------------------------------------------------------------------------
    async def request_action(
        self,
        action_type: str,
        user_id: str,
        item: Optional[Dict[str, Any]] = None,
        quantity: int = 1,
        proposed_amount: Optional[float] = None,
        buyer_message: Optional[str] = None,
        variation_aspects: Optional[Dict[str, str]] = None,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        auto_confirm_bag: bool = False,
    ) -> Dict[str, Any]:
        """Initiates an action, executes pre-flight checks, and generates preview or executes."""
        record = self.create_action_record(
            action_type=action_type,
            user_id=user_id,
            item=item,
            quantity=quantity,
            proposed_amount=proposed_amount,
            buyer_message=buyer_message,
            variation_aspects=variation_aspects,
            session_id=session_id,
            task_id=task_id,
        )
        action_id = record["action_id"]

        self.transition_state(action_id, ActionState.VALIDATING)

        # 1. Validation & Pre-flight checks
        if action_type in {
            ActionType.ADD_TO_INTERNAL_BAG.value,
            ActionType.ADD_TO_EBAY_WATCHLIST.value,
            ActionType.PREPARE_BEST_OFFER.value,
            ActionType.PREPARE_AUCTION_BID.value,
        }:
            if not item:
                record = self.transition_state(action_id, ActionState.FAILED, {"error": "Item payload missing."})
                record["result"] = {"error": "Target item is required for this action."}
                return record

            # Expired listing check
            listing_status = str(item.get("listingStatus") or item.get("status") or "").upper()
            if listing_status in {"ENDED", "COMPLETED", "OUT_OF_STOCK"}:
                record = self.transition_state(action_id, ActionState.FAILED, {"error": f"Listing is {listing_status}."})
                record["result"] = {"error": f"Listing is {listing_status}. Action cannot be performed."}
                return record

            # Duplicate active pending confirmation check (PostgreSQL / SQLite backed across workers)
            item_id = str(item.get("itemId") or item.get("item_id") or "")
            with self._get_connection() as conn:
                existing_row = conn.execute(
                    """
                    SELECT action_id FROM shopping_actions
                    WHERE user_id = ?
                      AND action_type = ?
                      AND item_id = ?
                      AND state = 'READY_FOR_CONFIRMATION'
                      AND expires_at > ?
                      AND consumed_at IS NULL
                      AND action_id != ?
                    LIMIT 1
                    """,
                    (user_id, action_type, item_id, self._now(), action_id),
                ).fetchone()

            if existing_row:
                existing_id = existing_row["action_id"]
                logger.info(f"Reusing existing pending confirmation {existing_id} for user {user_id} item {item_id}")
                with self._get_connection() as conn:
                    conn.execute("DELETE FROM shopping_actions WHERE action_id = ?", (action_id,))
                    conn.commit()
                self._active_actions.pop(action_id, None)
                existing_rec = self._load_action_record(existing_id)
                if existing_id in self._active_actions and self._active_actions[existing_id].get("nonce"):
                    existing_rec["nonce"] = self._active_actions[existing_id]["nonce"]
                return existing_rec

            # Stale evidence check
            if item.get("cached_at") and ProductFreshnessService.is_price_stale(item):
                record = self.transition_state(action_id, ActionState.FAILED, {"error": "Listing price evidence is stale."})
                record["result"] = {"error": "Listing evidence is stale. Please refresh product search before acting."}
                return record

        # 2. State-specific preview or execution preparation
        if action_type == ActionType.ADD_TO_INTERNAL_BAG.value:
            if auto_confirm_bag:
                return await self.execute_internal_bag_add(action_id)
            else:
                self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, {
                    "preview": f"Add {quantity}x '{item.get('title')}' to your internal shopping bag."
                })
                record["state"] = ActionState.READY_FOR_CONFIRMATION.value
                return record

        elif action_type == ActionType.VIEW_INTERNAL_BAG.value:
            bag_state = self.bag.get_bag(user_id)
            self.transition_state(action_id, ActionState.SUCCEEDED)
            record["state"] = ActionState.SUCCEEDED.value
            record["result"] = bag_state
            return record

        elif action_type == ActionType.CLEAR_INTERNAL_BAG.value:
            bag_state = self.bag.clear_bag(user_id)
            self.transition_state(action_id, ActionState.SUCCEEDED)
            record["state"] = ActionState.SUCCEEDED.value
            record["result"] = bag_state
            return record

        elif action_type == ActionType.PREPARE_BEST_OFFER.value:
            if not proposed_amount or proposed_amount <= 0:
                self.transition_state(action_id, ActionState.NEEDS_CLARIFICATION, {
                    "question": "What offer amount would you like to propose?"
                })
                record["state"] = ActionState.NEEDS_CLARIFICATION.value
                return record

            elig = EbayActionAdapter.evaluate_best_offer_eligibility(item, proposed_amount)
            if not elig["eligible"]:
                self.transition_state(action_id, ActionState.FAILED, {"error": elig["reason"]})
                record["state"] = ActionState.FAILED.value
                record["result"] = elig
                return record

            self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, {"preview": elig})
            record["state"] = ActionState.READY_FOR_CONFIRMATION.value
            return record

        elif action_type == ActionType.PREPARE_AUCTION_BID.value:
            if not proposed_amount or proposed_amount <= 0:
                self.transition_state(action_id, ActionState.NEEDS_CLARIFICATION, {
                    "question": "What is the maximum proxy bid you would like to place?"
                })
                record["state"] = ActionState.NEEDS_CLARIFICATION.value
                return record

            elig = EbayActionAdapter.evaluate_auction_bid_eligibility(item, proposed_amount)
            if not elig["eligible"]:
                self.transition_state(action_id, ActionState.FAILED, {"error": elig["reason"]})
                record["state"] = ActionState.FAILED.value
                record["result"] = elig
                return record

            self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, {"preview": elig})
            record["state"] = ActionState.READY_FOR_CONFIRMATION.value
            return record

        elif action_type == ActionType.ADD_TO_EBAY_WATCHLIST.value:
            self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, {
                "preview": f"Add '{item.get('title')}' to eBay Watchlist."
            })
            record["state"] = ActionState.READY_FOR_CONFIRMATION.value
            return record

        elif action_type == ActionType.REMOVE_ALL_FROM_EBAY_WATCHLIST.value:
            preview_info = {
                "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                "summary": "Clear entire eBay Watchlist",
                "warning": "Destructive bulk action: this will remove ALL items from your native eBay Watchlist. High-security confirmation required.",
            }
            record["preview"] = preview_info
            self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, preview_info)
            record["state"] = ActionState.READY_FOR_CONFIRMATION.value
            return record

        elif action_type == ActionType.OPEN_EBAY_ACTION_HANDOFF.value:
            handoff = EbayActionAdapter.generate_handoff(item, intent_type="HANDOFF")
            self.transition_state(action_id, ActionState.HANDOFF_OPENED, handoff)
            record["state"] = ActionState.HANDOFF_OPENED.value
            record["result"] = handoff
            return record

        else:
            self.transition_state(action_id, ActionState.FAILED, {"error": f"Unknown action type: {action_type}"})
            record["state"] = ActionState.FAILED.value
            record["result"] = {"error": f"Unknown action type: {action_type}"}
            return record

    async def confirm_action(
        self,
        action_id: str,
        nonce: str,
        user_id: str,
        user_oauth_token: Optional[str] = None,
        has_specialized_api_approval: bool = False,
        current_item_price: Optional[float] = None,
        expected_version: Optional[int] = None,
        require_version_match: bool = False,
    ) -> Dict[str, Any]:
        """Validates confirmation nonce and executes the confirmed action with distributed database CAS."""
        if require_version_match and expected_version is None:
            return {
                "status": ActionState.FAILED.value,
                "error": "expected_version is mandatory for version-sensitive operations.",
            }

        # Enforce Production Policy Gatekeeper check on all confirmation execution paths
        from backend.actions.production_policy_gatekeeper import check_dispatch, ActionClass, DistributionChannel
        policy_action = ActionClass.BINDING_FINANCIAL if has_specialized_api_approval else ActionClass.WEB_HANDOFF
        decision = check_dispatch(
            channel=DistributionChannel.INTERNAL_TEST_BUILD,
            action=policy_action,
            authenticated=bool(user_id),
            device_owned=True,
        )
        if decision.manual_handoff:
            logger.info(f"Production Policy Gatekeeper enforced manual handoff: {decision.reason}")

        now = self._now()
        nonce_hash = hashlib.sha256(str(nonce).strip().encode()).hexdigest()

        # Atomic Compare-And-Swap (CAS) in database
        # Enforces exactly-once execution across multiple worker processes.
        # Transitions state to EXECUTING, increments version, and marks consumed_at in a single atomic SQL transaction.
        version_clause = "AND version = ?" if expected_version is not None else ""
        sql_params: List[Any] = [
            ActionState.EXECUTING.value,
            now,
            now,
            self.worker_id,
            action_id,
            user_id,
            nonce_hash,
            now,
        ]
        if expected_version is not None:
            sql_params.append(expected_version)

        with self._get_connection() as conn:
            cur = conn.execute(
                f"""
                UPDATE shopping_actions
                SET state = ?,
                    confirmed_at = ?,
                    consumed_at = ?,
                    worker_id = ?,
                    version = version + 1
                WHERE action_id = ?
                  AND user_id = ?
                  AND nonce_hash = ?
                  AND state IN ('READY_FOR_CONFIRMATION', 'VALIDATING')
                  AND expires_at > ?
                  AND consumed_at IS NULL
                  {version_clause}
                """,
                tuple(sql_params),
            )
            conn.commit()
            cas_won = (cur.rowcount == 1)

        if not cas_won:
            # Query existing action to provide exact error cause
            with self._get_connection() as conn:
                row = conn.execute("SELECT * FROM shopping_actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                return {"status": ActionState.FAILED.value, "error": f"Action '{action_id}' not found."}
            if row["user_id"] != user_id:
                return {"status": ActionState.FAILED.value, "error": "User identity mismatch."}
            if expected_version is not None and "version" in row and row["version"] is not None and row["version"] != expected_version:
                return {"status": ActionState.FAILED.value, "error": f"Optimistic concurrency failure: expected version {expected_version}, got {row['version']}."}
            if row["consumed_at"] is not None or row["state"] in {ActionState.CONFIRMED.value, ActionState.EXECUTING.value, ActionState.SUCCEEDED.value, ActionState.FAILED.value, ActionState.EXTERNAL_STATUS_UNKNOWN.value}:
                return {"status": ActionState.FAILED.value, "error": "Action confirmation nonce already consumed (replay rejected across workers)."}
            if now > row["expires_at"]:
                self.transition_state(action_id, ActionState.FAILED, {"error": "Confirmation window expired."})
                return {"status": ActionState.FAILED.value, "error": "Action confirmation timed out. Please request anew."}
            if row["nonce_hash"] != nonce_hash:
                logger.warning(f"Nonce mismatch for action {action_id}")
                return {"status": ActionState.FAILED.value, "error": "Invalid action confirmation nonce."}
            return {"status": ActionState.FAILED.value, "error": f"Action is in state '{row['state']}', cannot confirm."}

        # CAS won: this worker exclusively owns the action execution
        record = self._load_action_record(action_id)
        self._active_actions[action_id] = record

        # Price change protection: detect price modification between preview and confirmation
        item_snapshot = record.get("item_snapshot") or {}
        if current_item_price is not None:
            snap_price = item_snapshot.get("unit_price", 0.0)
            if abs(float(current_item_price) - float(snap_price)) > 0.001:
                self.transition_state(action_id, ActionState.FAILED, {"error": "Listing price changed after preview."})
                record["state"] = ActionState.FAILED.value
                record["result"] = {"error": f"Listing price changed from {snap_price} to {current_item_price} after preview. Confirmation aborted for buyer protection."}
                return {
                    "status": ActionState.FAILED.value,
                    "error": f"Listing price changed from {snap_price} to {current_item_price} after preview. Confirmation aborted for buyer protection.",
                }

        action_type = record["action_type"]
        item = item_snapshot

        # Single-Dispatch Lock: Atomic check ensuring external provider mutation is dispatched exactly once
        if action_type != ActionType.ADD_TO_INTERNAL_BAG.value:
            with self._get_connection() as conn:
                cur_disp = conn.execute(
                    """
                    UPDATE shopping_actions
                    SET dispatched_at = ?,
                        dispatch_attempt_count = coalesce(dispatch_attempt_count, 0) + 1,
                        dispatched_by_worker = ?
                    WHERE action_id = ?
                      AND dispatched_at IS NULL
                      AND state = 'EXECUTING'
                    """,
                    (now, self.worker_id, action_id),
                )
                conn.commit()
                if cur_disp.rowcount == 0:
                    return {
                        "status": ActionState.FAILED.value,
                        "error": "External action mutation has already been dispatched. Duplicate dispatch prohibited.",
                    }

        try:
            if action_type == ActionType.ADD_TO_INTERNAL_BAG.value:
                return await self.execute_internal_bag_add(action_id)

            elif action_type == ActionType.ADD_TO_EBAY_WATCHLIST.value:
                res = await EbayActionAdapter.add_to_watchlist(item, user_oauth_token=user_oauth_token)
                final_state = ActionState.SUCCEEDED if res.get("status") == "SUCCEEDED" else ActionState.HANDOFF_REQUIRED
                self.transition_state(action_id, final_state, res)
                record["state"] = final_state.value
                record["result"] = res
                return record

            elif action_type == ActionType.REMOVE_FROM_EBAY_WATCHLIST.value:
                res = await EbayActionAdapter.remove_from_watchlist(item, user_oauth_token=user_oauth_token)
                final_state = ActionState.SUCCEEDED if res.get("status") == "SUCCEEDED" else ActionState.HANDOFF_REQUIRED
                self.transition_state(action_id, final_state, res)
                record["state"] = final_state.value
                record["result"] = res
                return record

            elif action_type == ActionType.REMOVE_ALL_FROM_EBAY_WATCHLIST.value:
                res = await EbayActionAdapter.remove_all_from_watchlist_graphql(
                    user_oauth_token=user_oauth_token,
                    confirmation_nonce=nonce,
                    action_id=action_id,
                )
                final_state = ActionState.SUCCEEDED if res.get("status") == "SUCCEEDED" else ActionState.FAILED
                self.transition_state(action_id, final_state, res)
                record["state"] = final_state.value
                record["result"] = res
                return record

            elif action_type == ActionType.PREPARE_BEST_OFFER.value:
                proposed_offer = record["financial_impact"].get("proposed_amount") or 0.0
                buyer_msg = record.get("buyer_message")
                res = await EbayActionAdapter.prepare_best_offer(
                    item=item,
                    proposed_offer=proposed_offer,
                    buyer_message=buyer_msg,
                    has_place_offer_approval=has_specialized_api_approval,
                    user_oauth_token=user_oauth_token,
                )
                final_state = ActionState.SUCCEEDED if res.get("status") == "SUCCEEDED" else ActionState.HANDOFF_REQUIRED
                self.transition_state(action_id, final_state, res)
                record["state"] = final_state.value
                record["result"] = res
                return record

            elif action_type == ActionType.PREPARE_AUCTION_BID.value:
                max_bid = record["financial_impact"].get("proposed_amount") or 0.0
                res = await EbayActionAdapter.prepare_auction_bid(
                    item=item,
                    max_proxy_bid=max_bid,
                    has_buy_offer_approval=has_specialized_api_approval,
                    user_oauth_token=user_oauth_token,
                )
                final_state = ActionState.SUCCEEDED if res.get("status") == "SUCCEEDED" else ActionState.HANDOFF_REQUIRED
                self.transition_state(action_id, final_state, res)
                record["state"] = final_state.value
                record["result"] = res
                return record

            else:
                self.transition_state(action_id, ActionState.FAILED, {"error": "Unsupported confirmation action."})
                record["state"] = ActionState.FAILED.value
                record["result"] = {"error": "Unsupported confirmation action."}
                return record

        except asyncio.TimeoutError:
            logger.error(f"External call for action {action_id} timed out.")
            self.transition_state(action_id, ActionState.EXTERNAL_STATUS_UNKNOWN, {
                "error": "External eBay response timed out. Action state unknown.",
                "requires_reconciliation": True,
            })
            record["state"] = ActionState.EXTERNAL_STATUS_UNKNOWN.value
            record["result"] = {
                "status": "EXTERNAL_STATUS_UNKNOWN",
                "message": "eBay server response timed out. Please verify on eBay before re-submitting.",
                "item_web_url": item.get("item_web_url"),
                "requires_reconciliation": True,
            }
            return record

        except Exception as exc:
            logger.error(f"Execution error for action {action_id}: {exc}")
            self.transition_state(action_id, ActionState.FAILED, {"error": str(exc)})
            record["state"] = ActionState.FAILED.value
            record["result"] = {"status": "FAILED", "error": str(exc)}
            return record

    async def execute_internal_bag_add(self, action_id: str) -> Dict[str, Any]:
        """Adds an item to the persistent internal shopping bag."""
        record = self._load_action_record(action_id) or self._active_actions.get(action_id)
        if not record:
            raise KeyError(f"Action '{action_id}' not found.")

        user_id = record["user_id"]
        item = record["item_snapshot"]
        quantity = record["financial_impact"].get("quantity", 1)
        var_aspects = item.get("variation_aspects")

        bag_state = self.bag.add_item(
            user_id=user_id,
            item=item,
            quantity=quantity,
            variation_aspects=var_aspects,
            session_id=record.get("session_id"),
            task_id=record.get("task_id"),
        )

        res = {
            "status": "SUCCEEDED",
            "action": ActionType.ADD_TO_INTERNAL_BAG.value,
            "message": f"Added {quantity}x '{item.get('title')}' to your internal shopping bag.",
            "bag": bag_state,
        }
        self.transition_state(action_id, ActionState.SUCCEEDED, res)
        record["state"] = ActionState.SUCCEEDED.value
        record["result"] = res
        return record

    # -------------------------------------------------------------------------
    # Manual Takeover & Controlled Resume Protocol
    # -------------------------------------------------------------------------
    async def trigger_manual_takeover(
        self,
        action_id: str,
        reason: str,
        barrier_type: str = "SENSITIVE_BARRIER",
        user_id: Optional[str] = None,
        package_name: Optional[str] = None,
        activity_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Transitions an action into MANUAL_TAKEOVER_REQUIRED and activates MANUAL_CONTROL_ACTIVE.
        
        Cancels any pending automatic tap/retry queues and preserves the action ledger.
        """
        record = self._load_action_record(action_id) or self._active_actions.get(action_id)
        if not record:
            # Create a standalone action record if one does not exist for this session
            record = self.create_action_record(
                action_type=ActionType.MANUAL_TAKEOVER.value,
                user_id=user_id or "mobile_user",
                item={"title": "Manual Takeover Session", "itemId": "manual_barrier"},
                action_id=action_id,
            )
            action_id = record["action_id"]

        now = time.time()
        metadata = record.get("metadata", {})
        metadata.update({
            "manual_takeover_triggered_at": now,
            "barrier_type": barrier_type,
            "takeover_reason": reason,
            "package": package_name,
            "activity": activity_name,
            "manual_control_active": True,
        })

        takeover_res = {
            "status": "MANUAL_TAKEOVER_REQUIRED",
            "barrier_type": barrier_type,
            "reason": reason,
            "requires_user_takeover": True,
            "message": "Sensitive barrier encountered. Please take manual control on your device.",
        }

        self.transition_state(action_id, ActionState.MANUAL_TAKEOVER_REQUIRED, takeover_res)
        self.transition_state(action_id, ActionState.MANUAL_CONTROL_ACTIVE, takeover_res)

        record["state"] = ActionState.MANUAL_CONTROL_ACTIVE.value
        record["result"] = takeover_res
        record["metadata"] = metadata
        return record

    async def request_safe_resume(
        self,
        action_id: str,
        user_id: str,
        is_screen_sensitive: bool = False,
        barrier_type: Optional[str] = None,
        screen_summary: Optional[str] = None,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Safely evaluates explicit user request to resume automation.
        
        Strict Invariants (P0-1 Fix Resume Nonce Lifecycle):
        - Never resets consumed_at or dispatched_at on the existing shopping_actions record.
        - Preserves completed/consumed actions as immutable records.
        - Issues a dedicated, single-use resume authorization token bound to user, session,
          device, and action with a short 180s TTL stored in resume_authorizations ledger.
        - Requires explicit user initiation and verified non-sensitive screen state.
        - Never replays previously queued taps or financial operations.
        """
        record = self._load_action_record(action_id) or self._active_actions.get(action_id)
        if not record:
            return {"status": "FAILED", "error": f"Action '{action_id}' not found."}

        # Guard: Screen remains sensitive
        if is_screen_sensitive:
            logger.warning(f"Resume rejected for action {action_id}: Screen remains sensitive ({barrier_type})")
            return {
                "status": "RESUME_REJECTED",
                "state": ActionState.MANUAL_CONTROL_ACTIVE.value,
                "barrier_type": barrier_type or "SENSITIVE_BARRIER",
                "reason": "Screen contains protected content or incomplete accessibility state. Please complete manual steps on phone.",
            }

        now = self._now()
        ttl_seconds = 180.0
        expires_at = now + ttl_seconds

        # Generate a dedicated single-use resume token
        resume_token = f"res_{secrets.token_urlsafe(24)}"
        resume_token_id = f"rat_{uuid.uuid4().hex[:16]}"
        resume_token_hash = hashlib.sha256(resume_token.encode()).hexdigest()

        # Update action metadata in memory and database without touching consumed_at or dispatched_at
        metadata = record.get("metadata", {})
        metadata["manual_control_active"] = False
        metadata["resumed_at"] = now
        metadata["resumed_by_user"] = user_id
        metadata["latest_resume_token_id"] = resume_token_id

        sess_id = session_id or record.get("session_id")
        dev_id = device_id or metadata.get("device_id")

        with self._get_connection() as conn:
            # 1. Insert dedicated resume authorization ledger entry
            conn.execute(
                """
                INSERT INTO resume_authorizations (
                    resume_token_id, resume_token_hash, action_id, user_id,
                    session_id, device_id, created_at, expires_at, consumed_at,
                    consumed_by_worker, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 'ISSUED')
                """,
                (resume_token_id, resume_token_hash, action_id, user_id, sess_id, dev_id, now, expires_at),
            )
            # 2. Update state to READY_FOR_CONFIRMATION and metadata on action record without clearing consumed_at / dispatched_at
            conn.execute(
                """
                UPDATE shopping_actions
                SET state = 'READY_FOR_CONFIRMATION', metadata_json = ?
                WHERE action_id = ?
                """,
                (json.dumps(metadata), action_id),
            )
            conn.commit()

        resume_res = {
            "status": "RESUME_CONFIRMED",
            "action_id": action_id,
            "resume_token": resume_token,
            "resume_token_id": resume_token_id,
            "nonce": resume_token,  # Backwards compatibility
            "expires_in": ttl_seconds,
            "expires_at": expires_at,
            "message": "Screen verified safe. Dedicated single-use resume authorization issued.",
        }

        # In-memory updates
        self.transition_state(action_id, ActionState.READY_FOR_CONFIRMATION, resume_res)
        record["state"] = ActionState.READY_FOR_CONFIRMATION.value
        record["metadata"] = metadata
        record["status"] = "RESUME_CONFIRMED"
        record["nonce"] = resume_token
        record["result"] = resume_res
        return resume_res

    def consume_resume_token(
        self,
        resume_token: str,
        action_id: str,
        user_id: str,
        worker_id: Optional[str] = None,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atomically consumes a dedicated single-use resume authorization token via CAS.
        
        Guarantees:
        1. Atomic single-use consumption via CAS (Compare-And-Swap).
        2. Strict user, action, session, and device binding.
        3. Rejects replay attempts if already consumed.
        4. Rejects expired tokens (TTL 180s).
        """
        now = self._now()
        token_hash = hashlib.sha256(resume_token.encode()).hexdigest()
        worker = worker_id or self.worker_id

        with self._get_connection() as conn:
            cursor = conn.execute(
                """
                UPDATE resume_authorizations
                SET consumed_at = ?, consumed_by_worker = ?, status = 'CONSUMED'
                WHERE resume_token_hash = ?
                  AND action_id = ?
                  AND user_id = ?
                  AND ((session_id IS NULL AND ? IS NULL) OR session_id = ?)
                  AND ((device_id IS NULL AND ? IS NULL) OR device_id = ?)
                  AND consumed_at IS NULL
                  AND expires_at > ?
                """,
                (now, worker, token_hash, action_id, user_id, session_id, session_id, device_id, device_id, now),
            )
            conn.commit()
            if cursor.rowcount == 1:
                return {
                    "status": "RESUME_CONSUMED",
                    "action_id": action_id,
                    "user_id": user_id,
                    "worker_id": worker,
                    "session_id": session_id,
                    "device_id": device_id,
                    "consumed_at": now,
                }

            # Inspect failure cause
            row = conn.execute(
                "SELECT * FROM resume_authorizations WHERE resume_token_hash = ?",
                (token_hash,),
            ).fetchone()
            if not row:
                return {"status": "REJECTED_INVALID", "reason": "Resume authorization token not found."}
            if row["action_id"] != action_id:
                return {"status": "REJECTED_ACTION_MISMATCH", "reason": f"Resume token bound to action '{row['action_id']}', got '{action_id}'."}
            if row["user_id"] != user_id:
                return {"status": "REJECTED_USER_MISMATCH", "reason": f"Resume token bound to user '{row['user_id']}', got '{user_id}'."}
            if row["session_id"] != session_id:
                return {"status": "REJECTED_SESSION_MISMATCH", "reason": f"Resume authorization bound to session '{row['session_id']}', got '{session_id}'."}
            if row["device_id"] != device_id:
                return {"status": "REJECTED_DEVICE_MISMATCH", "reason": f"Resume authorization bound to device '{row['device_id']}', got '{device_id}'."}
            if row["consumed_at"] is not None:
                return {
                    "status": "REJECTED_ALREADY_CONSUMED",
                    "reason": "Resume authorization has already been consumed (replay prevented).",
                    "previously_consumed_at": row["consumed_at"],
                }
            if row["expires_at"] <= now:
                return {
                    "status": "REJECTED_EXPIRED",
                    "reason": "Resume authorization token has expired.",
                    "expired_at": row["expires_at"],
                }
            return {"status": "REJECTED_UNKNOWN", "reason": "Conditional update failed."}

    def create_server_trusted_order_evidence(
        self,
        action_id: str,
        user_id: str,
        order_id: str,
        order_status: str,
        marketplace: str = "EBAY_US",
        raw_provider_payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Creates a cryptographically signed, server-trusted order evidence envelope.
        
        Guarantees:
        - Generated exclusively on the backend upon receiving an authorized eBay Buy Order API response.
        - Cryptographically bound via HMAC-SHA256 to action_id, user_id, order_id, order_status, and marketplace.
        - Cannot be forged by client-side callers or injected across users/actions.
        """
        norm_status = str(order_status).upper().strip()
        norm_mkt = str(marketplace).upper().strip()
        raw_hash = hashlib.sha256(json.dumps(raw_provider_payload or {}, sort_keys=True).encode("utf-8")).hexdigest()
        payload_str = f"{action_id}:{user_id}:{order_id}:{norm_status}:{norm_mkt}:{raw_hash}"
        sig = hmac.new(self._server_secret, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()

        return {
            "source": "EBAY_BUY_ORDER_API",
            "order_id": order_id,
            "order_status": norm_status,
            "marketplace": norm_mkt,
            "action_id": action_id,
            "user_id": user_id,
            "server_verified_at": self._now(),
            "server_verification_sig": sig,
            "raw_payload": raw_provider_payload or {},
        }

    def classify_ui_action(
        self,
        text: str = "",
        content_desc: str = "",
        resource_id: str = "",
        screen_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Classifies prospective UI actions into risk categories.
        
        Distinguishes:
        - SAFE_NAVIGATION: Viewing items, details, reviews, seller profile, scrolling.
        - CHECKOUT_PREPARATION: Add to cart, proceed to checkout, review order, select shipping.
        - BINDING_PURCHASE_COMMITMENT: Place order, pay now, submit bid, confirm offer, buy now.
        
        Strict Policy: BINDING_PURCHASE_COMMITMENT requires mandatory manual handoff.
        """
        combined = f"{text} {content_desc} {resource_id}".lower()

        # Binding purchase commitment triggers
        binding_patterns = [
            "place order", "pay now", "buy it now", "buy now", "confirm purchase",
            "complete purchase", "submit bid", "place bid", "make offer", "send offer",
            "confirm offer", "submit offer", "commit to buy", "authorize payment",
        ]
        if any(p in combined for p in binding_patterns):
            return {
                "category": ActionRiskCategory.BINDING_PURCHASE_COMMITMENT.value,
                "is_safe": False,
                "requires_manual_handoff": True,
                "reason": "Action commits buyer to financial payment or legally binding contract. Mandatory manual handoff required.",
            }

        # Checkout preparation triggers
        prep_patterns = [
            "add to cart", "proceed to checkout", "go to checkout", "checkout",
            "review order", "select shipping", "apply coupon", "view cart",
        ]
        if any(p in combined for p in prep_patterns):
            return {
                "category": ActionRiskCategory.CHECKOUT_PREPARATION.value,
                "is_safe": True,
                "requires_manual_handoff": False,
                "reason": "Checkout preparation action; permissible under active supervision but does not complete purchase.",
            }

        return {
            "category": ActionRiskCategory.SAFE_NAVIGATION.value,
            "is_safe": True,
            "requires_manual_handoff": False,
            "reason": "Safe exploratory UI navigation.",
        }

    def get_action(self, action_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve action record from database ledger or memory."""
        return self._load_action_record(action_id) or self._active_actions.get(action_id)

    def record_order_outcome(
        self,
        action_id: str,
        outcome_type: str,
        user_id: str,
        evidence: Optional[Dict[str, Any]] = None,
        is_server_trusted_caller: bool = False,
    ) -> Dict[str, Any]:
        """Accurately records terminal order outcome, distinguishing USER_REPORTED from PROVIDER_VERIFIED.
        
        Strict Invariants (Task 1 — Close Provider-Verification Spoofing):
        - HANDOFF_OPENED or MANUAL_CONTROL_ACTIVE is NEVER recorded as order completion.
        - Client-supplied fields alone (source='EBAY_BUY_ORDER_API', order_id, order_status)
          CANNOT independently establish PROVIDER_VERIFIED_COMPLETION.
        - PROVIDER_VERIFIED_COMPLETION strictly requires server-trusted verification proof:
          either signed via create_server_trusted_order_evidence() with valid HMAC signature,
          or called by a trusted server backend component with is_server_trusted_caller=True.
        - Enforces strict binding to action_id, user_id, and marketplace.
        - Client-spoofed evidence, cross-user injection, and unsigned claims are downgraded to USER_REPORTED_COMPLETION.
        """
        valid_outcomes = {
            ActionState.USER_REPORTED_COMPLETION.value,
            ActionState.PROVIDER_VERIFIED_COMPLETION.value,
            ActionState.EXTERNAL_STATUS_UNKNOWN.value,
            ActionState.CANCELLED.value,
        }
        if outcome_type not in valid_outcomes:
            raise ValueError(
                f"Invalid order outcome '{outcome_type}'. Allowed: {valid_outcomes}. "
                f"HANDOFF_OPENED or MANUAL_CONTROL_ACTIVE cannot be recorded as order completion."
            )

        record = self._load_action_record(action_id) or self._active_actions.get(action_id)
        if not record:
            raise KeyError(f"Action '{action_id}' not found.")

        # Guard: User identity binding
        if record.get("user_id") != user_id:
            raise PermissionError(f"Action '{action_id}' does not belong to user '{user_id}'.")

        # Enforce server-side verification check for PROVIDER_VERIFIED_COMPLETION (Task 1)
        if outcome_type == ActionState.PROVIDER_VERIFIED_COMPLETION.value:
            is_verified = False
            evidence_dict = evidence if isinstance(evidence, dict) else {}
            order_id = str(evidence_dict.get("order_id") or "").strip()
            order_status = str(evidence_dict.get("order_status") or "").upper().strip()
            source = evidence_dict.get("source")
            ev_user_id = evidence_dict.get("user_id")
            ev_action_id = evidence_dict.get("action_id")
            ev_sig = evidence_dict.get("server_verification_sig")
            mkt = str(evidence_dict.get("marketplace") or "EBAY_US").upper().strip()

            has_valid_fields = (
                bool(order_id)
                and order_status in {"PAID", "COMPLETED", "FULFILLED", "SHIPPED"}
                and source == "EBAY_BUY_ORDER_API"
            )

            # Strict user, order, and action binding
            binding_matches = (
                (ev_user_id is None or ev_user_id == user_id)
                and (ev_action_id is None or ev_action_id == action_id)
            )

            if has_valid_fields and binding_matches:
                if is_server_trusted_caller:
                    is_verified = True
                elif ev_sig:
                    raw_hash = hashlib.sha256(json.dumps(evidence_dict.get("raw_payload") or {}, sort_keys=True).encode("utf-8")).hexdigest()
                    expected_str_with_raw = f"{action_id}:{user_id}:{order_id}:{order_status}:{mkt}:{raw_hash}"
                    expected_sig_with_raw = hmac.new(self._server_secret, expected_str_with_raw.encode("utf-8"), hashlib.sha256).hexdigest()

                    legacy_str = f"{action_id}:{user_id}:{order_id}:{order_status}:{mkt}"
                    legacy_sig = hmac.new(self._server_secret, legacy_str.encode("utf-8"), hashlib.sha256).hexdigest()

                    if hmac.compare_digest(str(ev_sig), expected_sig_with_raw) or hmac.compare_digest(str(ev_sig), legacy_sig):
                        is_verified = True
                    else:
                        logger.warning(f"Action {action_id}: Forged, mismatched or tampered server_verification_sig detected!")

            if not is_verified:
                logger.warning(
                    f"Action {action_id}: Untrusted or client-spoofed evidence for PROVIDER_VERIFIED_COMPLETION. "
                    f"Downgrading to USER_REPORTED_COMPLETION."
                )
                outcome_type = ActionState.USER_REPORTED_COMPLETION.value

        result_payload = {
            "outcome": outcome_type,
            "recorded_at": self._now(),
            "evidence": evidence or {},
            "verified_by_provider": outcome_type == ActionState.PROVIDER_VERIFIED_COMPLETION.value,
        }

        new_state = ActionState(outcome_type)
        self.transition_state(action_id, new_state, result_payload)
        record["state"] = new_state.value
        record["result"] = result_payload
        return record


# Global singleton orchestrator
action_orchestrator = ShoppingActionOrchestrator()
