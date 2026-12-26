import re
from typing import Any, Dict, List, Optional
from dataclasses import dataclass
from artemis.core.logger import get_logger

logger = get_logger("screen_reconciler")

class ReconciliationStatus:
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    UNKNOWN = "UNKNOWN"

@dataclass
class ScreenReconciliationResult:
    status: str
    target_title: Optional[str] = None
    detected_title: Optional[str] = None
    detected_item_id: Optional[str] = None
    confidence: float = 0.0
    details: str = ""

    @property
    def is_match(self) -> bool:
        return self.status == ReconciliationStatus.MATCH

    @property
    def is_mismatch(self) -> bool:
        return self.status == ReconciliationStatus.MISMATCH

class ScreenReconciler:
    """
    Reconciles backend active item state with live mobile screen reality before executing critical actions.
    Prevents stale-state errors where a user navigates to a different listing manually on the phone.
    """

    STOP_WORDS = {
        "the", "a", "an", "and", "or", "for", "with", "in", "on", "at", "to", "by",
        "of", "from", "is", "it", "this", "that", "ebay", "listing", "verified", "item"
    }

    @classmethod
    def extract_visible_listing_title(cls, screen_elements: List[Dict[str, Any]]) -> Optional[str]:
        """Extracts the most probable product title from the live mobile screen elements."""
        candidates = []
        for el in screen_elements:
            txt = (el.get("text") or el.get("content-desc") or "").strip()
            rid = (el.get("resource-id") or "").lower()
            # Direct title resource-id match
            if "item_title" in rid or "product_title" in rid or "itemtitle" in rid:
                if len(txt) > 8:
                    return txt

            # Long title-like text views before action buttons
            if len(txt) >= 15 and not any(k in txt.lower() for k in [
                "shipping", "delivery", "returns", "add to cart", "buy it now", "about this item",
                "sponsored", "feedback", "seller", "description", "watch", "categories"
            ]):
                bounds = el.get("bounds", "")
                m = re.findall(r"\d+", bounds)
                y_top = int(m[1]) if len(m) >= 4 else 9999
                # Prioritize upper-half title views
                candidates.append((y_top, len(txt), txt))

        if candidates:
            # Sort by top-position then length
            candidates.sort(key=lambda x: (x[0], -x[1]))
            return candidates[0][2]

        return None

    @classmethod
    def reconcile(
        cls,
        target_item: Optional[Dict[str, Any]],
        screen_elements: List[Dict[str, Any]],
        current_url: Optional[str] = None
    ) -> ScreenReconciliationResult:
        if not target_item:
            detected_title = cls.extract_visible_listing_title(screen_elements)
            return ScreenReconciliationResult(
                status=ReconciliationStatus.UNKNOWN,
                detected_title=detected_title,
                details="No target item provided for reconciliation."
            )

        target_title = target_item.get("title", "")
        target_id = str(target_item.get("itemId") or target_item.get("item_id") or "")
        target_tokens = set(
            w for w in re.sub(r"[^\w\s]", " ", target_title.lower()).split()
            if len(w) > 2 and w not in cls.STOP_WORDS
        )

        all_screen_text = " ".join([
            (e.get("text") or e.get("content-desc") or "").lower()
            for e in screen_elements
        ])

        # 1. Exact ItemId verification in URL or screen elements
        if target_id and (target_id.lower() in (current_url or "").lower() or target_id.lower() in all_screen_text):
            return ScreenReconciliationResult(
                status=ReconciliationStatus.MATCH,
                target_title=target_title,
                detected_item_id=target_id,
                confidence=1.0,
                details=f"Exact item ID {target_id} verified on device screen."
            )

        # 2. Check if screen is on product listing page
        is_product_screen = any(k in all_screen_text for k in [
            "add to cart", "buy it now", "buying options", "about this item", "item description"
        ])
        is_search_screen = any(k in all_screen_text for k in [
            "filter", "sort", "results", "best match", "save this search"
        ])

        if not is_product_screen:
            return ScreenReconciliationResult(
                status=ReconciliationStatus.UNKNOWN,
                target_title=target_title,
                confidence=0.3,
                details="Screen appears to be on search results, category, or loading state."
            )

        # 3. Extract visible title and compute token overlap
        detected_title = cls.extract_visible_listing_title(screen_elements)
        if not detected_title:
            # Fallback to general screen text overlap
            overlap_count = sum(1 for t in target_tokens if t in all_screen_text)
            overlap_ratio = overlap_count / max(len(target_tokens), 1)
            if overlap_ratio >= 0.4:
                return ScreenReconciliationResult(
                    status=ReconciliationStatus.MATCH,
                    target_title=target_title,
                    confidence=overlap_ratio,
                    details=f"Target keywords verified in listing screen ({overlap_count}/{len(target_tokens)} tokens)."
                )
            return ScreenReconciliationResult(
                status=ReconciliationStatus.UNKNOWN,
                target_title=target_title,
                details="Product screen active, but specific listing title could not be isolated."
            )

        detected_tokens = set(
            w for w in re.sub(r"[^\w\s]", " ", detected_title.lower()).split()
            if len(w) > 2 and w not in cls.STOP_WORDS
        )

        overlap = target_tokens.intersection(detected_tokens)
        overlap_ratio = len(overlap) / max(len(target_tokens), 1)

        if overlap_ratio >= 0.35 or len(overlap) >= 3:
            return ScreenReconciliationResult(
                status=ReconciliationStatus.MATCH,
                target_title=target_title,
                detected_title=detected_title,
                confidence=min(1.0, overlap_ratio + 0.3),
                details=f"Live screen title matches target item: '{detected_title[:40]}...'"
            )

        # 4. Mismatch detection: screen is on a product listing, but title is clearly different!
        logger.warning(
            f"⚠️ Screen Reconciliation MISMATCH: target='{target_title[:35]}' vs visible='{detected_title[:35]}'"
        )
        return ScreenReconciliationResult(
            status=ReconciliationStatus.MISMATCH,
            target_title=target_title,
            detected_title=detected_title,
            confidence=0.9,
            details=f"User is currently viewing a different product on phone: '{detected_title}'."
        )
