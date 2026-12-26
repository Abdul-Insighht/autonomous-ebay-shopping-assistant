"""Universal Context-Aware Shopping Decision Engine.

Decides the next conversational or transactional action for ANY product category
based on conversation history, user intent, discovered category metadata, and
missing requirements.

Implements universal decision actions:
- ASK_CLARIFICATION: When high-impact requirements (budget, compatibility, ambiguity) are missing.
- SEARCH_PRODUCTS: When sufficient requirements are available to execute a high-precision search.
- GIVE_PRODUCT_ADVICE: When user provides use case and requires expert domain guidance before search.
- COMPARE_PRODUCTS: When user asks to compare two or more options.
- REFINE_SEARCH: When user narrows or updates an existing search filter.
- SHOW_MORE_RESULTS: When user asks for more options / next page.
- SELECT_PRODUCT: When user selects a specific item (e.g. 'I want option 1', 'buy the 840 G8').
- VERIFY_LISTING: When user inquires about seller, returns, condition, or warranty.
- PREPARE_ORDER: When user moves to add to cart or checkout.
- REVIEW_CHECKOUT: When user reviews order details before final purchase.
- AWAIT_PURCHASE_CONFIRMATION: When user explicitly confirms purchase.

Mathematical Priority Formula for Missing Preferences:
    Priority(q) = w1 * Impact + w2 * Compatibility + w3 * PriceImpact + w4 * Uncertainty - w5 * Redundancy
    Where:
    - All factors (Impact, Compatibility, PriceImpact, Uncertainty) are normalized to [0.0, 1.0].
    - Redundancy penalty (R=1.0) strictly knocks the score to negative, preventing redundant questions.
    - Configurable weights default to: w1=0.30, w2=0.35, w3=0.25, w4=0.10, w5=10.0.

Dynamic Search Readiness Policy:
- Low-variance commodity goods (e.g. coffee mug, mousepad, water bottle, t-shirt) search immediately.
- Ambiguous product nouns (e.g. 'window for my home') require product type clarification first.
- Strict mechanical/sizing compatibility items (car parts, shoe sizing, laptop sleeves) require compatibility attributes.
- High financial variance items (laptops, furniture, cameras) ask approximate budget in Turn 1, then proceed to search.
- Explicit search directives ('show options', 'find deals', 'skip', 'just search') trigger immediate search.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class DecisionAction(str, Enum):
    ASK_CLARIFICATION = "ASK_CLARIFICATION"
    SEARCH_PRODUCTS = "SEARCH_PRODUCTS"
    GIVE_PRODUCT_ADVICE = "GIVE_PRODUCT_ADVICE"
    COMPARE_PRODUCTS = "COMPARE_PRODUCTS"
    REFINE_SEARCH = "REFINE_SEARCH"
    SHOW_MORE_RESULTS = "SHOW_MORE_RESULTS"
    SELECT_PRODUCT = "SELECT_PRODUCT"
    VERIFY_LISTING = "VERIFY_LISTING"
    PREPARE_ORDER = "PREPARE_ORDER"
    REVIEW_CHECKOUT = "REVIEW_CHECKOUT"
    AWAIT_PURCHASE_CONFIRMATION = "AWAIT_PURCHASE_CONFIRMATION"


class ShoppingDecisionEngine:
    """Universal Context-Aware Shopping Decision Engine."""

    # Configurable Normalized Weights for Missing Preference Priority Formula:
    # Priority(q) = W_IMPACT * I + W_COMPAT * C + W_PRICE * P + W_UNCERT * U - W_REDUNDANT * R
    W_IMPACT: float = 0.30
    W_COMPAT: float = 0.35
    W_PRICE: float = 0.25
    W_UNCERT: float = 0.10
    W_REDUNDANT: float = 10.0

    # Threshold for requiring clarification before searching
    CLARIFICATION_THRESHOLD: float = 0.40

    # Normalized attribute profiles: impact (I), compatibility risk (C), price sensitivity (P), uncertainty (U)
    # Range for all factors: 0.0 to 1.0
    NORMALIZED_ATTRIBUTE_PROFILES: Dict[str, Dict[str, float]] = {
        "budget": {"impact": 0.85, "compat": 0.10, "price_impact": 1.00, "uncertainty": 0.80},
        "use_case": {"impact": 0.80, "compat": 0.30, "price_impact": 0.50, "uncertainty": 0.70},
        "condition": {"impact": 0.60, "compat": 0.10, "price_impact": 0.65, "uncertainty": 0.50},
        "compatibility": {"impact": 0.10, "compat": 0.00, "price_impact": 0.10, "uncertainty": 0.10},
        "size": {"impact": 0.10, "compat": 0.00, "price_impact": 0.10, "uncertainty": 0.10},
        "dimensions": {"impact": 0.50, "compat": 0.20, "price_impact": 0.30, "uncertainty": 0.50},
        "material": {"impact": 0.60, "compat": 0.20, "price_impact": 0.50, "uncertainty": 0.50},
        "brand": {"impact": 0.50, "compat": 0.10, "price_impact": 0.30, "uncertainty": 0.40},
    }

    @classmethod
    def is_compatibility_critical(cls, query: str, category_id: Optional[str] = None) -> bool:
        """
        Dynamically detects whether query involves mechanical, electronic, or sizing compatibility.
        Uses relational grammar and category taxonomy rather than fixed product lists.
        """
        q = (query or "").lower()
        if re.search(r"\b(?:fits?|compatible\s+with|for\s+(?:a\s+|an\s+|my\s+|the\s+)?[a-z0-9]+)\b", q):
            return True
        if re.search(r"\b(?:replacement|parts?|spare|attachment|adapter|filter|cartridge|toner|charger|cable|battery|mount|bracket|cradle|sleeve|case|cover)\b", q):
            return True
        if category_id:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                req_aspects = AspectDiscovery.get_required_aspect_names_sync(str(category_id))
                if any(a.lower() in ("make", "model", "compatibility", "year", "size", "fitment") for a in req_aspects):
                    return True
            except Exception:
                pass
        return False

    @classmethod
    def calculate_attribute_priority(
        cls,
        attribute_name: str,
        is_already_known: bool,
        is_in_query: bool,
        category_context: Optional[str] = None,
        custom_weights: Optional[Dict[str, float]] = None,
    ) -> float:
        """
        Calculates the quantitative priority of asking about a specific attribute.
        Uses the normalized formula: Priority = w1*I + w2*C + w3*P + w4*U - w5*R.
        Dynamically consults AttributeRelevanceEngine for category-specific impact.
        If the attribute is already known or present in query, R=1.0 guarantees a negative score.
        """
        if is_already_known or is_in_query:
            return -10.0

        attr_key = attribute_name.lower().replace(" ", "_")
        profile = cls.NORMALIZED_ATTRIBUTE_PROFILES.get(
            attr_key,
            {"impact": 0.50, "compat": 0.20, "price_impact": 0.40, "uncertainty": 0.50},
        )
        if custom_weights:
            profile = {**profile, **custom_weights}

        impact = profile.get("impact", 0.50)
        compat = profile.get("compat", 0.20)
        price_impact = profile.get("price_impact", 0.40)
        uncert = profile.get("uncertainty", 0.50)

        # Dynamic attribute relevance override from category context
        if category_context:
            try:
                from artemis.ai.attribute_relevance import AttributeRelevanceEngine
                dyn_rel = AttributeRelevanceEngine.calculate_relevance(attribute_name, product=category_context)
                if dyn_rel is not None:
                    impact = float(dyn_rel)
            except Exception:
                pass

        # Universal attribute role adjustments across all categories
        if attr_key in ("size", "shoe_size", "clothing_size", "apparel_size", "ring_size", "tire_size", "fitting_size", "dimensions", "width", "length", "inseam"):
            compat = 1.00
            impact = max(impact, 0.95)
        elif attr_key in ("compatibility", "fitment"):
            compat = 1.00
            impact = max(impact, 0.90)

        score = (
            cls.W_IMPACT * impact
            + cls.W_COMPAT * compat
            + cls.W_PRICE * price_impact
            + cls.W_UNCERT * uncert
        )
        return round(score, 4)

    @classmethod
    def extract_generic_model(
        cls,
        query: str,
        brand: Optional[str] = None,
        category_id: Optional[str] = None,
    ) -> Optional[str]:
        """Extract buyer-stated model identity only from explicit structured syntax or
        authoritative category taxonomy metadata, preserving exact original span and casing.

        Never infers model identity from punctuation, digits, capitalization, token
        position, or fixed-length heuristics.
        """
        if not query or not isinstance(query, str):
            return None

        m_struct = re.search(
            r"\bmodel\s*(?::|=|is)\s*(.+?)(?=\s+(?:under|below|above|over|with|for|and|or)\b|[,.;!?]|$)",
            query,
            re.IGNORECASE,
        )
        if m_struct:
            span = m_struct.group(1).strip().strip("\"'")
            if span:
                return span

        if category_id and str(category_id).strip():
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                known_models = AspectDiscovery.get_category_aspect_values_sync(str(category_id).strip(), "Model")
            except Exception:
                known_models = []
            for model_val in sorted((m for m in known_models if m), key=len, reverse=True):
                m_tax = re.search(rf"(?<!\w){re.escape(model_val)}(?!\w)", query, re.IGNORECASE)
                if m_tax:
                    return m_tax.group(0)

        return None

    @classmethod
    def extract_budget_amount(cls, text: str) -> Optional[float]:
        """Extracts numerical budget from conversational text universally (handles commas & ranges)."""
        if not text:
            return None
        from backend.conversation.task_resolver import TaskResolver

        budget_val, _, bmax = TaskResolver._extract_budget_details(text)
        if bmax is not None:
            return float(bmax)
        if budget_val is not None:
            return float(budget_val)
        # Pure numeric reply e.g. "300" or "1,500"
        t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower().strip()).rstrip(".")
        m4 = re.fullmatch(r"(\d{2,6}(?:\.\d{1,2})?)", t)
        if m4:
            return float(m4.group(1))
        return None

    # Universal ISO currency & currency symbol map
    CURRENCY_SYMBOLS: Dict[str, str] = {
        "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD", "bucks": "USD",
        "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
        "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
        "¥": "JPY", "jpy": "JPY", "yen": "JPY", "cny": "CNY", "yuan": "CNY", "rmb": "CNY",
        "₹": "INR", "inr": "INR", "rs": "PKR", "rs.": "PKR", "rupee": "PKR", "rupees": "PKR", "pkr": "PKR",
        "₩": "KRW", "krw": "KRW", "won": "KRW",
        "c$": "CAD", "cad": "CAD",
        "a$": "AUD", "aud": "AUD",
        "chf": "CHF",
    }

    @classmethod
    def extract_currency(cls, text: str) -> Optional[str]:
        """Extracts requested currency universally from text with word boundaries and symbols."""
        if not text:
            return None
        t = text.lower()
        if "₹" in t or (re.search(r"\b(?:inr)\b", t)):
            return "INR"
        for sym, code in cls.CURRENCY_SYMBOLS.items():
            if sym in ("$", "€", "£", "¥", "₩") and sym in t:
                return code
            if re.search(r"\b" + re.escape(sym) + r"\b", t):
                if sym in ("rs", "rs.", "rupee", "rupees"):
                    return "INR" if "inr" in t else "PKR"
                return code
        return None

    @classmethod
    def _product_tokens(cls, text: str) -> set:
        """Substantive lowercase tokens of a product phrase for refinement comparison."""
        stop = {
            "a", "an", "the", "for", "with", "and", "or", "of", "to", "in", "on",
            "my", "our", "good", "great", "best", "new", "used", "under", "over",
        }
        return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 1 and w not in stop}

    @classmethod
    def _introduces_new_product(cls, text: str) -> bool:
        """Detect explicit product introduction/switch intent (vs. a spec/environment answer)."""
        low = str(text or "").lower()
        if re.search(
            r"\b(?:switch\s+to|change\s+to|move\s+to|instead\s+of|actually|another|"
            r"different\s+(?:product|model|type|kind))\b",
            low,
        ):
            return True
        # Verbs that take a product object. "I need good coverage" is a requirement answer,
        # not a new product, hence the article requirement after need/want/like.
        if bool(
            re.search(
                r"\b(?:find|search(?:\s+for)?|show\s+me|looking\s+for|buy|purchase)\b"
                r"|\b(?:i\s+)?(?:need|want|would\s+like)\s+(?:a|an|some|another|the)\b",
                low,
            )
        ):
            return True

        # Universal telegraphic / spec-driven product introduction (no verbs required):
        # e.g. "ThinkPad T14 Gen 3 under $600 with 16GB RAM", "Dell Latitude 5420 16GB"
        try:
            from backend.conversation.task_resolver import TaskResolver
            obj = TaskResolver._extract_product_objective(text, text)
            head = obj.get("head_noun")
            core = obj.get("core_product")
            if core and head and head not in TaskResolver.GENERIC_PLACEHOLDERS and head not in TaskResolver.ATTRIBUTE_NOUNS:
                if len(TaskResolver.extract_identity_tokens(text)) >= 1:
                    return True
        except Exception:
            pass
        return False

    @classmethod
    def _should_accept_extracted_product(cls, existing: str, candidate: str, text: str) -> bool:
        """Guard the established product objective against spec/environment continuation answers.

        Continuation replies such as "For a two-bedroom home with 15 devices." can be
        misread as a product ("Two-Bedroom Home"). Only accept a newly extracted product
        when there is no established objective, it refines the same product (shared token),
        or the user explicitly introduces/switches products.
        """
        candidate = str(candidate or "").strip()
        if not candidate:
            return False
        existing = str(existing or "").strip()
        if not existing:
            return True
        if cls._product_tokens(existing) & cls._product_tokens(candidate):
            return True
        try:
            from backend.conversation.task_resolver import TaskResolver
            if TaskResolver.is_distinct_product_objective(existing, candidate):
                return True
        except Exception:
            pass
        return cls._introduces_new_product(text)

    @classmethod
    def _is_spec_only_query(cls, text: str) -> bool:
        """Detects if user message is solely adding specifications, conditions, or budget without introducing a new product noun."""
        if not text:
            return False
        low = text.lower().strip()

        from backend.conversation.task_resolver import TaskResolver

        # If the user introduces a distinct, substantive new product noun, it is NOT spec-only
        try:
            obj = TaskResolver._extract_product_objective(text, text)
            head = obj.get("head_noun")
            core = obj.get("core_product")
            if core and head and head not in TaskResolver.GENERIC_PLACEHOLDERS and head not in TaskResolver.ATTRIBUTE_NOUNS:
                if len(TaskResolver.extract_identity_tokens(text)) >= 1:
                    return False
        except Exception:
            pass

        # 1. Physical, electrical, digital, frequency, currency & dimensional measurement units
        UNIT_MEASUREMENT_PATTERN = re.compile(
            r'\b\d+(?:\.\d+)?\s*(?:gb|tb|mb|kb|g|kg|lbs?|oz|hz|khz|mhz|ghz|w|watts?|kw|v|volts?|amps?|mah|ah|hp|cc|rpm|inch|inches|\"|\'|cm|mm|m|ft|feet|deg|k|4k|8k|1080p|720p|fps|mp|megapixels?|psi|bar|btu|tons?|liters?|ml|gallons?|dollars?|bucks?|[$£€¥₹₩₽₪₫%°])\b',
            re.I
        )
        if UNIT_MEASUREMENT_PATTERN.search(low):
            return True

        # 2. Relational bounds & budget constraints
        if re.search(r'\b(?:under|below|above|over|between|at\s+least|at\s+most|max|maximum|min|minimum|up\s+to|less\s+than|more\s+than|around|approx|budget|price|cost)\b', low):
            return True

        # 3. Commercial condition & cosmetic grade descriptors
        if re.search(r'\b(?:new|used|refurbished|renewed|open\s*box|pre-owned|mint|excellent|good|acceptable|condition|warranty)\b', low):
            return True

        # 4. Universal attribute & specification nouns from TaskResolver SSOT
        tokens = set(re.findall(r'[a-z0-9]+', low))
        if tokens & TaskResolver.ATTRIBUTE_NOUNS:
            return True

        # 5. Simple specs extraction fallback
        return bool(TaskResolver._extract_simple_specs(text))

    @classmethod
    def extract_use_case_intent(cls, text: str) -> Optional[str]:
        """Extracts user intended use case or activity universally with compound domain preservation."""
        if not text:
            return None
        t = text.lower().strip()

        # Product introduction without 'for' clause is a product search, NOT an intended use
        # e.g. "I need HP EliteBook Laptop", "looking for running shoes"
        if re.search(r"^(?:i\s+)?(?:need|want|would\s+like|looking\s+for|show\s+me|buy|find|search)\s+(?:a|an|the|some)?\s*[a-z0-9]", t) and not re.search(r"\bfor\b", t):
            return None

        # 0. Dynamic Compatibility Guard:
        # If the target is a device, vehicle, or equipment model, it is compatibility, NOT an intended use.
        if re.search(r"\b(?:19|20)\d{2}\s+[a-z0-9]", t):
            return None
        if re.search(r"\b(?:iphone|ipad|galaxy|pixel|thinkpad|macbook|dell\s+xps|surface\s+pro)\b", t) and not re.search(r"\bfor\b", t):
            return None

        try:
            from backend.conversation.semantic_arbiter import classify_prepositional_for_target
            m_cand = re.search(r"\b(?:for|used\s+for|mainly\s+for|needed\s+for|fits?|compatible\s+with)\s+([^,.;!?]+)", t)
            if m_cand:
                cand_phrase = m_cand.group(1).strip()
                cat_type, _ = classify_prepositional_for_target(cand_phrase)
                if cat_type in ("COMPATIBILITY", "PLACEMENT"):
                    return None
        except Exception:
            pass

        # Also guard accessory queries (e.g. 'case for iPhone 15', 'charger for Dell XPS')
        if cls.is_compatibility_critical(t) and re.search(r"\b(?:fits?|compatible\s+with|for)\s+", t):
            if re.search(r"\b(?:iphone|ipad|galaxy|pixel|thinkpad|macbook|dell|lenovo|hp|honda|toyota|ford|bmw|subaru)\b", t):
                return None

        # 1. Universal Prepositional Extraction for Intended Use / Workload Clause
        # e.g. "I need it for my university work.", "mainly for gaming and video editing", "needed for coding"
        m_start_prep = re.match(
            r"^(?:(?:i\s+)?(?:will\s+)?(?:mainly\s+|mostly\s+)?(?:use|need|want)(?:\s+it)?\s+for\s+|it\'s\s+for\s+|used\s+for\s+|mainly\s+for\s+|needed\s+for\s+|intended\s+for\s+|workload\s+is\s+|purpose\s+is\s+|for\s+)(.+?)(?=\s+(?:under|below|above|over|around|budget|with\s+\$|\$)\b|[,.;!?]|$)",
            t,
            re.I
        )
        if m_start_prep:
            cand = m_start_prep.group(1).strip()
        else:
            # If there is a product introduction preceding 'for' (e.g. 'I need a laptop for office work')
            m_prod_for = re.search(
                r"\b(?:need|want|looking\s+for|buy|show\s+me)\s+(?:a|an|the|some)?\s*[a-zA-Z0-9\s-]+\s+(?:used\s+for|mainly\s+for|needed\s+for|intended\s+for|for)\s+(.+?)(?=\s+(?:under|below|above|over|around|budget|with\s+\$|\$)\b|[,.;!?]|$)",
                t,
                re.I
            )
            if m_prod_for:
                cand = m_prod_for.group(1).strip()
            elif " for " in t:
                prefix = t.split(" for ")[0].strip()
                try:
                    from backend.conversation.task_resolver import TaskResolver
                    if TaskResolver.is_distinct_product_objective("", prefix):
                        cand = t.split(" for ")[1].strip()
                    else:
                        cand = t
                except Exception:
                    cand = t
            else:
                cand = t

        if not cand:
            return None

        # Clean leading pronouns, articles, and filler adverbs
        cand = re.sub(r"^(?:my|our|the|a|an|doing|some)\s+", "", cand).strip().rstrip(".?!")

        # Reject pricing, financial, or noise terms
        if any(w in cand for w in ("sale", "free", "cheap", "discount", "dollar", "dollars", "buck", "bucks", "under", "below", "ebay", "me", "myself")):
            return None

        # Reject pure size/dimension/measurement values (e.g. "13 in laptop", "15 inch", "512gb", "3 ton")
        if re.match(r"^\d+(?:\.\d+)?\s*(?:in|inch|inches|\"|cm|mm|ft|gb|tb|mb|oz|lb|lbs|kg|ml|l|w|v|mah|ton|tons)\b", cand):
            return None

        # Double check candidate against compatibility targets (vehicles, phones, laptops, and spatial rooms)
        if re.search(r"\b(?:19|20)\d{2}\s+[a-z0-9]", cand):  # e.g. 2018 Subaru WRX
            return None
        if re.search(r"\b(?:iphone|ipad|galaxy\s+s\d|pixel\s+\d|thinkpad|macbook|dell\s+xps|surface\s+pro)\b", cand):
            return None
        try:
            from backend.conversation.semantic_arbiter import PLACEMENT_KEYWORDS
            if cand in PLACEMENT_KEYWORDS or any(cand.endswith(f" {r}") for r in PLACEMENT_KEYWORDS):
                return None
        except Exception:
            pass

        # Universal compound coordination preservation ("gaming and video editing", "programming and academic use")
        if " and " in cand or " & " in cand:
            parts = re.split(r"\s+(?:and|&)\s+", cand)
            clean_parts = [re.sub(r"^(?:my|our|the|a|an|doing|some)\s+", "", p).strip() for p in parts]
            return " and ".join(p for p in clean_parts if p)

        return cand

    @classmethod
    def extract_condition_semantics(cls, text: str) -> Dict[str, Any]:
        """
        Dynamically distinguishes permission/soft preference ('refurbished is fine'),
        mandatory restriction ('only refurbished'), and exclusion ('no refurbished')
        across standard commerce condition grades.
        """
        if not text:
            return {"condition": None, "mode": None, "is_hard_filter": False}
        t = text.lower()

        # Dynamic condition identification
        cond_name = None
        if re.search(r"\brefurb(?:ished)?\b|\brenewed\b", t):
            cond_name = "Refurbished"
        elif "open box" in t or "open-box" in t:
            cond_name = "Open Box"
        elif "brand new" in t or re.search(r"\bnew\b", t):
            cond_name = "New"
        elif re.search(r"\bused\b|\bpre-owned\b", t):
            cond_name = "Used"

        if not cond_name:
            return {"condition": None, "mode": None, "is_hard_filter": False}

        # Dynamic semantic mode classification
        if re.search(r"\b(?:not|no|exclude|excluding|without|avoid|except)\s+(?:refurbished|refurb|used|new|open\s*box)\b", t):
            return {"condition": cond_name, "mode": "exclude", "is_hard_filter": True}
        if re.search(r"\b(?:only|strictly|must\s+be|have\s+to\s+be)\b", t) or re.search(rf"\b{re.escape(cond_name.lower())}\s+only\b", t) or "brand new" in t:
            return {"condition": cond_name, "mode": "mandatory", "is_hard_filter": True}
        if re.search(r"\b(?:fine|ok|okay|acceptable|good|great|welcome)\b", t) or "open to" in t:
            return {"condition": cond_name, "mode": "allowed", "is_hard_filter": False}

        return {"condition": cond_name, "mode": "allowed", "is_hard_filter": False}

    @classmethod
    def extract_condition_preference(cls, text: str) -> Optional[str]:
        """Extracts condition preference safely (never inverts negated exclusions)."""
        if not text:
            return None
        from backend.conversation.task_resolver import TaskResolver

        _, safe_text = TaskResolver._extract_exclusions_and_mask(text)
        t = safe_text.lower()
        if "excellent" in t and ("refurb" in t or "renew" in t or "condition" in t):
            return "Excellent - Refurbished"
        if "very good" in t and ("refurb" in t or "renew" in t):
            return "Very Good - Refurbished"
        if "good" in t and ("refurb" in t or "renew" in t):
            return "Good - Refurbished"
        if "refurbished" in t or "renewed" in t:
            return "Refurbished"
        if "brand new" in t or "only new" in t or re.search(r"\bnew\b", t):
            return "New"
        if "open box" in t or "open-box" in t:
            return "Open Box"
        if re.search(r"\bused\b|\bpre-owned\b", t):
            return "Used"
        return None

    @classmethod
    def evaluate_search_readiness(
        cls,
        product_query: str,
        category_key: str,
        known_requirements: Dict[str, Any],
        active_state: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """Dynamically evaluate search readiness via the universal SearchReadinessPolicy."""
        q_low = (product_query or "").lower().strip()
        from backend.conversation.adaptive_interview import (
            SearchReadinessOutcome,
            SearchReadinessPolicy,
            parse_user_directives,
        )

        spec_text, directives = parse_user_directives(product_query)
        has_unresolved_subtype = bool(
            known_requirements.get("product_subtype") == "unresolved"
            and not known_requirements.get("subtype_resolved")
        )

        # Explicit immediate search / completed discovery
        if directives.get("immediate_search") or active_state.get("preference_discovery_completed"):
            return True, "User requested immediate search results or completed discovery."

        # Low-variance commodity goods with flexible directives and zero compatibility risk
        if (
            not cls.is_compatibility_critical(q_low, category_key)
            and not has_unresolved_subtype
            and (directives.get("flexible") or directives.get("delegated"))
        ):
            return True, "Commodity product with flexible directives and zero compatibility risk."

        merged_state = dict(active_state or {})
        merged_known = dict(merged_state.get("known_preferences") or {})
        merged_known.update({k: v for k, v in (known_requirements or {}).items() if v is not None})
        merged_state["known_preferences"] = merged_known
        if category_key and not merged_state.get("pending_category"):
            merged_state["pending_category"] = category_key

        decision = SearchReadinessPolicy.evaluate(
            query=spec_text or product_query,
            active_state=merged_state,
            constraints=merged_state,
        )
        # Fallback for explicit directives checked against full product_query
        if any(directives.values()):
            decision = SearchReadinessPolicy.evaluate(
                query=product_query,
                active_state=merged_state,
                constraints=merged_state,
            )

        return (
            decision.outcome in {SearchReadinessOutcome.SEARCH_READY, SearchReadinessOutcome.SEARCH_WITH_UNCERTAINTY}
            and decision.search_allowed,
            decision.reason,
        )

    @classmethod
    def evaluate_decision(
        cls,
        current_message: str,
        active_state: Dict[str, Any],
        conversation_history: Optional[List[Dict[str, Any]]] = None,
        discovery_report: Optional[Dict[str, Any]] = None,
        search_results: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Main decision orchestrator. Evaluates complete conversation context and returns
        the next structured shopping action.
        """
        q = (current_message or "").strip()
        q_low = q.lower()

        # Step 0: Check for explicit transactional / post-order operations
        if any(w in q_low for w in ("cancel my order", "cancel order", "cancel this purchase")):
            return {
                "next_action": DecisionAction.SELECT_PRODUCT,
                "operation": "CANCEL_ORDER",
                "question": "I can help you cancel this order. Would you like me to proceed with the cancellation request?",
                "search_allowed": False,
                "preserve_existing_constraints": True,
                "suggested_chips": ["Confirm cancellation", "Keep my order"],
            }
        if any(w in q_low for w in ("where is my order", "track my order", "tracking status", "track package")):
            return {
                "next_action": DecisionAction.VERIFY_LISTING,
                "operation": "TRACK_ORDER",
                "question": "I can open your My eBay Purchases page so you can check live carrier tracking for your order.",
                "search_allowed": False,
                "preserve_existing_constraints": True,
                "suggested_chips": ["Open My eBay Purchases", "Check order details"],
            }
        is_filter_exclusion = bool(
            re.search(r"\b(?:not|no|exclude|excluding|without|avoid|except)\s+(?:damaged|broken)\b", q_low)
        )
        if not is_filter_exclusion and (
            any(w in q_low for w in ("return this item", "return policy", "request return", "arrived damaged", "came damaged"))
            or (re.search(r"\bdamaged\b", q_low) and re.search(r"\b(?:my|the|this|order|item|arrived|came|received)\b", q_low))
        ):
            return {
                "next_action": DecisionAction.VERIFY_LISTING,
                "operation": "RETURN_ITEM",
                "question": "I can guide you through initiating a return for this item under eBay's Money Back Guarantee.",
                "search_allowed": False,
                "preserve_existing_constraints": True,
                "suggested_chips": ["Start return", "Check return policy"],
            }

        # Step 1: Check for explicit product selection or comparison requests
        if re.search(r"\b(?:compare|difference\s+between)\b", q_low):
            return {
                "next_action": DecisionAction.COMPARE_PRODUCTS,
                "search_allowed": True,
                "preserve_existing_constraints": True,
            }
        if re.search(r"\b(?:select|choose|pick|i want the)\s+(?:first|second|runner|top|option\s+[a-c]|#\d)\b", q_low):
            return {
                "next_action": DecisionAction.SELECT_PRODUCT,
                "search_allowed": True,
                "preserve_existing_constraints": True,
            }

        # Step 2: Extract and consolidate known requirements
        known_reqs = dict(active_state.get("known_preferences") or {})
        for src in (active_state.get("explicit_constraints"), active_state.get("task_constraints"), (active_state.get("current_task_state") or {}).get("requirements")):
            if isinstance(src, dict):
                for k, v in src.items():
                    if k not in known_reqs and v is not None:
                        known_reqs[k] = v
        for k in ("budget", "price_max", "product", "product_subtype", "subtype_resolved", "intended_use", "use_case", "material", "condition", "brand"):
            if k in active_state and k not in known_reqs and active_state[k] is not None:
                known_reqs[k] = active_state[k]
        if "price_max" in known_reqs and "budget" not in known_reqs:
            known_reqs["budget"] = known_reqs["price_max"]
        if "budget" in known_reqs and "price_max" not in known_reqs:
            known_reqs["price_max"] = known_reqs["budget"]

        is_delegating = bool(
            re.search(
                r"\b(?:you\s+(?:can\s+)?(?:decide|suggest|pick|choose)|choose\s+for\s+me|up\s+to\s+you|i\s+don'?t\s+know[,\s]+you\s+decide|flexible|any\s+type|any|either|doesn't\s+matter)\b",
                q_low,
            )
        )
        if is_delegating:
            known_reqs["buyer_delegated"] = True
            active_state["buyer_delegated"] = True

        # Reuse TaskResolver's structured extractor for material, intended_use, subtype & exclusions
        try:
            from backend.conversation.task_resolver import TaskResolver

            structured_specs = TaskResolver._extract_simple_specs(q)
            sq = str(active_state.get("search_query") or active_state.get("product_category") or "").strip()
            if sq:
                sq_specs = TaskResolver._extract_simple_specs(sq)
                for sk in ("intended_use", "material", "material_detail"):
                    if not structured_specs.get(sk) and sq_specs.get(sk):
                        structured_specs[sk] = sq_specs[sk]
            existing_product = str(
                known_reqs.get("product")
                or active_state.get("product")
                or active_state.get("product_category")
                or active_state.get("search_query")
                or ""
            ).strip()
            for sk in ("product", "material", "material_detail", "intended_use", "exclusions", "budget_min", "budget_max"):
                if sk not in structured_specs or structured_specs[sk] is None:
                    continue
                if sk == "product" and not cls._should_accept_extracted_product(
                    existing_product, structured_specs[sk], q
                ):
                    # Continuation answer (budget/spec/environment) must not redefine the product.
                    continue
                known_reqs[sk] = structured_specs[sk]
                active_state[sk] = structured_specs[sk]
            if structured_specs.get("product_subtype") == "unresolved" and not known_reqs.get("subtype_resolved"):
                known_reqs["product_subtype"] = "unresolved"
                known_reqs["subtype_resolved"] = False
                active_state["product_subtype"] = "unresolved"
                active_state["subtype_resolved"] = False
        except Exception:
            pass

        # Resolve subtype or pending-slot answer when user responds with specific option/choice
        from backend.conversation.adaptive_interview import match_offered_option

        p_slot = active_state.get("pending_slot") or {}
        p_field = str(p_slot.get("field") or p_slot.get("aspect_name") or "").strip().lower()
        is_subtype_slot = p_field in {"product_subtype", "subtype", "type", "style", "model"}

        if p_slot:
            offered = list(p_slot.get("offered_options") or [])
            matched_slot_opt = match_offered_option(q, offered) if offered else None
            if is_subtype_slot:
                if matched_slot_opt:
                    known_reqs["subtype_resolved"] = True
                    active_state["subtype_resolved"] = True
                    known_reqs["product_subtype"] = matched_slot_opt
                    active_state["product_subtype"] = matched_slot_opt
                    active_state.setdefault("preference_states", {})["product_subtype"] = "answered"
                    active_state["buyer_delegated"] = False
                    known_reqs["buyer_delegated"] = False
            elif matched_slot_opt and p_field:
                known_reqs[p_field] = matched_slot_opt
                active_state[p_field] = matched_slot_opt
                active_state.setdefault("preference_states", {})[p_field] = "answered"
                asp_k = p_slot.get("aspect_name") or p_field.title()
                active_state.setdefault("aspect_filters", {})[asp_k] = [matched_slot_opt]
                active_state["buyer_delegated"] = False
                known_reqs["buyer_delegated"] = False

        if not known_reqs.get("subtype_resolved") or known_reqs.get("product_subtype") == "unresolved":
            if is_delegating:
                known_reqs["subtype_resolved"] = False
                active_state["subtype_resolved"] = False
                pref_states = active_state.setdefault("preference_states", {})
                pref_states["product_subtype"] = "delegated" if re.search(r"\b(?:you\s+decide|choose\s+for\s+me|up\s+to\s+you)\b", q_low) else "flexible"
            elif not p_slot or is_subtype_slot:
                # Dynamic subtype resolution from taxonomy aspect values (Type, Style, Sub-Type, Model)
                cat_tax = active_state.get("category_taxonomy") or {}
                aspects = cat_tax.get("aspects") or active_state.get("taxonomy_aspects") or []
                if not aspects:
                    cat_id_hint = active_state.get("category_id") or active_state.get("resolved_category_id")
                    if not cat_id_hint:
                        prod_phrase = active_state.get("product") or active_state.get("search_query") or active_state.get("product_category")
                        if prod_phrase:
                            from backend.ebay.category_resolver import CategoryResolver
                            cid, _, _ = CategoryResolver.resolve_category_sync(str(prod_phrase))
                            if cid and str(cid).isdigit():
                                cat_id_hint = cid
                                active_state["category_id"] = cid
                    if cat_id_hint:
                        try:
                            from backend.ebay.aspect_discovery import AspectDiscovery
                            from backend.ebay.taxonomy_client import TaxonomyClient
                            aspects = (
                                TaxonomyClient.get_aspects_sync(str(cat_id_hint))
                                or AspectDiscovery._load_cached_raw_aspects(str(cat_id_hint))
                                or []
                            )
                        except Exception:
                            aspects = []
                matched_tax_val = None
                p_clean = str(known_reqs.get("product") or active_state.get("product_category") or "").strip().lower()
                for asp in aspects:
                    if not isinstance(asp, dict):
                        continue
                    aname = str(asp.get("localizedAspectName") or "").lower()
                    if aname in ("type", "style", "sub-type", "subtype", "product line", "model", "design"):
                        for val_obj in (asp.get("aspectValues") or []):
                            v_str = str(val_obj.get("localizedValue") if isinstance(val_obj, dict) else val_obj or "").strip()
                            v_low = v_str.lower()
                            v_base = re.sub(r"\b" + re.escape(p_clean) + r"s?\b", "", v_low).strip() if p_clean else ""
                            if v_low in p_clean or (v_base and v_base in p_clean):
                                continue
                            if v_str and len(v_str) > 2 and v_low != p_clean and (
                                re.search(r"\b" + re.escape(v_low) + r"\b", q_low)
                                or (v_base and len(v_base) > 2 and re.search(r"\b" + re.escape(v_base) + r"\b", q_low))
                            ):
                                matched_tax_val = v_str
                                break
                    if matched_tax_val:
                        break

                if matched_tax_val:
                    known_reqs["subtype_resolved"] = True
                    active_state["subtype_resolved"] = True
                    known_reqs["product_subtype"] = matched_tax_val
                    active_state["product_subtype"] = matched_tax_val
                    active_state["buyer_delegated"] = False
                    known_reqs["buyer_delegated"] = False

        # Extract explicit hardware specifications (RAM, Storage, GPU) when stated by user in query.
        # RAM regex requires 'gb' or explicit 'g ram/memory' so gram weight ('249g', '500g') is never mistaken for RAM.
        ram_m = re.search(r"\b(\d+)\s*(?:gb(?:\s*(?:ram|memory))?|g\s+(?:ram|memory))\b", q_low, re.I)
        if ram_m:
            known_reqs["ram"] = f"{ram_m.group(1)}GB"
            active_state["ram"] = known_reqs["ram"]
        elif active_state.get("ram"):
            known_reqs["ram"] = active_state["ram"]

        ssd_m = re.search(r"\b(\d+)\s*(?:gb|tb)\s*(?:ssd|storage|hard\s*drive|drive)\b", q_low, re.I)
        if ssd_m:
            known_reqs["storage"] = ssd_m.group(0).upper()
            active_state["storage"] = known_reqs["storage"]
        elif active_state.get("storage"):
            known_reqs["storage"] = active_state["storage"]

        gpu_m = re.search(r"\b(\d+)\s*(?:gb|g)?\s*(?:gpu|vram|graphics)\b", q_low, re.I)
        if gpu_m:
            known_reqs["gpu"] = f"{gpu_m.group(1)}GB"
            active_state["gpu"] = known_reqs["gpu"]
            active_state["target_gpu"] = known_reqs["gpu"]
        elif active_state.get("gpu") or active_state.get("target_gpu"):
            known_reqs["gpu"] = active_state.get("gpu") or active_state.get("target_gpu")

        # Dynamic Processor & CPU extraction across computing categories
        proc_m = re.search(r"\b(intel\s+core\s+i[3579]|core\s+i[3579]|i[3579]-?\d{4,5}[a-z]?|amd\s+ryzen\s+[3579]|ryzen\s+[3579]|apple\s+m[1234](?:\s+(?:pro|max|ultra))?|m[1234]\s+(?:pro|max|ultra))\b", q_low, re.I)
        if proc_m:
            known_reqs["processor"] = proc_m.group(0).title()
            active_state["processor"] = known_reqs["processor"]
        elif active_state.get("processor"):
            known_reqs["processor"] = active_state["processor"]

        # Dynamic Screen Size / Display dimension extraction
        screen_m = re.search(r"\b(\d{1,2}(?:\.\d)?)\s*(?:\"|inch|in|-inch)\b", q_low, re.I)
        if screen_m:
            sz = f"{screen_m.group(1)}-inch"
            known_reqs["screen_size"] = sz
            active_state["screen_size"] = sz
        elif active_state.get("screen_size"):
            known_reqs["screen_size"] = active_state["screen_size"]

        # Brand extraction (checking parsed constraints, taxonomy brands, or shared brand SSOT)
        extracted_brand = active_state.get("brand") or (active_state.get("aspect_filters") or {}).get("Brand")
        if isinstance(extracted_brand, list) and extracted_brand:
            extracted_brand = extracted_brand[0]
        if not extracted_brand:
            brand_candidates = set()
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                cat_id_hint = active_state.get("category_id") or active_state.get("resolved_category_id")
                if cat_id_hint:
                    for tb in AspectDiscovery.get_category_aspect_values_sync(str(cat_id_hint), "Brand") or []:
                        if tb:
                            brand_candidates.add(str(tb).strip())
            except Exception:
                pass
            if not brand_candidates and active_state.get("taxonomy_aspects"):
                for asp in active_state.get("taxonomy_aspects") or []:
                    if isinstance(asp, dict) and str(asp.get("localizedAspectName") or "").lower() == "brand":
                        for v in asp.get("aspectValues") or []:
                            v_txt = str(v.get("localizedValue") if isinstance(v, dict) else v or "").strip()
                            if v_txt:
                                brand_candidates.add(v_txt)
            for b in sorted(brand_candidates, key=len, reverse=True):
                b_low = b.lower()
                if re.search(r"\b" + re.escape(b_low) + r"\b", q_low):
                    extracted_brand = b.upper() if len(b) <= 3 else b
                    break
        if extracted_brand:
            known_reqs["brand"] = extracted_brand
            active_state["brand"] = extracted_brand

        # Universal Capacity & Rating extraction across categories (appliances, tools, batteries, liquids, audio)
        m_ton = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:ton|tons?|btu|liters?|litres?|gallons?|quarts?|fl\s*oz|ml|watts?|kw|mah|ah|hp|cc)\b", q_low)
        if m_ton:
            cap_val = m_ton.group(0)
            known_reqs["capacity"] = cap_val
            active_state["capacity"] = cap_val
            active_state.setdefault("aspect_filters", {})["Capacity"] = cap_val

        # Universal semantic model/series extraction (zero hardcoded laptop/phone lists)
        p_family = cls.extract_generic_model(q, brand=extracted_brand) or active_state.get("product_family")
        if p_family:
            known_reqs["product_family"] = p_family
            active_state["product_family"] = p_family

        # Universal budget and currency extraction
        budget_val = active_state.get("price_max") or active_state.get("budget") or known_reqs.get("budget")
        if not budget_val:
            budget_val = cls.extract_budget_amount(q)
        detected_curr = cls.extract_currency(q) or active_state.get("currency") or "USD"
        if budget_val:
            known_reqs["budget"] = float(budget_val)
            known_reqs["price_max"] = float(budget_val)
            known_reqs["currency"] = detected_curr
            active_state["price_max"] = float(budget_val)
            active_state["budget"] = float(budget_val)
            active_state["currency"] = detected_curr
            active_state.setdefault("known_preferences", {})["budget"] = float(budget_val)
            active_state.setdefault("known_preferences", {})["price_max"] = float(budget_val)

        # Universal use case extraction
        use_case = (
            cls.extract_use_case_intent(q)
            or active_state.get("use_case")
            or active_state.get("intended_use")
            or known_reqs.get("use_case")
            or known_reqs.get("intended_use")
            or cls.extract_use_case_intent(str(active_state.get("search_query") or ""))
        )
        if use_case:
            use_case = use_case.lower() if isinstance(use_case, str) else use_case
            known_reqs["use_case"] = use_case
            known_reqs["intended_use"] = use_case
            active_state["use_case"] = use_case
            active_state["intended_use"] = use_case

        # Universal condition extraction
        cond = active_state.get("condition") or (active_state.get("conditions") or [None])[0] or known_reqs.get("condition")
        if not cond:
            cond = cls.extract_condition_preference(q)
        if cond:
            is_refurb = "refurb" in str(cond).lower() and str(cond).strip() != "Refurbished"
            known_reqs["condition"] = [cond, "Refurbished"] if is_refurb else cond
            active_state["condition"] = cond
            active_state["conditions"] = [cond, "Refurbished"] if is_refurb else [cond]

        # Step 3: Check for Ambiguous Product Intent (e.g. "window for my home")
        from backend.ebay.category_resolver import CategoryResolver
        amb_info = CategoryResolver.detect_ambiguous_product_intent(q, active_state)
        if amb_info and amb_info.get("is_ambiguous"):
            return {
                "next_action": DecisionAction.ASK_CLARIFICATION,
                "question": amb_info["speech_response"],
                "reason": f"Ambiguous product term '{amb_info.get('ambiguous_term')}' requires product type clarification.",
                "requirement_to_collect": "product_type",
                "search_allowed": False,
                "preserve_existing_constraints": True,
                "suggested_chips": amb_info.get("suggested_chips", []),
                "schema_key": amb_info.get("ambiguous_term") or "ambiguous_product",
                "interview_stage": "product_clarification",
            }

        # Step 4: Identify Product Category & Target Descriptor
        interview_stage = active_state.get("interview_stage")
        category_key = (
            active_state.get("pending_category")
            or active_state.get("product_category")
            or ""
        )
        if not category_key:
            from backend.conversation.preference_discovery import PreferenceDiscoveryEngine
            matched = PreferenceDiscoveryEngine.match_category_schema(q, active_state.get("search_query", ""))
            category_key = matched or ""

        # Universal Product Clarification continuation (Turn 2 after disambiguating product type)
        if interview_stage == "product_clarification":
            active_state["interview_stage"] = "pref_step_1"
            active_state["product_type_clarified"] = True
            if category_key and not active_state.get("category_id"):
                try:
                    resolved_cid, resolved_cname, _ = CategoryResolver.resolve_category_sync(category_key)
                    if resolved_cid:
                        active_state["category_id"] = resolved_cid
                        active_state["resolved_category_name"] = resolved_cname
                except Exception:
                    pass

        # Friendly product reference name (e.g. "HP EliteBook", "Toyota Corolla brake pads", "running shoes")
        prior_prod = active_state.get("product_category") or active_state.get("search_query") or ""
        brand_str = f"{known_reqs['brand']} " if known_reqs.get("brand") else ""
        family_str = f"{known_reqs['product_family']} " if known_reqs.get("product_family") else ""
        if family_str:
            friendly_product = f"{brand_str}{family_str}".strip()
        elif brand_str and category_key:
            friendly_product = f"{brand_str}{category_key}".strip()
        elif brand_str and prior_prod:
            friendly_product = f"{brand_str}{prior_prod}".strip()
        elif prior_prod and (category_key or cls._is_spec_only_query(q)):
            friendly_product = prior_prod
        elif category_key:
            friendly_product = category_key
        else:
            from backend.filters.declarative_engine import DeclarativeFilterEngine
            cand_p = DeclarativeFilterEngine.clean_product_query(q)
            friendly_product = cand_p or prior_prod or "product"

        # Step 5+: Delegate dynamic attribute discovery, question selection, and readiness policy
        from backend.conversation.adaptive_interview import (
            DynamicAttributeDiscoverer,
            SearchReadinessOutcome,
            SearchReadinessPolicy,
            parse_user_directives,
        )

        # Extract rich contextual attributes from current turn (ergonomics, finish, size, compatibility, etc.)
        ctx_extracted = DynamicAttributeDiscoverer.extract_turn_context(
            q, active_state=active_state, constraints={"known_preferences": known_reqs}
        )
        for ck, cv in (ctx_extracted.get("known") or {}).items():
            if cv not in (None, "", [], {}) and not isinstance(cv, bool) and ck not in {"product", "product_subtype", "subtype_resolved"}:
                if ck not in known_reqs or not known_reqs[ck]:
                    known_reqs[ck] = cv
                    active_state[ck] = cv
        if ctx_extracted.get("subtype_resolved") and ctx_extracted.get("product_subtype"):
            extracted_sub = str(ctx_extracted.get("product_subtype") or "").lower()
            known_ergs = [str(x).lower() for x in (known_reqs.get("ergonomics") or [])]
            known_feats = [str(x).lower() for x in (known_reqs.get("features") or [])]
            is_feature_or_erg = any(
                extracted_sub == f_val or extracted_sub in {"ergonomic", "cushioning", "armrests", "lumbar support", "swivel"}
                for f_val in known_ergs + known_feats
            )
            if not is_feature_or_erg:
                if active_state.get("buyer_delegated"):
                    active_state["buyer_delegated"] = False
                    known_reqs["buyer_delegated"] = False
                known_reqs["product_subtype"] = ctx_extracted["product_subtype"]
                known_reqs["subtype_resolved"] = True
                active_state["product_subtype"] = ctx_extracted["product_subtype"]
                active_state["subtype_resolved"] = True
        if ctx_extracted.get("aspects"):
            merged_asp = dict(active_state.get("aspect_filters") or {})
            for ak, av in ctx_extracted["aspects"].items():
                if ak not in merged_asp or not merged_asp[ak]:
                    merged_asp[ak] = av
            active_state["aspect_filters"] = merged_asp
        if ctx_extracted.get("preference_states"):
            merged_ps = dict(active_state.get("preference_states") or {})
            merged_ps.update(ctx_extracted["preference_states"])
            active_state["preference_states"] = merged_ps
        active_state["known_preferences"] = dict(known_reqs)

        # Only reset discovery flags if the user JUST supplied a brand-new budget in this message
        # (not when budget_val was already inherited from active_state on a prior turn).
        _, directives = parse_user_directives(q)
        _budget_just_supplied = bool(budget_val and budget_val != active_state.get("price_max"))
        if _budget_just_supplied and not directives.get("immediate_search") and not directives.get("skip_optional"):
            active_state.pop("preference_discovery_completed", None)
            active_state.pop("category_interview_completed", None)
            if active_state.get("preference_states"):
                active_state["preference_states"].pop("budget", None)
        asked_so_far = list(active_state.get("asked_interview_keys") or [])
        has_budget_and_use_tradeoff = bool(
            not directives.get("immediate_search")
            and known_reqs.get("budget")
            and known_reqs.get("use_case")
            and not known_reqs.get("condition")
            and not known_reqs.get("material")
            and not known_reqs.get("ergonomics")
            and "condition" not in asked_so_far
            and (
                (bool(known_reqs.get("product_family")) and not directives.get("skip_optional"))
                or ((directives.get("delegated") or directives.get("flexible")) and not asked_so_far)
            )
        )
        if has_budget_and_use_tradeoff:
            uc_text = str(known_reqs.get("use_case") or "")
            question = (
                f"For {uc_text} around ${float(known_reqs['budget']):.0f}, would you prefer a refurbished or "
                f"brand new {friendly_product} to maximize specs within your budget?"
            )
            active_state["interview_stage"] = "pref_step_3"
            active_state.setdefault("asked_interview_keys", []).append("condition")
            active_state["asked_optional_count"] = int(active_state.get("asked_optional_count") or 0) + 1
            return {
                "next_action": DecisionAction.SEARCH_PRODUCTS,
                "question": question,
                "next_question": question,
                "reason": "Condition preference balances specification grade against cost within budget.",
                "requirement_to_collect": "condition",
                "search_allowed": True,
                "backend_search_allowed": True,
                "interview_needed": True,
                "recommendation_allowed": False,
                "preserve_existing_constraints": True,
                "suggested_chips": ["Refurbished (Excellent)", "Refurbished is fine", "Brand New Only", "Search now"],
                "known_requirements": known_reqs,
                "readiness_outcome": SearchReadinessOutcome.ASK_PREFERENCE.value,
            }

        # Immediate search or completed discovery shortcut
        if (
            (directives.get("immediate_search") or active_state.get("preference_discovery_completed"))
            and not (known_reqs.get("product_subtype") == "unresolved" and not known_reqs.get("subtype_resolved"))
            and not cls.is_compatibility_critical(q_low, category_key)
        ):
            active_state["preference_discovery_completed"] = True
            active_state["recommendation_allowed"] = True
            return {
                "next_action": DecisionAction.SEARCH_PRODUCTS,
                "search_allowed": True,
                "recommendation_allowed": True,
                "preserve_existing_constraints": True,
                "known_requirements": known_reqs,
                "reason": "Search ready with satisfied requirements and zero compatibility risk.",
                "readiness_outcome": SearchReadinessOutcome.SEARCH_READY.value,
            }

        tax_aspects = None
        unexplored_asp = None
        search_ev = None
        if isinstance(discovery_report, dict):
            tax_aspects = discovery_report.get("taxonomy_aspects")
            unexplored_asp = discovery_report.get("unexplored_aspects")
            search_ev = discovery_report.get("search_evidence")

        if not tax_aspects and active_state.get("taxonomy_aspects"):
            tax_aspects = active_state.get("taxonomy_aspects")

        readiness = SearchReadinessPolicy.evaluate(
            query=q,
            active_state={**active_state, "pending_category": category_key},
            constraints=active_state,
            taxonomy_aspects=tax_aspects,
            item_evidence={
                "items": search_results or active_state.get("items") or [],
                "unexplored_aspects": unexplored_asp or active_state.get("unexplored_aspects") or [],
                "search_evidence": search_ev or active_state.get("search_evidence") or {},
            },
            category_id=active_state.get("category_id") or active_state.get("resolved_category_id"),
            category_name=active_state.get("resolved_category_name") or active_state.get("product_category"),
        )

        if readiness.next_question and readiness.interview_needed:
            nq = readiness.next_question
            asked = list(active_state.get("asked_interview_keys") or [])
            if nq:
                for gk in nq.grouped_keys:
                    if gk not in asked:
                        asked.append(gk)
                active_state["asked_interview_keys"] = asked
                if readiness.outcome == SearchReadinessOutcome.ASK_PREFERENCE:
                    active_state["asked_optional_count"] = int(active_state.get("asked_optional_count") or 0) + 1
                active_state["interview_stage"] = "pref_step_3" if readiness.outcome == SearchReadinessOutcome.ASK_PREFERENCE else "pref_step_1"
                active_state["pending_slot"] = nq.pending_slot

                action_out = (
                    DecisionAction.GIVE_PRODUCT_ADVICE
                    if nq.primary_key == "condition" and known_reqs.get("budget")
                    else DecisionAction.ASK_CLARIFICATION
                )
                can_search = bool(readiness.search_allowed)
                return {
                    "next_action": DecisionAction.SEARCH_PRODUCTS if can_search else action_out,
                    "question": nq.question_text,
                    "next_question": nq.question_text,
                    "reason": readiness.reason,
                    "requirement_to_collect": nq.primary_key,
                    "grouped_requirements": nq.grouped_keys,
                    "search_allowed": can_search,
                    "backend_search_allowed": can_search,
                    "interview_needed": readiness.interview_needed,
                    "recommendation_allowed": readiness.recommendation_allowed,
                    "preserve_existing_constraints": True,
                    "suggested_chips": nq.suggested_chips,
                    "known_requirements": known_reqs,
                    "pending_slot": nq.pending_slot,
                    "readiness_outcome": readiness.outcome.value,
                    "readiness_decision": readiness.to_dict(),
                    "discovered_attributes": [a.to_dict() for a in readiness.discovered_attributes],
                    "unknown_preserved": readiness.unknown_preserved,
                    "uncertainty_disclosure": readiness.uncertainty_disclosure,
                }

        if readiness.search_allowed:
            active_state["preference_discovery_completed"] = True
            active_state["category_interview_completed"] = True
            active_state["interview_needed"] = readiness.interview_needed
            active_state["recommendation_allowed"] = readiness.recommendation_allowed
            plan_speech = readiness.uncertainty_disclosure
            return {
                "next_action": DecisionAction.SEARCH_PRODUCTS,
                "search_allowed": True,
                "interview_needed": readiness.interview_needed,
                "recommendation_allowed": readiness.recommendation_allowed,
                "preserve_existing_constraints": True,
                "known_requirements": known_reqs,
                "search_plan_speech": plan_speech,
                "reason": readiness.reason,
                "readiness_outcome": readiness.outcome.value,
                "readiness_decision": readiness.to_dict(),
                "discovered_attributes": [a.to_dict() for a in readiness.discovered_attributes],
                "unknown_preserved": readiness.unknown_preserved,
                "uncertainty_disclosure": readiness.uncertainty_disclosure,
            }

        return {
            "next_action": DecisionAction.SEARCH_PRODUCTS,
            "search_allowed": True,
            "preserve_existing_constraints": True,
            "known_requirements": known_reqs,
            "reason": readiness.reason,
            "readiness_outcome": readiness.outcome.value,
            "readiness_decision": readiness.to_dict(),
            "discovered_attributes": [a.to_dict() for a in readiness.discovered_attributes],
            "unknown_preserved": readiness.unknown_preserved,
        }
