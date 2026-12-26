import re
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger
from backend.ebay.taxonomy_client import TaxonomyClient

logger = get_logger("aspect_discovery")

# Retained for backward compatibility with external imports;
# resolution is now dynamically driven by category taxonomy grounding.
COLLOQUIAL_ASPECT_MAP: Dict[str, List[str]] = {}

INVALID_BRAND_PLACEHOLDERS = {
    "unbranded",
    "unbranded/generic",
    "generic",
    "does not apply",
    "not applicable",
    "n/a",
    "na",
    "none",
    "no brand",
    "unknown",
    "other",
    "custom",
    "assorted",
    "various",
    "see description",
}

AUTOMOTIVE_ONLY_BRANDS: set[str] = set()  # Brand validity comes from category taxonomy.

class AspectDiscovery:
    """Discovers eBay item aspects for any category dynamically at runtime."""

    @classmethod
    def get_aspects_for_category_sync(cls, category_id: str, marketplace: str = "EBAY_US") -> List[Dict[str, Any]]:
        """Synchronously retrieves category aspects from in-memory cache, Redis, or durable DB store, falling back to offline taxonomy."""
        return TaxonomyClient.get_aspects_sync(category_id, marketplace)

    @classmethod
    def get_aspect_names_sync(cls, category_id: str, marketplace: str = "EBAY_US") -> List[str]:
        """Synchronously returns list of localized aspect names supported by category."""
        aspects = cls.get_aspects_for_category_sync(category_id, marketplace)
        return [a.get("localizedAspectName", "") for a in aspects if a.get("localizedAspectName")]

    @classmethod
    def resolve_canonical_aspect_name_sync(
        cls,
        category_id: str,
        user_field: str,
        marketplace: str = "EBAY_US"
    ) -> Optional[str]:
        """
        Synchronously maps a user constraint field to the exact eBay localizedAspectName
        supported by this specific category using dynamic category-aware grounding.
        """
        available_names = cls.get_aspect_names_sync(category_id, marketplace)
        if not available_names:
            return None

        available_lower = {name.lower(): name for name in available_names}

        field_clean = user_field.strip()
        field_lower = field_clean.lower().replace("_", " ")
        if field_lower in available_lower:
            return available_lower[field_lower]

        user_tokens = set(re.findall(r"\w+", field_lower))
        if not user_tokens:
            return None

        best_aspect = None
        best_score = 0.0

        for cand_lower, orig in available_lower.items():
            cand_tokens = set(re.findall(r"\w+", cand_lower))
            if not cand_tokens:
                continue

            common = cand_tokens.intersection(user_tokens)
            if common:
                jaccard = len(common) / len(cand_tokens.union(user_tokens))
                subset_bonus = 0.3 if common == cand_tokens or common == user_tokens else 0.0
                score = jaccard + subset_bonus
                if score > best_score:
                    best_score = score
                    best_aspect = orig

        if best_aspect and best_score >= 0.25:
            return best_aspect

        return None

    @classmethod
    def get_category_aspect_values_sync(
        cls,
        category_id: str,
        aspect_name: str,
        marketplace: str = "EBAY_US"
    ) -> List[str]:
        """Synchronously returns the official allowed aspect values for an aspect in a category."""
        aspects = cls.get_aspects_for_category_sync(category_id, marketplace)
        canonical = aspect_name.lower().strip()
        for a in aspects:
            if str(a.get("localizedAspectName", "")).lower() == canonical:
                return [v.get("localizedValue", "") for v in a.get("aspectValues", []) if v.get("localizedValue")]
        return []

    @classmethod
    async def get_aspects_for_category(cls, category_id: str, marketplace: str = "EBAY_US") -> List[Dict[str, Any]]:
        """Retrieves full aspect definitions for a given category."""
        return await TaxonomyClient.get_item_aspects_for_category(category_id, marketplace)

    @classmethod
    async def get_aspect_names(cls, category_id: str, marketplace: str = "EBAY_US") -> List[str]:
        """Returns list of localized aspect names supported by category."""
        aspects = await cls.get_aspects_for_category(category_id, marketplace)
        return [a.get("localizedAspectName", "") for a in aspects if a.get("localizedAspectName")]

    @classmethod
    async def resolve_canonical_aspect_name(
        cls,
        category_id: str,
        user_field: str,
        marketplace: str = "EBAY_US"
    ) -> Optional[str]:
        """
        Maps a user constraint field (e.g. 'RAM Size', 'ram', 'screen_size', 'color') to the
        exact eBay localizedAspectName supported by this specific category using dynamic
        category-aware grounding instead of hardcoded substring matching.
        """
        available_names = await cls.get_aspect_names(category_id, marketplace)
        if not available_names:
            return None

        available_lower = {name.lower(): name for name in available_names}

        # 1. Direct exact or normalized match
        field_clean = user_field.strip()
        field_lower = field_clean.lower().replace("_", " ")
        if field_lower in available_lower:
            return available_lower[field_lower]

        # 2. Tokenized Category-Aware Grounding (Word-boundary matching without substring collisions)
        user_tokens = set(re.findall(r"\w+", field_lower))
        if not user_tokens:
            return None

        # Score candidates by whole-word token overlap
        best_aspect = None
        best_score = 0.0

        for cand_lower, orig in available_lower.items():
            cand_tokens = set(re.findall(r"\w+", cand_lower))
            if not cand_tokens:
                continue

            common = cand_tokens.intersection(user_tokens)
            if common:
                jaccard = len(common) / len(cand_tokens.union(user_tokens))
                subset_bonus = 0.3 if common == cand_tokens or common == user_tokens else 0.0
                score = jaccard + subset_bonus
                if score > best_score:
                    best_score = score
                    best_aspect = orig

        if best_aspect and best_score >= 0.25:
            return best_aspect

        return None

    @classmethod
    async def get_category_aspect_values(
        cls,
        category_id: str,
        aspect_name: str,
        marketplace: str = "EBAY_US"
    ) -> List[str]:
        """Returns the official allowed aspect values for an aspect in a category dynamically from Taxonomy."""
        aspects = await cls.get_aspects_for_category(category_id, marketplace)
        canonical = aspect_name.lower().strip()
        for a in aspects:
            if str(a.get("localizedAspectName", "")).lower() == canonical:
                return [v.get("localizedValue", "") for v in a.get("aspectValues", []) if v.get("localizedValue")]
        return []

    @classmethod
    async def is_aspect_supported(cls, category_id: str, aspect_name: str, marketplace: str = "EBAY_US") -> bool:
        """Checks if an aspect is supported by the target category."""
        resolved = await cls.resolve_canonical_aspect_name(category_id, aspect_name, marketplace)
        return resolved is not None

    @classmethod
    def filter_valid_brands(cls, brands: List[str], query_context: str = "", category_id: Optional[str] = None) -> List[str]:
        """
        Purges placeholder non-brands ('Unbranded', 'Does Not Apply', 'Generic') and
        cross-domain automotive brands when the shopping context is residential/home or non-automotive.
        When category_id is provided, grounds brands dynamically against the category's taxonomy Brand aspect.
        """
        if not brands:
            return []
        ctx_low = (query_context or "").lower()
        is_automotive = False  # Do not infer brand validity from a closed vehicle/brand list.
        if category_id:
            cat_aspects = cls.get_aspects_for_category_sync(category_id)
            for a in cat_aspects:
                if str(a.get("localizedAspectName", "")).lower() == "brand":
                    allowed_brands = {str(v.get("localizedValue", "")).lower() for v in a.get("aspectValues", []) if v.get("localizedValue")}
                    if allowed_brands:
                        matched = [b for b in brands if str(b).strip().lower() in allowed_brands]
                        if matched:
                            return matched

        cleaned: List[str] = []
        seen = set()
        for b in brands:
            b_str = str(b or "").strip()
            if not b_str:
                continue
            b_low = b_str.lower()
            if b_low in INVALID_BRAND_PLACEHOLDERS:
                continue
            if b_low not in seen:
                seen.add(b_low)
                cleaned.append(b_str)
        return cleaned
