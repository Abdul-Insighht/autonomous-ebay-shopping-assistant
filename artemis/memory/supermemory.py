import time
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger
from artemis.memory.database import db_manager

logger = get_logger("supermemory")

class SuperMemoryManager:
    """SuperMemory: Cross-Session Shopper Persona & Long-Term Preferences Store."""
    
    DEFAULT_PERSONA = {}
    
    @classmethod
    def get_shopper_persona(cls, user_id: str = "default_user") -> Dict[str, Any]:
        saved = db_manager.get_persona(user_id)
        if saved and (saved.get("_provenance") or {}).get("source") == "user_update":
            return saved
        return cls.DEFAULT_PERSONA.copy()

    @classmethod
    def update_shopper_persona(cls, user_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        persona = cls.get_shopper_persona(user_id)
        persona.update(updates)
        persona["_provenance"] = {"source": "user_update"}
        db_manager.save_persona(user_id, persona)
        logger.info(f"Updated SuperMemory persona for user '{user_id}': {persona}")
        return persona

    @classmethod
    def augment_constraints(cls, constraints: Dict[str, Any], user_id: str = "default_user") -> Dict[str, Any]:
        """Expose saved preferences without converting them into hard filters.

        Both the legacy persona store and the persistent ``user_preferences``
        table are read-only inputs here. A one-off task budget never becomes a
        permanent preference because this method only reads memory; task
        constraints are never written back as preferences.
        """
        persona = cls.get_shopper_persona(user_id)
        result = dict(constraints)
        if persona:
            result["saved_preferences"] = persona
        try:
            from backend.memory.user_preferences import get_relevant_preferences

            preferences = get_relevant_preferences(user_id)
            if preferences:
                result["long_term_preferences"] = [p.to_dict() for p in preferences]
        except Exception:
            logger.debug("Long-term preference retrieval notice", exc_info=True)
        return result

    @classmethod
    def filter_cached_evidence(
        cls,
        intent_id: str,
        query_text: str = "",
        selected_category: Optional[str] = None,
        max_price: Optional[float] = None,
        min_price: Optional[float] = None,
        brand: Optional[str] = None,
        conditions: Optional[List[str]] = None,
        free_shipping_only: bool = False,
        free_shipping: bool = False,
        returns_accepted: bool = False,
        buying_option: Optional[List[str]] = None,
        item_location: Optional[str] = None,
        aspect_filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Filters cached search evidence listings in memory (<5ms fast-path) without network API calls."""
        evidence = db_manager.get_search_evidence(intent_id)
        if not evidence or not evidence.get("cached_items"):
            return []

        from artemis.ebay.validator import ItemValidator

        check: Dict[str, Any] = {
            "search_query": query_text or evidence.get("search_query", ""),
            "category_id": selected_category,
            "price_max": max_price,
            "price_min": min_price,
            "brand": brand,
            "conditions": conditions or [],
            "free_shipping": bool(free_shipping_only or free_shipping),
            "returns_accepted": bool(returns_accepted),
            "buying_option": buying_option or [],
            "item_location": item_location,
            "aspect_filters": aspect_filters or {},
            "search_evidence": evidence,
        }

        filtered = []
        for it in evidence["cached_items"]:
            try:
                passed, _reasons, _card = ItemValidator.validate_item(dict(it), check)
            except Exception:
                passed = False
            if passed:
                filtered.append(it)

        return filtered

    # ------------------------------------------------------------------
    # Cache-first refinement (no network): narrow the already-retrieved
    # Stage 4 evidence instead of re-running Stages 1-4 for every follow-up.
    # ------------------------------------------------------------------
    CACHE_TTL_SECONDS = 900  # prices/stock drift; stale evidence goes live again
    CACHE_SCHEMA_VERSION = "v2"

    @staticmethod
    def _norm_values(values: Any) -> List[str]:
        vals = values if isinstance(values, list) else [values]
        return sorted(str(v).strip().lower() for v in vals if v not in (None, ""))

    @classmethod
    def build_cache_key(cls, constraints: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieval-defining fields: if any of these change, eBay must be queried again."""
        from artemis.core.config import settings
        from backend.ebay.catalog_intelligence import marketplace_currency

        b_val = constraints.get("brand") or constraints.get("preferred_brand")
        if not b_val and isinstance(constraints.get("aspect_filters"), dict):
            b_list = constraints["aspect_filters"].get("Brand") or constraints["aspect_filters"].get("brand")
            if b_list:
                b_val = b_list[0] if isinstance(b_list, list) else b_list
        mkt = str(constraints.get("marketplace") or constraints.get("marketplace_id") or getattr(settings, "EBAY_MARKETPLACE", "EBAY_US") or "EBAY_US").strip().upper()
        curr = str(constraints.get("currency") or marketplace_currency(mkt)).strip().upper()
        loc = str(constraints.get("locale") or "").strip().lower()
        return {
            "schema_version": cls.CACHE_SCHEMA_VERSION,
            "marketplace": mkt,
            "currency": curr,
            "locale": loc,
            "query": str(constraints.get("search_query") or "").strip().lower(),
            "category_id": str(constraints.get("category_id") or ""),
            "conditions": cls._norm_values(constraints.get("conditions") or []),
            "buying_option": cls._norm_values(constraints.get("buying_option") or []),
            "item_location": str(constraints.get("item_location") or "").strip().lower(),
            "price_max": constraints.get("price_max"),
            "price_min": constraints.get("price_min"),
            "brand": str(b_val or "").strip().lower(),
            "free_shipping": bool(constraints.get("free_shipping")),
            "returns_accepted": bool(constraints.get("returns_accepted")),
            "aspects": {str(k).lower(): cls._norm_values(v) for k, v in (constraints.get("aspect_filters") or {}).items()},
        }

    @classmethod
    def is_valid_narrowing(cls, old: Dict[str, Any], new: Dict[str, Any]) -> bool:
        """Determines if 'new' constraints strictly narrow or preserve the 'old' retrieved window."""
        # 0. Retrieval context must match (schema_version, marketplace, currency, locale)
        for ctx_key in ("schema_version", "marketplace", "currency", "locale"):
            if str(old.get(ctx_key) or "") != str(new.get(ctx_key) or ""):
                return False

        # 1. Base query must match
        if old.get("query") != new.get("query"):
            return False

        # 2. Category: match or narrowing from unconstrained (removing category widens -> invalid)
        old_cat = str(old.get("category_id") or "").strip()
        new_cat = str(new.get("category_id") or "").strip()
        if old_cat and new_cat != old_cat:
            return False

        # 3. Price max: can only tighten or stay same (cannot widen beyond retrieved window)
        old_max = old.get("price_max")
        new_max = new.get("price_max")
        if old_max is not None and (new_max is None or float(new_max) > float(old_max)):
            return False

        # 4. Price min: can only tighten or stay same (cannot widen below retrieved window)
        old_min = old.get("price_min")
        new_min = new.get("price_min")
        if old_min is not None and (new_min is None or float(new_min) < float(old_min)):
            return False

        # 5. Conditions: can narrow from unconstrained or be subset (removing condition widens -> invalid)
        old_conds = set(old.get("conditions") or [])
        new_conds = set(new.get("conditions") or [])
        if old_conds and (not new_conds or not new_conds.issubset(old_conds)):
            return False

        # 6. Buying option: can narrow from unconstrained or be subset (removing widens -> invalid)
        old_bo = set(old.get("buying_option") or [])
        new_bo = set(new.get("buying_option") or [])
        if old_bo and (not new_bo or not new_bo.issubset(old_bo)):
            return False

        # 7. Item location: match or narrowing from unconstrained (removing widens -> invalid)
        old_loc = str(old.get("item_location") or "").strip().lower()
        new_loc = str(new.get("item_location") or "").strip().lower()
        if old_loc and new_loc != old_loc:
            return False

        # 8. Brand: match or narrowing from unconstrained (removing widens -> invalid)
        old_b = str(old.get("brand") or "").strip().lower()
        new_b = str(new.get("brand") or "").strip().lower()
        if old_b and new_b != old_b:
            return False

        # 9. Free shipping & returns accepted: cannot broaden by removing a previously required toggle
        if old.get("free_shipping") and not new.get("free_shipping"):
            return False
        if old.get("returns_accepted") and not new.get("returns_accepted"):
            return False

        # 10. Existing aspects must not be changed (new aspects added is valid narrowing)
        for name, values in (old.get("aspects") or {}).items():
            if new.get("aspects", {}).get(name) != values:
                return False

        return True

    @classmethod
    def try_cached_refinement(cls, constraints: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Return a Stage 4-compatible result built from cached evidence, or None to go live.

        Only *narrowing* follow-ups are served from cache (same query/category/condition,
        equal-or-tighter price window, existing aspects kept, new aspects added). Anything
        that could widen the candidate set returns None so eBay is queried again.
        """
        intent_id = constraints.get("intent_id")
        if not intent_id:
            return None
        evidence = db_manager.get_search_evidence(intent_id)
        if not evidence or not evidence.get("cached_items"):
            return None
        if time.time() - float(evidence.get("created_at") or 0) > cls.CACHE_TTL_SECONDS:
            return None
        meta = (evidence.get("deals") or {}).get("cache_meta") or {}
        old = meta.get("cache_key")
        if not old:
            return None
        new = cls.build_cache_key(constraints)

        if not cls.is_valid_narrowing(old, new):
            return None

        from artemis.ebay.validator import ItemValidator
        from artemis.ebay.ranker import ItemRanker

        check = dict(constraints)
        if "search_evidence" not in check:
            check["search_evidence"] = evidence

        kept, dropped = [], []
        for it in evidence["cached_items"]:
            try:
                passed, _reasons, _card = ItemValidator.validate_item(dict(it), check)
            except Exception:
                passed = False
            (kept if passed else dropped).append(it)
        if not kept:
            return None  # nothing left locally -> let live search decide

        ranked = ItemRanker.rank_items(kept, constraints)
        result = dict(meta.get("result_meta") or {})
        result.update({
            "items": ranked,
            "raw_count": len(evidence["cached_items"]),
            "verified_count": len(ranked),
            "unconfirmed_items": [],
            "rejected_items": [{"item_id": d.get("itemId"), "reasons": ["Narrowed locally from cached evidence"]} for d in dropped],
            "latency_ms": 0.0,
            "from_cache": True,
        })
        return result

supermemory = SuperMemoryManager()
