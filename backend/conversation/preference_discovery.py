"""
Universal Progressive Preference Discovery Engine.

100% Dynamic, Inventory-Grounded, and Category-Agnostic Architecture.
Replaces static category schemas and hardcoded chips with:
1. Structured Known Preference Resolver (Taxonomy & Constraint Aware)
2. Pragmatic Search Readiness Evaluator (Search First When Actionable)
3. Inventory Aspect Discovery & Prioritization (Entropy / Evidence Grounding)
4. Authentic, Inventory-Validated Consultation & Chips
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from backend.conversation.adaptive_interview import is_delegation_value


class PreferenceDiscoveryEngine:
    """
    Universal Preference Discovery & Decision Engine.
    Fully inventory-grounded and category-agnostic. Operates with ZERO hardcoded
    product schemas, ZERO static required question lists, and ZERO invented price chips.
    """

    # Common shopping preferences applicable across eBay categories
    COMMON_PREFERENCES = [
        "budget",
        "condition",
        "brand",
        "deals",
        "quality",
        "shipping",
        "seller",
    ]

    # Retained for backwards compatibility with legacy callers; empty to prevent hardcoded overrides
    CATEGORY_PREFERENCE_SCHEMAS: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def match_category_schema(cls, query: str, category_hint: Optional[str] = None) -> Optional[str]:
        """Backward-compatible helper returning the category hint or normalized product string."""
        target = (category_hint or query or "").strip().lower()
        return target if target else None

    @classmethod
    def extract_known_preferences(
        cls,
        query: str,
        constraints: Optional[Dict[str, Any]] = None,
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Universal structured extractor. Preserves explicitly stated requirements,
        previous confirmed preferences, and constraint-parser outputs without
        relying on category-specific regex silos.
        """
        q = (query or "").strip()
        q_low = q.lower()
        c = constraints or {}
        st = active_state or {}
        known: Dict[str, Any] = {}

        # 1. Inherit previously recorded known preferences from active session
        for prev_k, prev_v in (st.get("known_preferences") or {}).items():
            if prev_v is not None:
                known[prev_k] = prev_v
        for prev_k, prev_v in (c.get("known_preferences") or {}).items():
            if prev_v is not None:
                known[prev_k] = prev_v

        # 2. Dynamic Aspect Filters (from Structured Constraint Parser / Semantic Parser)
        aspects = {**(st.get("aspect_filters") or {}), **(c.get("aspect_filters") or {})}
        for asp_name, asp_val in aspects.items():
            if asp_val is not None:
                known[f"aspect:{asp_name}"] = asp_val
                # Normalize common aspect aliases
                norm_key = str(asp_name).lower().replace(" ", "_")
                known[norm_key] = asp_val

        # 3. Budget & Price Ranges (Preserve both min and max)
        price_max = c.get("price_max") or st.get("price_max")
        price_min = c.get("price_min") or st.get("price_min")
        if price_max is None or price_min is None:
            # Range: "$200 to $500", "between 200 and 500", "£200 - £500"
            m_range = re.search(r"(?:between|[$£€¥₹₩₽₪₫])?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:-|to|and)\s*[$£€¥₹₩₽₪₫]?\s*(\d[\d,]*(?:\.\d+)?)", q_low)
            if m_range:
                try:
                    v1 = float(m_range.group(1).replace(",", ""))
                    v2 = float(m_range.group(2).replace(",", ""))
                    price_min = min(v1, v2)
                    price_max = max(v1, v2)
                except ValueError:
                    pass
            if price_max is None:
                m_max = re.search(r"(?:under|below|less\s+than|max(?:imum)?|budget(?:\s+is|\s+of)?|up\s+to|[$£€¥₹₩₽₪₫])\s*[$£€¥₹₩₽₪₫]?\s*(\d[\d,]*(?:\.\d+)?)", q_low)
                if m_max:
                    try:
                        price_max = float(m_max.group(1).replace(",", ""))
                    except ValueError:
                        pass
            if price_min is None:
                m_min = re.search(r"(?:above|over|more\s+than|min(?:imum)?|at\s+least)\s*[$£€¥₹₩₽₪₫]?\s*(\d[\d,]*(?:\.\d+)?)", q_low)
                if m_min:
                    try:
                        price_min = float(m_min.group(1).replace(",", ""))
                    except ValueError:
                        pass

        if price_max is not None:
            known["price_max"] = price_max
            known["budget"] = price_max
        if price_min is not None:
            known["price_min"] = price_min
            if "budget" not in known:
                known["budget"] = price_min

        # 4. Condition
        conds = c.get("conditions") or st.get("conditions")
        if not conds:
            m_cond = re.search(
                r"\b(brand\s+new|new\s+condition|\bnew\b|open[-\s]*box|refurbished|certified\s+refurbished|pre[-\s]*owned|used|like\s+new)\b",
                q_low,
            )
            if m_cond and not re.search(r"\bnew\s+(?:balance|york|zealand|era|arrival|look|england|wave|classic|edition|city|world|order|release)\b", q_low):
                conds = m_cond.group(1).strip()
        if conds:
            known["condition"] = conds

        # 5. Brand & Specific Model
        brand = (
            c.get("brand")
            or c.get("preferred_brand")
            or aspects.get("Brand")
            or st.get("brand")
            or st.get("preferred_brand")
        )
        if brand and not is_delegation_value(brand):
            known["brand"] = brand
        elif brand and is_delegation_value(brand):
            known.pop("brand", None)

        model = c.get("model") or st.get("model") or aspects.get("Model")
        if model:
            known["model"] = model

        # 6. Deals, Savings & Shipping
        if c.get("deals_and_savings") or c.get("price_preference") or re.search(r"\b(deals?|discounts?|discounted|bargains?|best\s+value|on\s+sale|good\s+deals?)\b", q_low):
            known["deals"] = True
        if c.get("free_shipping") or re.search(r"\bfree\s+shipping\b", q_low):
            known["shipping"] = "free_shipping"

        # 7. Intended Use / Purpose
        use_case = c.get("use_case") or st.get("use_case") or c.get("intended_use") or st.get("intended_use")
        if use_case:
            known["use_case"] = use_case
        else:
            m_for = re.search(r"\bfor\s+([a-zA-Z0-9\s/&'-]{3,35})\b", q_low)
            if m_for:
                cand_use = m_for.group(1).strip()
                if not any(w in cand_use for w in ("sale", "free", "me", "under", "dollars", "bucks", "cheap")):
                    known["use_case"] = cand_use

        # 8. Numeric Measurements & Generic Specifications (Universal, Category-Agnostic)
        # Dimensions, capacity, RAM, storage, size, power etc.
        m_specs = re.findall(r"\b(\d+(?:\.\d+)?\s*[a-zA-Z\"%]+|\d+\s*x\s*\d+)\b", q_low)
        if m_specs:
            known["specifications"] = m_specs

        return known

    @classmethod
    def is_explicit_show_options_request(cls, query: str) -> bool:
        """Determines if the user explicitly wants to view options, delegate, or skip interview."""
        if not query:
            return False
        if is_delegation_value(query):
            return True
        q_low = str(query).lower().strip()
        return bool(
            re.search(
                r"\b(show\s+(?:me\s+)?(?:the\s+)?(?:best\s+)?(?:options?|results?|listings?|deals?|matches?)|just\s+show|search\s+now|recommend\s+now|you\s+(?:decide|suggest|pick|choose)|skip|no\s+preference|show\s+options)\b",
                q_low,
            )
        )

    @classmethod
    def analyze_preferences(
        cls,
        query: str,
        constraints: Optional[Dict[str, Any]] = None,
        discovery_report: Optional[Dict[str, Any]] = None,
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Universal Search Readiness & Preference Analyzer.
        Decides whether to search immediately (search-first architecture) or ask a
        targeted, inventory-grounded clarification question.
        """
        c = constraints or {}
        st = active_state or {}
        q = (query or "").strip()
        q_low = q.lower()

        product = (
            c.get("search_query")
            or c.get("product_category")
            or st.get("pending_category")
            or st.get("product_category")
            or st.get("search_query")
            or q
        )
        if not product or not str(product).strip():
            return {
                "product": None,
                "schema_key": None,
                "known_preferences": {},
                "missing_required": ["product"],
                "missing_secondary": [],
                "next_action": "ASK_PRODUCT_CLARIFICATION",
            }

        known = cls.extract_known_preferences(q, c, st)
        known["_product"] = str(product)
        prod_low = str(product).lower().strip()

        # Explicit skip / show options / interview completed -> Search immediately
        if cls.is_explicit_show_options_request(q) or st.get("preference_discovery_completed"):
            if is_delegation_value(q):
                known["user_delegated"] = True
                known["delegated"] = True
            return {
                "product": product,
                "schema_key": None,
                "known_preferences": known,
                "missing_required": [],
                "missing_secondary": [],
                "next_action": "SEARCH_PRODUCTS",
            }

        # Genuine Ambiguity Check (umbrella or abstract terms without clear product identity)
        AMBIGUOUS_ABSTRACT_TERMS = {"gift", "gifts", "item", "items", "thing", "things", "stuff", "product", "something"}
        if any(w in prod_low.split() for w in AMBIGUOUS_ABSTRACT_TERMS) or (st.get("product_subtype") == "unresolved" and not st.get("subtype_resolved")):
            return {
                "product": product,
                "schema_key": None,
                "known_preferences": known,
                "missing_required": ["product_subtype"],
                "missing_secondary": [],
                "next_action": "ASK_PRODUCT_CLARIFICATION",
            }

        # Pragmatic Search Readiness Gate:
        # A search is actionable if any of the following hold:
        # 1. Product is a concrete commodity or specific multi-word item
        # 2. User supplied any constraint (budget, brand, model, condition, aspect, specs)
        # 3. Existing candidates or inventory metadata already exist
        # 4. A prior discovery turn has already completed
        specific_count = sum(
            1 for k in known
            if k not in {"_product", "_schema_key", "deals", "shipping"}
        )
        has_actionable_constraints = (
            "budget" in known
            or "brand" in known
            or "model" in known
            or "specifications" in known
            or "condition" in known
            or any(k.startswith("aspect:") for k in known)
            or specific_count >= 1
            or len(prod_low.split()) >= 2
        )

        has_candidates = bool(
            st.get("items")
            or st.get("displayed_items")
            or st.get("candidates")
            or (isinstance(discovery_report, dict) and discovery_report.get("available_aspect_names"))
        )

        discovery_turns = int(st.get("preference_discovery_turns") or 0)

        # Immediate Search First: Ground the conversation in real inventory facts!
        if has_actionable_constraints or discovery_turns >= 1 or has_candidates:
            return {
                "product": product,
                "schema_key": None,
                "known_preferences": known,
                "missing_required": [],
                "missing_secondary": [],
                "next_action": "SEARCH_PRODUCTS",
            }

        # Broad discovery: Query is a bare product without constraints (e.g. "laptops", "shoes")
        # Identify top missing high-impact attributes from inventory metadata if available
        missing_req: List[str] = []
        if "budget" not in known:
            missing_req.append("budget")

        avail_aspects: List[str] = []
        if isinstance(discovery_report, dict):
            avail_aspects = [
                str(a) for a in (discovery_report.get("available_aspect_names") or [])
                if str(a).lower() not in {"brand", "mpn", "upc", "ean", "model", "custom bundle"}
            ]
        if avail_aspects:
            missing_req.append(f"aspect:{avail_aspects[0]}")
        elif "use_case" not in known:
            missing_req.append("use_case")

        return {
            "product": product,
            "schema_key": None,
            "known_preferences": known,
            "missing_required": missing_req,
            "missing_secondary": ["condition", "brand"],
            "next_action": "ASK_PREFERENCE" if discovery_turns == 0 else "SEARCH_PRODUCTS",
        }

    @classmethod
    def decide_next_action(cls, context: Dict[str, Any]) -> str:
        """Determines next consultative action based on dynamic inventory readiness."""
        if not context.get("product"):
            return "ASK_PRODUCT_CLARIFICATION"
        if "next_action" in context:
            return str(context["next_action"])
        analysis = cls.analyze_preferences(
            query=str(context.get("query") or context.get("product") or ""),
            constraints=context.get("constraints"),
            discovery_report=context.get("discovery_report"),
            active_state=context.get("active_state"),
        )
        return analysis["next_action"]

    @classmethod
    def build_discovery_turn(
        cls,
        query: str,
        constraints: Optional[Dict[str, Any]] = None,
        discovery_report: Optional[Dict[str, Any]] = None,
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Constructs an authentic, inventory-grounded consultative question and chips.
        Returns None when search is actionable or already grounded.
        """
        st = active_state or {}
        c = constraints or {}
        analysis = cls.analyze_preferences(query, c, discovery_report, st)
        next_action = analysis["next_action"]

        if next_action not in {"ASK_PRODUCT_CLARIFICATION", "ASK_CLARIFICATION", "ASK_PREFERENCE"}:
            return None

        known = analysis["known_preferences"]
        missing_req = analysis["missing_required"]
        prod_disp = str(analysis.get("product") or query or "item").strip()
        discovery_turns = int(st.get("preference_discovery_turns") or 0)

        if next_action == "ASK_PRODUCT_CLARIFICATION":
            speech = (
                f"Sure! I can help you find a suitable {prod_disp}. "
                "Could you clarify the specific type, style, or main use you have in mind?"
            )
            chips = ["Show Options Now"]
            return {
                "speech_response": speech,
                "suggested_chips": chips,
                "consultation_mode": "PRODUCT_CLARIFICATION",
                "is_interview": True,
                "is_product_clarification": True,
                "interview_category": prod_disp,
                "interview_stage": "product_clarification",
                "known_preferences": known,
                "missing_preferences": missing_req,
                "next_action": next_action,
                "pending_slot": {
                    "slot_type": "product_clarification",
                    "field": "product_subtype",
                    "question": speech,
                    "offered_options": chips,
                },
            }

        # Dynamic, Inventory-Grounded Question Generation
        # Uses real aspect distributions or evidence when present
        evidence = st.get("search_evidence") or {}
        aspect_dists = evidence.get("aspect_distributions") or {}
        chips: List[str] = []

        # If live aspect evidence is available, surface real choices across ANY category
        noise_aspects = {"mpn", "upc", "ean", "isbn", "custom bundle", "bundle description", "modified item", "country/region of manufacture", "california prop 65 warning"}
        for asp_name, vals in aspect_dists.items():
            if asp_name.lower() not in noise_aspects and isinstance(vals, dict):
                top_vals = sorted(vals.items(), key=lambda x: x[1], reverse=True)[:2]
                for tv, _ in top_vals:
                    if tv and str(tv) not in chips:
                        chips.append(str(tv))
                if len(chips) >= 4:
                    break

        if not chips and isinstance(discovery_report, dict):
            for a in discovery_report.get("available_aspect_names", [])[:3]:
                chips.append(f"By {a}")

        if not chips:
            chips = ["Top Rated", "Best Deals", "Brand New", "Free Shipping Only", "Show Options Now"]
        else:
            chips = chips[:4] + ["Show Options Now"]

        # Build natural conversational question without rigid schema templates
        ask_parts = []
        if "budget" in missing_req:
            ask_parts.append("approximate budget")
        for m in missing_req:
            if m.startswith("aspect:"):
                ask_parts.append(f"preferred {m.split(':', 1)[1]}")
            elif m != "budget":
                ask_parts.append(m.replace("_", " "))

        joined_ask = ", ".join(ask_parts) if ask_parts else "your target budget or preferred features"
        speech = (
            f"I can help you find the best {prod_disp}. "
            f"To narrow down the options, could you share your {joined_ask}? "
            "You can also ask me to show available options right away."
        )

        return {
            "speech_response": speech,
            "suggested_chips": chips[:5],
            "consultation_mode": "CATEGORY_INTERVIEW",
            "is_interview": True,
            "interview_category": prod_disp,
            "interview_stage": f"pref_step_{discovery_turns + 1}",
            "known_preferences": known,
            "missing_preferences": missing_req,
            "next_action": next_action,
            "pending_slot": {
                "slot_type": "preference_discovery",
                "field": missing_req[0] if missing_req else "budget",
                "question": speech,
                "offered_options": chips[:5],
            },
        }

    @staticmethod
    def _strip_invented_price_chips(chips: List[str]) -> List[str]:
        """Strip invented price chips unless grounded in actual inventory."""
        cleaned: List[str] = []
        for chip in chips or []:
            text = str(chip or "").strip()
            if not text:
                continue
            if re.fullmatch(r"(?:under|below|over|above|around|about|up\s+to)?\s*[$£€¥₹₩₽₪₫]?\s*\d[\d,]*(?:\.\d+)?\s*", text, re.I):
                continue
            cleaned.append(text)
        return cleaned
