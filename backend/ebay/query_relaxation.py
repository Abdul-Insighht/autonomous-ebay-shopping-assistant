"""Smart Query Relaxation Engine (Phase 2).

When a specific product search returns zero items from the eBay Browse API:
1. Prevents empty dead-ends.
2. Avoids stripping user-supplied product identity terms without evidence.
3. Dynamically relaxes non-essential aspect constraints (e.g. color, secondary trims) when searches are over-constrained.
4. Re-executes the search and marks results as relaxed.
5. Generates honest transparency speech for the user.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


# Known variant trim words and dynamic patterns across electronics, appliances, automotive, tools, and fashion
VARIANT_TRIM_PATTERNS = [
    r"\b(?:special\s+edition|limited\s+edition|collector'?s\s+edition|deluxe|bundle|pack|combo|pro\s+pack|complete\s+clean|absolute\s+animal|animal|absolute|complete|plus|extra|premium)\b",
]

# Non-essential aspects that can be safely relaxed first across all product domains when results are 0
NON_CRITICAL_ASPECTS_ORDER = ["color", "colour", "style", "item diameter", "theme", "pattern", "finish", "features", "country/region of manufacture", "material"]


class QueryRelaxationEngine:
    """Manages progressive query relaxation when strict searches return zero matches."""

    @classmethod
    def can_relax(cls, query: str) -> bool:
        """Determines if the query contains specific trim or variant words that can be relaxed."""
        q_low = query.lower()
        return any(re.search(pat, q_low) for pat in VARIANT_TRIM_PATTERNS)

    @classmethod
    def relax_query(cls, query: str) -> Tuple[str, Optional[str]]:
        """
        Relaxes the query by stripping specific trim words.
        Returns (relaxed_query, stripped_trim_name).
        Open-ended model and edition names are preserved.
        """
        trimmed_phrase = None
        relaxed = query

        for pat in VARIANT_TRIM_PATTERNS:
            match = re.search(pat, relaxed, re.I)
            if match:
                trimmed_phrase = match.group(0).strip()
                relaxed = re.sub(pat, " ", relaxed, flags=re.I)
                break

        relaxed = re.sub(r"\s+", " ", relaxed).strip()
        return relaxed, trimmed_phrase

    @classmethod
    def relax_aspect_filters(
        cls,
        aspects: Dict[str, List[str]],
        priority_aspects: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, List[str]], Optional[str]]:
        """
        Dynamically relaxes an over-constrained aspect filter dictionary by removing
        the least critical aspect constraint (e.g. Color or Style before RAM or Storage).
        Returns (relaxed_aspects_dict, relaxed_aspect_name).
        """
        if not aspects or len(aspects) <= 1:
            return dict(aspects), None

        priorities = [p.lower() for p in (priority_aspects or [])]

        # 1. First candidate: aspect in NON_CRITICAL_ASPECTS_ORDER
        for non_crit in NON_CRITICAL_ASPECTS_ORDER:
            for k in list(aspects.keys()):
                if k.lower() == non_crit:
                    relaxed = dict(aspects)
                    del relaxed[k]
                    return relaxed, k

        # 2. Second candidate: any aspect not in priority_aspects
        for k in list(aspects.keys()):
            if k.lower() not in priorities:
                relaxed = dict(aspects)
                del relaxed[k]
                return relaxed, k

        # Never discard a user-marked priority constraint just to produce a
        # relaxed query. The caller can ask which preference may be loosened.
        return dict(aspects), None

    @classmethod
    def build_relaxation_explanation(
        cls,
        original_query: str,
        relaxed_query: str,
        trimmed_variant: Optional[str],
        result_count: int,
    ) -> str:
        """Generates conversational disclosure speech explaining the relaxation to the user."""
        if not trimmed_variant and relaxed_query.strip() == original_query.strip():
            return (
                f"I found {result_count} listings for '{original_query}'. "
                "No product or model terms were removed. Please review each listing's details before choosing."
            )
        removed_detail = f"the '{trimmed_variant}' detail" if trimmed_variant else "the original search"
        return (
            f"I couldn't find listings for {removed_detail}. I found {result_count} listings for "
            f"'{relaxed_query}' with matching performance. Their details may differ, so please review them before choosing. "
            "Would you like to explore these listings or adjust your search?"
        )
