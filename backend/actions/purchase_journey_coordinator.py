"""
P7.3 & P7.5 — Purchase Journey Coordinator & State Machine.

Converts internal shopping bag items or direct single-item intents into user-guided
purchase journeys without pretending the internal bag is the native eBay cart.

Features:
- Preserves user isolation and currency isolation.
- Manages durable state machine:
  PURCHASE_INTENT_RECEIVED -> READINESS_CHECKING -> [READINESS_BLOCKED | READY_FOR_HANDOFF]
  READY_FOR_HANDOFF -> HANDOFF_PREPARED -> HANDOFF_OPENED -> MANUAL_CONTROL_ACTIVE
  MANUAL_CONTROL_ACTIVE -> AWAITING_BUYER_OUTCOME -> [USER_REPORTED_COMPLETION | PROVIDER_VERIFIED_COMPLETION | CANCELLED | STATUS_UNKNOWN | FAILED]
- Links stable `purchase_journey_id` directly to underlying `action_id` records in the action ledger.
- Generates independent journeys for multi-item bags (e.g. 3 items = 3 separate verifiable journeys).
- Preserves fail-closed human-in-the-loop: No autonomous purchase commitments.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from artemis.core.logger import get_logger
from backend.actions.buyer_action_availability import BuyingActionAvailabilityEngine
from backend.actions.purchase_readiness import (
    PurchaseReadinessEngine,
    PurchaseReadinessReport,
)
from backend.actions.shopping_action_orchestrator import (
    ActionState,
    ShoppingActionOrchestrator,
    action_orchestrator,
)
from backend.actions.shopping_bag import ShoppingBagManager, bag_manager

logger = get_logger("purchase_journey")


class JourneyState(str, Enum):
    PURCHASE_INTENT_RECEIVED = "PURCHASE_INTENT_RECEIVED"
    READINESS_CHECKING = "READINESS_CHECKING"
    READINESS_BLOCKED = "READINESS_BLOCKED"
    READY_FOR_HANDOFF = "READY_FOR_HANDOFF"
    HANDOFF_PREPARED = "HANDOFF_PREPARED"
    HANDOFF_OPENED = "HANDOFF_OPENED"
    MANUAL_CONTROL_ACTIVE = "MANUAL_CONTROL_ACTIVE"
    AWAITING_BUYER_OUTCOME = "AWAITING_BUYER_OUTCOME"
    USER_REPORTED_COMPLETION = "USER_REPORTED_COMPLETION"
    PROVIDER_VERIFIED_COMPLETION = "PROVIDER_VERIFIED_COMPLETION"
    STATUS_UNKNOWN = "STATUS_UNKNOWN"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


@dataclass
class PurchaseJourneyRecord:
    journey_id: str
    user_id: str
    action_id: str
    item_id: str
    state: JourneyState
    title: str
    unit_price: float
    currency: str
    quantity: int
    seller_username: Optional[str]
    item_web_url: str
    variation_id: Optional[str] = None
    variation_aspects: Optional[Dict[str, str]] = None
    session_id: Optional[str] = None
    device_id: Optional[str] = None
    readiness_report: Optional[Dict[str, Any]] = None
    buyer_action_type: str = "FIXED_PRICE_BUY"
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    updated_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    outcome_evidence: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, JourneyState) else str(self.state)
        return d


class PurchaseJourneyCoordinator:
    """Coordinates the full human-in-the-loop purchase journey."""

    def __init__(
        self,
        orchestrator: Optional[ShoppingActionOrchestrator] = None,
        bag: Optional[ShoppingBagManager] = None,
        connection_factory: Optional[Callable[[], Any]] = None,
    ):
        self.orchestrator = orchestrator or action_orchestrator
        self.bag = bag or getattr(self.orchestrator, "bag", None) or bag_manager
        self._conn_factory = connection_factory or getattr(self.orchestrator, "_conn_factory", None)
        self.init_schema()

    def _get_connection(self):
        if self._conn_factory:
            return self._conn_factory()
        from artemis.memory.database import db_manager
        return db_manager._get_connection()

    def _now(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def init_schema(self) -> None:
        """Create purchase_journeys table in DB."""
        conn = self._get_connection()
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS purchase_journeys (
                    journey_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    action_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    title TEXT NOT NULL,
                    unit_price REAL NOT NULL,
                    currency TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    seller_username TEXT,
                    item_web_url TEXT NOT NULL,
                    variation_id TEXT,
                    variation_aspects_json TEXT,
                    session_id TEXT,
                    device_id TEXT,
                    readiness_report_json TEXT,
                    buyer_action_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    outcome_evidence_json TEXT
                );
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_journeys_user ON purchase_journeys(user_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_journeys_action ON purchase_journeys(action_id);")
            if hasattr(conn, "commit"):
                conn.commit()
        finally:
            if hasattr(conn, "close"):
                conn.close()

    def get_journey(self, journey_id: str) -> Optional[PurchaseJourneyRecord]:
        """Fetch journey record by ID."""
        conn = self._get_connection()
        try:
            cursor = conn.execute(
                "SELECT * FROM purchase_journeys WHERE journey_id = ?",
                (journey_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_record(cursor, row)
        finally:
            if hasattr(conn, "close"):
                conn.close()

    def _row_to_record(self, cursor: Any, row: Any) -> PurchaseJourneyRecord:
        if isinstance(row, dict):
            d = dict(row)
        else:
            desc = getattr(cursor, "description", None) or getattr(getattr(cursor, "cursor", None), "description", None)
            cols = [col[0] for col in desc] if desc else []
            d = dict(zip(cols, row))
        var_aspects = json.loads(d["variation_aspects_json"]) if d.get("variation_aspects_json") else None
        readiness = json.loads(d["readiness_report_json"]) if d.get("readiness_report_json") else None
        evidence = json.loads(d["outcome_evidence_json"]) if d.get("outcome_evidence_json") else None
        return PurchaseJourneyRecord(
            journey_id=d["journey_id"],
            user_id=d["user_id"],
            action_id=d["action_id"],
            item_id=d["item_id"],
            state=JourneyState(d["state"]),
            title=d["title"],
            unit_price=float(d["unit_price"]),
            currency=d["currency"],
            quantity=int(d["quantity"]),
            seller_username=d.get("seller_username"),
            item_web_url=d["item_web_url"],
            variation_id=d.get("variation_id"),
            variation_aspects=var_aspects,
            session_id=d.get("session_id"),
            device_id=d.get("device_id"),
            readiness_report=readiness,
            buyer_action_type=d.get("buyer_action_type", "FIXED_PRICE_BUY"),
            created_at=d["created_at"],
            updated_at=d["updated_at"],
            outcome_evidence=evidence,
        )

    async def initiate_journey_for_item(
        self,
        user_id: str,
        item: Dict[str, Any],
        quantity: int = 1,
        selected_variation_aspects: Optional[Dict[str, str]] = None,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
        vehicle_context: Optional[Dict[str, str]] = None,
    ) -> PurchaseJourneyRecord:
        """Initiates a guided purchase journey for a single item/variation."""
        journey_id = f"pj_{uuid.uuid4().hex[:12]}"
        now = self._now()

        # Step 1: Readiness check
        readiness: PurchaseReadinessReport = PurchaseReadinessEngine.evaluate(
            item=item,
            requested_quantity=quantity,
            selected_variation_aspects=selected_variation_aspects,
            vehicle_context=vehicle_context,
        )

        initial_state = JourneyState.READY_FOR_HANDOFF if readiness.is_ready_for_purchase else JourneyState.READINESS_BLOCKED

        # Step 2: Register action with Phase 6 action orchestrator to maintain correlation
        item_id = str(item.get("itemId") or item.get("legacyItemId") or readiness.item_id or "UNKNOWN")
        target_url = readiness.verified_url or item.get("itemWebUrl") or f"https://www.ebay.com/itm/{item_id}"
        
        item_payload = {
            "itemId": item_id,
            "title": item.get("title") or "eBay Item",
            "price": readiness.price or 0.0,
            "currency": readiness.currency or "USD",
            "quantity": quantity,
            "url": target_url,
            "journey_id": journey_id,
            "itemWebUrl": target_url,
        }
        action_record = await self.orchestrator.request_action(
            action_type="OPEN_EBAY_ACTION_HANDOFF",
            user_id=user_id,
            item=item_payload,
            quantity=quantity,
            session_id=session_id,
        )
        action_id = action_record["action_id"]

        # Step 3: Insert into purchase_journeys ledger
        conn = self._get_connection()
        try:
            conn.execute(
                """
                INSERT INTO purchase_journeys (
                    journey_id, user_id, action_id, item_id, state, title,
                    unit_price, currency, quantity, seller_username, item_web_url,
                    variation_id, variation_aspects_json, session_id, device_id,
                    readiness_report_json, buyer_action_type, created_at, updated_at, outcome_evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    journey_id,
                    user_id,
                    action_id,
                    item_id,
                    initial_state.value,
                    item.get("title") or "eBay Item",
                    float(readiness.price or 0.0),
                    readiness.currency or "USD",
                    quantity,
                    readiness.seller,
                    target_url,
                    readiness.variation_id,
                    json.dumps(selected_variation_aspects) if selected_variation_aspects else None,
                    session_id,
                    device_id,
                    json.dumps(readiness.to_dict()),
                    "FIXED_PRICE_BUY",
                    now,
                    now,
                    None,
                ),
            )
            if hasattr(conn, "commit"):
                conn.commit()
        finally:
            if hasattr(conn, "close"):
                conn.close()

        return self.get_journey(journey_id)

    async def initiate_journeys_from_bag(
        self,
        user_id: str,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> List[PurchaseJourneyRecord]:
        """Converts user's internal shopping bag items into independent purchase journeys.
        
        Note: Multi-item bag creates distinct journeys per item/variation, because eBay
        listings may belong to different sellers, regional marketplaces, or shipping policies.
        Does NOT pretend the internal bag is a unified native eBay checkout.
        """
        bag_data = self.bag.get_bag(user_id) if hasattr(self.bag, "get_bag") else getattr(self.bag, "view_bag", lambda u: {"lines": []})(user_id)
        lines = bag_data.get("lines", [])
        if not lines:
            return []

        journeys: List[PurchaseJourneyRecord] = []
        for line in lines:
            item_proxy = {
                "itemId": line.get("item_id"),
                "legacyItemId": line.get("legacy_item_id"),
                "title": line.get("title"),
                "price": {"value": line.get("unit_price"), "currency": line.get("currency")},
                "seller": {"username": line.get("seller_username")},
                "itemWebUrl": line.get("item_web_url"),
                "variationId": line.get("variation_id"),
            }
            journey = await self.initiate_journey_for_item(
                user_id=user_id,
                item=item_proxy,
                quantity=line.get("quantity", 1),
                selected_variation_aspects=line.get("variation_aspects"),
                session_id=session_id,
                device_id=device_id,
            )
            journeys.append(journey)

        return journeys

    def mark_handoff_opened(self, journey_id: str, user_id: str) -> PurchaseJourneyRecord:
        """Transitions journey to HANDOFF_OPENED and correlates with action orchestrator."""
        journey = self.get_journey(journey_id)
        if not journey:
            raise KeyError(f"Journey {journey_id} not found.")
        if journey.user_id != user_id:
            raise PermissionError(f"Journey {journey_id} does not belong to user {user_id}.")

        now = self._now()
        conn = self._get_connection()
        try:
            conn.execute(
                """
                UPDATE purchase_journeys
                SET state = ?, updated_at = ?
                WHERE journey_id = ? AND user_id = ?
                """,
                (JourneyState.HANDOFF_OPENED.value, now, journey_id, user_id),
            )
            if hasattr(conn, "commit"):
                conn.commit()
        finally:
            if hasattr(conn, "close"):
                conn.close()

        # Update action orchestrator state
        try:
            self.orchestrator.transition_state(
                journey.action_id,
                ActionState.HANDOFF_OPENED,
                {"journey_id": journey_id, "timestamp": now},
            )
        except Exception as e:
            logger.warning(f"Could not transition orchestrator action {journey.action_id}: {e}")

        return self.get_journey(journey_id)

    def mark_manual_control_active(self, journey_id: str, user_id: str, reason: str = "") -> PurchaseJourneyRecord:
        """Indicates manual human takeover is active on device/browser."""
        journey = self.get_journey(journey_id)
        if not journey:
            raise KeyError(f"Journey {journey_id} not found.")
        if journey.user_id != user_id:
            raise PermissionError(f"Journey {journey_id} does not belong to user {user_id}.")

        now = self._now()
        conn = self._get_connection()
        try:
            conn.execute(
                """
                UPDATE purchase_journeys
                SET state = ?, updated_at = ?
                WHERE journey_id = ? AND user_id = ?
                """,
                (JourneyState.MANUAL_CONTROL_ACTIVE.value, now, journey_id, user_id),
            )
            if hasattr(conn, "commit"):
                conn.commit()
        finally:
            if hasattr(conn, "close"):
                conn.close()

        try:
            self.orchestrator.transition_state(
                journey.action_id,
                ActionState.MANUAL_CONTROL_ACTIVE,
                {"journey_id": journey_id, "reason": reason, "timestamp": now},
            )
        except Exception as e:
            logger.warning(f"Could not transition orchestrator action {journey.action_id}: {e}")

        return self.get_journey(journey_id)

    def record_journey_outcome(
        self,
        journey_id: str,
        user_id: str,
        outcome_state: JourneyState,
        evidence: Optional[Dict[str, Any]] = None,
        is_server_trusted_caller: bool = False,
    ) -> PurchaseJourneyRecord:
        """Records terminal outcome, enforcing server-evidence boundary via ShoppingActionOrchestrator."""
        journey = self.get_journey(journey_id)
        if not journey:
            raise KeyError(f"Journey {journey_id} not found.")
        if journey.user_id != user_id:
            raise PermissionError(f"Journey {journey_id} does not belong to user {user_id}.")

        target_action_outcome = ActionState.USER_REPORTED_COMPLETION.value
        if outcome_state == JourneyState.PROVIDER_VERIFIED_COMPLETION:
            target_action_outcome = ActionState.PROVIDER_VERIFIED_COMPLETION.value
        elif outcome_state == JourneyState.CANCELLED:
            target_action_outcome = ActionState.CANCELLED.value
        elif outcome_state == JourneyState.STATUS_UNKNOWN:
            target_action_outcome = ActionState.EXTERNAL_STATUS_UNKNOWN.value
        elif outcome_state == JourneyState.FAILED:
            target_action_outcome = ActionState.FAILED.value

        # Enforce through orchestrator's cryptographic / server-caller verification
        orch_res = self.orchestrator.record_order_outcome(
            action_id=journey.action_id,
            outcome_type=target_action_outcome,
            user_id=user_id,
            evidence=evidence,
            is_server_trusted_caller=is_server_trusted_caller,
        )

        final_orch_outcome = orch_res.get("result", {}).get("outcome")
        if final_orch_outcome == ActionState.PROVIDER_VERIFIED_COMPLETION.value:
            final_journey_state = JourneyState.PROVIDER_VERIFIED_COMPLETION
        elif final_orch_outcome == ActionState.USER_REPORTED_COMPLETION.value:
            final_journey_state = JourneyState.USER_REPORTED_COMPLETION
        elif final_orch_outcome == ActionState.CANCELLED.value:
            final_journey_state = JourneyState.CANCELLED
        elif final_orch_outcome == ActionState.EXTERNAL_STATUS_UNKNOWN.value:
            final_journey_state = JourneyState.STATUS_UNKNOWN
        else:
            final_journey_state = JourneyState.FAILED

        now = self._now()
        conn = self._get_connection()
        try:
            conn.execute(
                """
                UPDATE purchase_journeys
                SET state = ?, updated_at = ?, outcome_evidence_json = ?
                WHERE journey_id = ? AND user_id = ?
                """,
                (final_journey_state.value, now, json.dumps(evidence or {}), journey_id, user_id),
            )
            if hasattr(conn, "commit"):
                conn.commit()
        finally:
            if hasattr(conn, "close"):
                conn.close()

        return self.get_journey(journey_id)


# Global singleton coordinator
purchase_journey_coordinator = PurchaseJourneyCoordinator()

