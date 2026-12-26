"""
Shopping Action Intent Classifier and Candidate Resolver for Phase 6.

Identifies explicit shopping action commands:
- ADD_TO_INTERNAL_BAG
- REMOVE_FROM_INTERNAL_BAG
- UPDATE_BAG_QUANTITY
- VIEW_INTERNAL_BAG
- CLEAR_INTERNAL_BAG
- ADD_TO_EBAY_WATCHLIST
- REMOVE_FROM_EBAY_WATCHLIST
- PREPARE_BEST_OFFER
- PREPARE_AUCTION_BID
- OPEN_EBAY_ACTION_HANDOFF

Resolves referenced products using visible batch state and ordinal references
("first", "second", "this item", "blue one").
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from artemis.core.logger import get_logger
from backend.actions.shopping_action_orchestrator import ActionType
from backend.conversation.references import resolve_reference

logger = get_logger("action_intent")


class ActionIntentClassifier:
    """Classifies user shopping action intents and extracts target parameters."""

    # Regex patterns for shopping intents
    PATTERNS: List[Tuple[str, str]] = [
        (r"\b(view|show|check|what('s| is) in)\s+(my\s+)?(bag|cart|basket)\b", ActionType.VIEW_INTERNAL_BAG.value),
        (r"\b(clear|empty)\s+(my\s+)?(bag|cart|basket)\b", ActionType.CLEAR_INTERNAL_BAG.value),
        (r"\b(remove|delete|take out)\s+.*(from\s+)?(bag|cart|basket)\b", ActionType.REMOVE_FROM_INTERNAL_BAG.value),
        (r"\b(change|update|set)\s+(the\s+)?quantity\s+to\s+(\d+)\b", ActionType.UPDATE_BAG_QUANTITY.value),
        (r"\b(add|put)\s+(this|the|it|\d+|first|second|third|item)?\s*.*(to\s+)?(bag|cart|basket)\b", ActionType.ADD_TO_INTERNAL_BAG.value),
        (r"\b(add\s+to|save\s+to|put\s+on)?\s*(my\s+)?(watch\s*list)\b", ActionType.ADD_TO_EBAY_WATCHLIST.value),
        (r"\b(watch\s+(this|the|it|item))\b", ActionType.ADD_TO_EBAY_WATCHLIST.value),
        (r"\b(unwatch|remove\s+from\s+(my\s+)?watch\s*list)\b", ActionType.REMOVE_FROM_EBAY_WATCHLIST.value),
        (r"\b(make\s+(an\s+)?offer|offer|best\s+offer)\s*(of\s+)?\$?\s*([0-9]+(?:\.[0-9]{1,2})?)\b", ActionType.PREPARE_BEST_OFFER.value),
        (r"\b(place\s+(a\s+)?bid|bid|proxy\s+bid)\s*(of\s+)?\$?\s*([0-9]+(?:\.[0-9]{1,2})?)\b", ActionType.PREPARE_AUCTION_BID.value),
        (r"\b(open|view|show|buy|checkout)\s+(on|in)\s+ebay\b", ActionType.OPEN_EBAY_ACTION_HANDOFF.value),
    ]

    @classmethod
    def classify(cls, utterance: str) -> Optional[Dict[str, Any]]:
        """Determines if the utterance is an actionable shopping command."""
        text = utterance.strip().lower()

        # Check for offer pattern with amount
        offer_match = re.search(r"\b(?:make\s+(?:an\s+)?offer|offer|best\s+offer)\s*(?:of\s+)?\$?\s*([0-9]+(?:\.[0-9]{1,2})?)", text)
        if offer_match:
            amount = float(offer_match.group(1))
            return {
                "action_type": ActionType.PREPARE_BEST_OFFER.value,
                "proposed_amount": amount,
                "confidence": 0.95,
            }

        # Check for bid pattern with amount
        bid_match = re.search(r"\b(?:place\s+(?:a\s+)?bid|bid|proxy\s+bid)\s*(?:of\s+)?\$?\s*([0-9]+(?:\.[0-9]{1,2})?)", text)
        if bid_match:
            amount = float(bid_match.group(1))
            return {
                "action_type": ActionType.PREPARE_AUCTION_BID.value,
                "proposed_amount": amount,
                "confidence": 0.95,
            }

        # Check for quantity update
        qty_match = re.search(r"\b(?:change|update|set)\s+(?:the\s+)?quantity\s+to\s+(\d+)", text)
        if qty_match:
            qty = int(qty_match.group(1))
            return {
                "action_type": ActionType.UPDATE_BAG_QUANTITY.value,
                "quantity": qty,
                "confidence": 0.95,
            }

        for pattern, action_type in cls.PATTERNS:
            if re.search(pattern, text):
                return {
                    "action_type": action_type,
                    "confidence": 0.90,
                }

        return None

    @classmethod
    def resolve_target_item(
        cls,
        utterance: str,
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Resolves the referenced item from session active state using references.py."""
        if not active_state:
            return None

        # 1. Try exact ordinal or identity reference resolution
        res = resolve_reference(utterance, active_state)
        if res.get("status") == "resolved" and res.get("item"):
            return res["item"]

        # 2. Check for single active selected item in state
        if active_state.get("active_selected_item"):
            return active_state["active_selected_item"]

        # 3. If there is only one displayed item, default to it
        displayed = active_state.get("displayed_items") or []
        if len(displayed) == 1:
            return displayed[0]

        return None
