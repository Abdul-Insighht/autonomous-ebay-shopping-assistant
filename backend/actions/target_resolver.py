import re
from typing import Any, Dict, List, Optional

class TargetResolver:
    """
    Resolves target item from candidates based on natural language expressions.
    Follows deterministic priority order:
    1. Exact itemId match
    2. Exact URL match
    3. Price comparative references (cheapest, cheaper one, most expensive)
    4. Spatial relative references (below X, above X)
    5. Ordinal position (first, 1st, second, 2nd, etc.)
    6. Exact/strong title or brand/model match
    7. Attribute match (color, capacity, etc.)
    8. Active item references ('this one', 'current one')
    Never falls back blindly to candidates[0] on ambiguity.
    """

    @classmethod
    def resolve_item(
        cls,
        prompt: str,
        candidates: List[Dict[str, Any]],
        currently_selected: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        if not candidates:
            return currently_selected

        p_clean = prompt.strip()
        p_lower = p_clean.lower()

        # 1. Exact ItemId match
        for c in candidates:
            c_id = str(c.get("itemId") or c.get("item_id") or "")
            if c_id and c_id.lower() in p_lower:
                return c

        # 2. Exact URL match
        for c in candidates:
            c_url = str(c.get("itemWebUrl") or c.get("url") or "")
            if c_url and c_url.lower() in p_lower:
                return c

        # 3. Price comparative references ("cheaper one", "cheapest", "most expensive")
        if any(k in p_lower for k in ["cheaper", "cheapest", "lowest price", "least expensive"]):
            def _extract_price(it):
                p = it.get("price")
                if isinstance(p, dict):
                    return float(p.get("value", 999999.0))
                try:
                    return float(re.sub(r"[^\d.]", "", str(p)))
                except (ValueError, TypeError):
                    return 999999.0

            sorted_candidates = sorted(candidates, key=_extract_price)
            return sorted_candidates[0] if sorted_candidates else None

        if any(k in p_lower for k in ["expensive", "priciest", "highest price", "most expensive"]):
            def _extract_price_max(it):
                p = it.get("price")
                if isinstance(p, dict):
                    return float(p.get("value", 0.0))
                try:
                    return float(re.sub(r"[^\d.]", "", str(p)))
                except (ValueError, TypeError):
                    return 0.0

            sorted_candidates = sorted(candidates, key=_extract_price_max, reverse=True)
            return sorted_candidates[0] if sorted_candidates else None

        # 3B. Rating and Seller Feedback references ("highest rated", "top rated", "best seller")
        if any(k in p_lower for k in ["highest rated", "best rated", "top rated seller", "highest feedback", "top rated"]):
            def _extract_rating(it):
                seller = it.get("seller", {})
                pct = float(seller.get("feedbackPercentage", 0.0))
                score = int(seller.get("feedbackScore", 0))
                return (pct, score)

            sorted_by_rating = sorted(candidates, key=_extract_rating, reverse=True)
            return sorted_by_rating[0] if sorted_by_rating else None

        # 4. Spatial relative reference ("below X", "above X", "after X")
        below_match = re.search(r"\b(below|under|beneath|after)\s+(?:the\s+)?([a-z0-9\s]+)", p_lower)
        if below_match:
            anchor = below_match.group(2).strip()
            anchor_words = [w for w in anchor.split() if w not in {"the", "one", "item", "product"}]
            anchor_idx = -1
            for idx, c in enumerate(candidates):
                c_title = c.get("title", "").lower()
                if all(w in c_title for w in anchor_words):
                    anchor_idx = idx
                    break
            if anchor_idx != -1 and anchor_idx + 1 < len(candidates):
                return candidates[anchor_idx + 1]

        above_match = re.search(r"\b(above|over|before)\s+(?:the\s+)?([a-z0-9\s]+)", p_lower)
        if above_match:
            anchor = above_match.group(2).strip()
            anchor_words = [w for w in anchor.split() if w not in {"the", "one", "item", "product"}]
            anchor_idx = -1
            for idx, c in enumerate(candidates):
                c_title = c.get("title", "").lower()
                if all(w in c_title for w in anchor_words):
                    anchor_idx = idx
                    break
            if anchor_idx != -1 and anchor_idx - 1 >= 0:
                return candidates[anchor_idx - 1]

        # 5. Ordinal position ("first", "second", "third", "1st", "2nd", etc.)
        # Note: Do NOT match bare 'one' or 'two' as ordinals to prevent clashing with 'cheaper one' or 'black one'
        ord_map = {
            "first": 1, "1st": 1, "number 1": 1, "top": 1,
            "second": 2, "2nd": 2, "number 2": 2,
            "third": 3, "3rd": 3, "number 3": 3,
            "fourth": 4, "4th": 4, "number 4": 4,
            "fifth": 5, "5th": 5, "number 5": 5,
        }
        for word, pos in ord_map.items():
            if re.search(r"\b" + re.escape(word) + r"\b", p_lower):
                if 1 <= pos <= len(candidates):
                    return candidates[pos - 1]

        # 6. Keyword / Brand / Model match
        tokens = [
            t for t in re.sub(r"[^\w\s]", " ", p_lower).split()
            if len(t) > 2 and t not in {
                "open", "show", "this", "that", "product", "item", "want",
                "select", "choose", "the", "with", "for", "please", "one"
            }
        ]
        if tokens:
            matches = []
            for c in candidates:
                title_lower = c.get("title", "").lower()
                matched_count = sum(1 for t in tokens if t in title_lower)
                if matched_count == len(tokens):
                    matches.append((matched_count, c))
                elif len(tokens) > 1 and matched_count >= len(tokens) * 0.7:
                    matches.append((matched_count, c))

            if len(matches) == 1:
                return matches[0][1]
            elif len(matches) > 1:
                # Ambiguous: multiple items match the query criteria
                # Do NOT guess candidate[0]
                return None

        # 7. Conversational reference to currently selected item
        if any(k in p_lower for k in ["this one", "that one", "current one", "selected item", "this"]):
            if currently_selected:
                return currently_selected

        # No deterministic match found — return None to allow conversational clarification
        return None
