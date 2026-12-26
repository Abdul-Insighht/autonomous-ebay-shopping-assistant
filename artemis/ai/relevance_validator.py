"""Universal product relevance adapter delegating directly to ItemValidator.
100% dynamic, zero product-specific dictionaries, zero brand lists.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from artemis.ebay.validator import ItemValidator

logger = logging.getLogger(__name__)


class ProductRelevanceValidator:
    """Universal product relevance validator delegating to ItemValidator."""

    @classmethod
    def filter_relevant_items(
        cls,
        query: str,
        items: List[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Filters candidate items using evidence-based ItemValidator."""
        active_constraints = dict(constraints or {})
        if query and not active_constraints.get("search_query"):
            active_constraints["search_query"] = query
        valid: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []
        for it in items:
            passed, reasons, scorecard = ItemValidator.validate_item(it, active_constraints)
            if scorecard.get("overall") in ("pass", "unknown"):
                valid.append(it)
            else:
                rejected.append({"item": it, "reason": "; ".join(reasons)})
        return valid, rejected

    @classmethod
    def is_item_relevant(
        cls,
        query: str,
        item: Dict[str, Any],
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str]:
        """Evaluates relevance of a single candidate item."""
        active_constraints = dict(constraints or {})
        if query and not active_constraints.get("search_query"):
            active_constraints["search_query"] = query
        passed, reasons, scorecard = ItemValidator.validate_item(item, active_constraints)
        if scorecard.get("overall") in ("pass", "unknown"):
            return True, "ok"
        return False, "; ".join(reasons) or "failed validation"

    @classmethod
    def evaluate_compatibility(
        cls,
        query: str,
        item: Dict[str, Any],
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Evaluates compatibility of candidate item against constraints using ItemValidator."""
        active_constraints = dict(constraints or {})
        if query and not active_constraints.get("search_query"):
            active_constraints["search_query"] = query
        passed, reasons, scorecard = ItemValidator.validate_item(item, active_constraints)
        overall = scorecard.get("overall", "pass")
        verdict = "ELIGIBLE" if overall == "pass" else ("UNCERTAIN" if overall == "unknown" else "INELIGIBLE")
        score = 1.0 if overall == "pass" else (0.7 if overall == "unknown" else 0.2)
        return {
            "verdict": verdict,
            "compatibility_score": score,
            "reasons": reasons,
            "passed": passed,
        }

    @classmethod
    def validate_aspect_compliance(
        cls,
        item: Dict[str, Any],
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str]:
        """Evaluates aspect compliance of a single candidate item."""
        active_constraints = dict(constraints or {})
        passed, reasons, scorecard = ItemValidator.validate_item(item, active_constraints)
        if scorecard.get("spec_passed", True):
            return True, "ok"
        return False, "; ".join(reasons) or "aspect non-compliant"
