"""Universal Category Metadata Inspector & Conversational Discovery Consultant.

100% Dynamic & Category-Agnostic Architecture:
1. Universal buying toggle extraction (Free Shipping, Returns, Condition, Buy It Now).
2. Dynamic umbrella activity detection for ANY sport, hobby, or domain.
3. Category-Aware Taxonomy Dynamic Grounding for prerequisite fit & compatibility.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


# Deprecated compatibility exports; empty to prevent hardcoded overrides
COMPATIBILITY_CATEGORY_RULES: Dict[str, Dict[str, Any]] = {}
UMBRELLA_ACTIVITY_RULES: Dict[str, Dict[str, Any]] = {}

# Universal constraint signals (budget/specs) that make a query actionable
# so no prerequisite question may gatekeep it. Token semantics only -- never
# category, brand or product data.
ESSENTIAL_CONSTRAINT_SIGNAL = re.compile(
    r"[$£€¥₹₩₽₪₫]\s*\d|\b(?:budget|afford)\b"
    r"|\b(?:under|below|above|up to|less than|more than|at least)\s*[$£€¥₹₩₽₪₫]?\s*\d"
    r"|\b\d+(?:\.\d+)?\s*(?:gb|tb|mb|kb|in|inch|inches|\"|hz|khz|mhz|ghz|w|watt|watts|kw|v|volt|volts|a|amp|amps|mah|ah|wh|kwh|hp|cc|rpm|psi|bar|l|liter|liters|ml|oz|fl\s*oz|lb|lbs|pound|pounds|kg|g|mg|mm|cm|m|ft|feet|yd|yards|pixels?|mp|k|4k|8k|fps|db|dpi|cal|kcal|count|pack|pcs|piece|pieces|ton|tons?|btu)\b",
    re.I,
)

# Universal filler tokens shared by value-noun grounding; never category data.
VALUE_STOPWORDS = {"the", "and", "for", "with", "type"}


class UniversalCategoryInspector:
    """Universal Inspector & Conversational Discovery Consultant."""

    @classmethod
    def extract_toggles(cls, query: str) -> Dict[str, Any]:
        """
        Extracts universal buying toggles from user query:
        - free_shipping: Free Shipping
        - free_returns: Free Returns / Returns Accepted
        - condition_new: Brand New Only
        - condition_refurbished: Certified / Like New Refurbished
        - buy_it_now: Buy It Now only (no auctions)
        """
        q_low = (query or "").lower()
        toggles: Dict[str, Any] = {}

        if re.search(r"\b(?:free\s+shipping|free\s+delivery|free\s+postage)\b", q_low):
            toggles["free_shipping"] = True

        if re.search(r"\b(?:free\s+returns?|returns?\s+accepted)\b", q_low):
            toggles["returns_accepted"] = True

        if re.search(r"\b(?:brand\s+new|new\s+only|unopened|sealed|new\s+with\s+tags|new\s+in\s+box)\b", q_low):
            toggles["condition"] = "NEW"

        if re.search(r"\b(?:refurbished|like\s+new|certified\s+refurbished|seller\s+refurbished|reconditioned|remanufactured)\b", q_low):
            toggles["condition"] = "REFURBISHED"

        if re.search(r"\b(?:pre[-\s]*owned|used|second[-\s]*hand)\b", q_low):
            toggles["condition"] = "USED"

        if re.search(r"\b(?:open[-\s]*box)\b", q_low):
            toggles["condition"] = "OPEN_BOX"

        if re.search(r"\b(?:buy\s+it\s+now|fixed\s+price|no\s+auctions?)\b", q_low):
            toggles["buying_format"] = "FIXED_PRICE"

        return toggles

    @classmethod
    def inspect_umbrella_activity(cls, query: str) -> Optional[Dict[str, Any]]:
        """
        Universal detection for umbrella queries across ANY sport, hobby, or domain.
        e.g. 'equipment for playing badminton', 'camping gear', 'cricket kit', 'woodworking tools'.
        """
        q_low = (query or "").lower().strip()
        UMBRELLA_WORDS = r"\b(?:equipment|gear|accessories|supplies|kit|tools|stuff|items\s+for|products\s+for)\b"
        has_umbrella_word = bool(re.search(UMBRELLA_WORDS, q_low))
        if not has_umbrella_word:
            return None

        m = re.search(r"\b(?:equipment|gear|accessories|supplies|kit|tools)\s+(?:for|to\s+play|to\s+use)\s+([a-zA-Z\s]+)", q_low) or \
            re.search(r"\b([a-zA-Z\s]+?)\s+(?:equipment|gear|accessories|supplies|kit|tools)\b", q_low)
        if m:
            target_act = m.group(1).strip()
            target_act = re.sub(r"^(?:playing|doing|making|some)\s+", "", target_act).strip()
            if len(target_act) > 2 and target_act not in {"my", "the", "a", "an", "all", "sale"}:
                speech = f"For {target_act.title()}, I can help you find the right equipment. What specific gear or item are you looking for?"
                chips = [f"{target_act.title()} Starter Set", f"{target_act.title()} Accessories", "Top Rated", "Show All Options"]
                return {
                    "speech_response": speech,
                    "suggested_chips": chips,
                    "consultation_mode": "CATEGORY_DISCOVERY",
                    "is_interview": True,
                    "interview_category": target_act,
                    "interview_stage": "umbrella_activity",
                    "pending_slot": {
                        "slot_type": "umbrella_activity",
                        "field": "product_type",
                        "question": speech,
                        "offered_options": chips
                    }
                }
        return None

    @classmethod
    def resolve_umbrella_followup(cls, activity: str, user_reply: str) -> Optional[str]:
        """Resolves user's followup answer into a concrete product search string dynamically."""
        act_low = (activity or "").lower().strip()
        r_low = (user_reply or "").lower().strip()
        clean_rep = re.sub(r"\b(?:i\s*want|i\s*need|show\s*me|give\s*me|looking\s*for|a|an|the|some)\b", "", r_low).strip()
        if clean_rep:
            if act_low not in clean_rep:
                return f"{act_low} {clean_rep}"
            return clean_rep
        return None

    @classmethod
    def requires_prerequisite_guidance(
        cls,
        category: str,
        user_query: str,
        current_aspects: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Universal Dynamic Taxonomy Grounding for ANY eBay category.
        Checks if the category requires prerequisite fit/size/type dimensions before a blind search.
        Uses live eBay category metadata and required aspects without hardcoding.
        """
        cat_low = f"{(category or '').lower()} {(user_query or '').lower()}"
        q_low = str(user_query or "").lower()

        # Essential-constraint guard: a stated budget or explicit specification
        # already makes the query actionable; no prerequisite question may gatekeep it.
        if ESSENTIAL_CONSTRAINT_SIGNAL.search(q_low):
            return None

        # Check for umbrella activity inquiries (e.g. 'equipment for playing badminton', 'camping gear')
        umbrella_res = cls.inspect_umbrella_activity(cat_low)
        if umbrella_res:
            return umbrella_res

        # Universal Dynamic Taxonomy Grounding for ANY eBay Category
        from backend.ebay.category_resolver import CategoryResolver
        from backend.ebay.aspect_discovery import AspectDiscovery

        cat_id = str(category_id) if category_id else None
        if not cat_id:
            resolved_id, _, _ = CategoryResolver.resolve_category_sync(category or user_query)
            if resolved_id:
                cat_id = str(resolved_id)

        if not cat_id:
            return None

        cat_aspects = AspectDiscovery.get_aspects_for_category_sync(cat_id)
        if not cat_aspects:
            return None

        # Prerequisite dimensions are grounded in the discovered taxonomy:
        # eBay-required aspects rank first, then eBay's declared aspect order.
        ranked = sorted(
            cat_aspects,
            key=lambda a: not bool(
                (a.get("aspectConstraint") or {}).get("aspectRequired")
                or str((a.get("aspectConstraint") or {}).get("aspectMode", "")).upper() == "REQUIRED"
            ),
        )

        def _value_nouns(value: str) -> List[str]:
            return [w for w in re.findall(r"[a-z]{3,}", value.lower()) if w not in VALUE_STOPWORDS]

        primary_aspect = None
        for aspect in ranked:
            asp_name = str(aspect.get("localizedAspectName", ""))
            if not asp_name or asp_name in (current_aspects or {}):
                continue
            raw_vals = [v.get("localizedValue", "") for v in aspect.get("aspectValues", []) if v.get("localizedValue")]
            clean_vals = [v for v in raw_vals if not any(c in v for c in ["3D", "Other", "Unknown", "Does Not Apply"])][:5]
            if not clean_vals:
                continue
            if len(clean_vals) < 2:
                continue
            primary_aspect = (asp_name, clean_vals)
            break

        if not primary_aspect:
            return None

        asp_name, clean_vals = primary_aspect

        # Compute distinguishing tokens across candidate values
        token_doc_counts: Dict[str, int] = {}
        for v in clean_vals:
            for w in set(re.findall(r"[a-zA-Z0-9]{3,}", v.lower())):
                token_doc_counts[w] = token_doc_counts.get(w, 0) + 1

        distinguishing_tokens = [
            w for v in clean_vals
            for w in re.findall(r"[a-zA-Z0-9]{3,}", v.lower())
            if token_doc_counts.get(w, 0) < len(clean_vals) and w not in VALUE_STOPWORDS
        ]

        # If user already specified any distinguishing token from the aspect values, skip prerequisite question
        if any(w in q_low for w in distinguishing_tokens):
            return None

        opts_formatted = ", ".join(clean_vals[:-1]) + f", or {clean_vals[-1]}" if len(clean_vals) > 1 else clean_vals[0]
        q_display = category or "this product"
        speech = f"For {q_display}, which {asp_name.lower()} do you prefer (such as {opts_formatted})?"
        chips = [f"{v}" for v in clean_vals[:4]] + ["Free Shipping Only"]

        return {
            "speech_response": speech,
            "suggested_chips": chips[:5],
            "consultation_mode": "CATEGORY_DISCOVERY",
            "is_interview": True,
            "interview_category": category,
            "interview_stage": "prerequisite_fit",
            "pending_slot": {
                "slot_type": "prerequisite_fit",
                "field": asp_name,
                "question": speech,
                "offered_options": clean_vals,
            }
        }

    @classmethod
    def extract_prerequisite_aspects(
        cls,
        category: str,
        user_reply: str,
        category_id: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """Extracts prerequisite aspect values dynamically using live taxonomy compiler."""
        from backend.ebay.aspect_compiler import AspectConstraintCompiler
        return AspectConstraintCompiler.compile_aspects(
            user_reply,
            category_name=category,
            category_id=category_id,
        )
