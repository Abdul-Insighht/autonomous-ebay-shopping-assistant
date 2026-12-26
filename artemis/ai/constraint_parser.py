"""Universal, zero-hardcoding constraint parser for eBay shopping assistant.
Pure linguistic syntax, monetary standards, and mathematical quantity extraction.
ZERO product-specific dictionaries, ZERO brand lists, ZERO unit blacklists.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from artemis.core.config import settings

logger = logging.getLogger(__name__)

# Standard Currency tokens for validation
CURRENCY_TOKENS = {
    "usd", "dollar", "dollars", "buck", "bucks",
    "eur", "euro", "euros",
    "gbp", "pound", "pounds",
    "pkr", "rs", "rupee", "rupees",
    "cad", "aud", "cents"
}

# Standard grammatical prepositions/conjunctions that are never physical units
GRAMMATICAL_STOP_WORDS = {
    "with", "and", "or", "for", "in", "at", "to", "from", "of", "under",
    "above", "by", "is", "are", "on", "than", "the", "a", "an", "has", "have"
}

# Official eBay Browse API Condition protocol names
PROTOCOL_CONDITIONS = ("New", "Open box", "Refurbished", "Used")


def attach_request_contract(
    constraints: Dict[str, Any],
    original_prompt: str,
    requested_requirements: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Attaches buyer provenance and request metadata cleanly to constraints."""
    res = dict(constraints)
    res["raw_query"] = original_prompt
    if requested_requirements:
        res["requested_requirements"] = requested_requirements
    elif "requirements" in res and not res.get("requested_requirements"):
        res["requested_requirements"] = res["requirements"]
    return res


class ConstraintParser:
    """Universal natural language constraint parser.
    Zero product-specific heuristics, zero brand/model lists, zero category if-ladders.
    """

    _llm_failure_until: float = 0.0

    @classmethod
    def normalize_aspect_value(cls, val: Any) -> Any:
        """Enforces clean whitespace and canonical casing for aspect values."""
        if isinstance(val, list):
            return [cls.normalize_aspect_value(v) for v in val]
        s = str(val or "").strip()
        # Canonical space normalization for dimensional units (e.g., 256GB -> 256 GB)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*([a-zA-Z]+)", r"\1 \2", s)
        return s

    @classmethod
    def _is_monetary_token(cls, word: str) -> bool:
        """Check if an alphabetic token represents currency."""
        w = word.lower().strip()
        return w in CURRENCY_TOKENS

    @classmethod
    def _extract_currency_and_price(cls, q: str) -> Tuple[Optional[float], Optional[float], Optional[str], Optional[float]]:
        """Universal currency and price bounds extraction using standard numeric and monetary syntax.
        ZERO unit blacklists: Any number followed by a non-monetary word is strictly NOT a price.
        """
        detected_curr = None
        q_lower = q.lower()

        # Universal currency symbol detection
        if re.search(r"\b(?:pkr|rs\.?|rupees?)\b", q_lower):
            detected_curr = "PKR"
        elif re.search(r"\b(?:eur|euro|euros)\b|€", q_lower):
            detected_curr = "EUR"
        elif re.search(r"\b(?:gbp|pounds?)\b|£", q_lower):
            detected_curr = "GBP"
        elif re.search(r"\b(?:cad|c\$)\b", q_lower):
            detected_curr = "CAD"
        elif re.search(r"\b(?:aud|a\$)\b", q_lower):
            detected_curr = "AUD"
        elif re.search(r"\b(?:usd|dollars?|bucks)\b|\$", q_lower):
            detected_curr = "USD"

        price_max: Optional[float] = None
        price_min: Optional[float] = None
        soft_target: Optional[float] = None

        # 1. Price Range: "between $X and $Y" or "$X to $Y"
        range_match = re.search(
            r"\b(?:between|from)\s+[\$€£]?\s*(\d+(?:\.\d+)?)\s*(?:and|to|-)\s+[\$€£]?\s*(\d+(?:\.\d+)?)\b",
            q_lower,
        )
        if range_match:
            v1, v2 = float(range_match.group(1)), float(range_match.group(2))
            price_min, price_max = min(v1, v2), max(v1, v2)

        # 2. Maximum / Ceiling: "under $X", "below $X", "max $X", "budget is/of $X", "in $X budget", "<= $X"
        if price_max is None:
            max_match = re.search(
                r"\b(?:under|below|less\s+than|max|maximum|budget(?:\s+(?:is|of|around|up\s+to|max))?|up\s+to|<=?)\s*([\$€£]?\s*\d+(?:\.\d+)?)\s*([a-zA-Z]*)",
                q_lower,
            )
            if not max_match:
                max_match = re.search(
                    r"\b(?:in|within|for)\s+([\$€£]?\s*\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s+budget\b",
                    q_lower,
                )
            if max_match:
                raw_num = re.sub(r"[\$€£\s]", "", max_match.group(1))
                following_word = max_match.group(2).strip()
                # PURE UNIVERSAL RULE: If followed by an alphabetic word and that word is NOT currency, it is a measurement, NOT a price!
                if raw_num and (not following_word or cls._is_monetary_token(following_word)):
                    candidate = float(raw_num)
                    # Year guard (e.g. "under 2020" when no currency symbol is present)
                    has_curr_sym = any(sym in max_match.group(1) for sym in ("$", "€", "£")) or cls._is_monetary_token(following_word)
                    if not (1900 <= candidate <= 2099 and not has_curr_sym):
                        price_max = candidate

        # 3. Minimum / Floor: "over $X", "above $X", "min $X", "at least $X", ">= $X"
        if price_min is None:
            min_match = re.search(
                r"\b(?:over|above|more\s+than|min|minimum|at\s+least|>=?)\s*([\$€£]?\s*\d+(?:\.\d+)?)\s*([a-zA-Z]*)",
                q_lower,
            )
            if min_match:
                raw_num = re.sub(r"[\$€£\s]", "", min_match.group(1))
                following_word = min_match.group(2).strip()
                if raw_num and (not following_word or cls._is_monetary_token(following_word)):
                    candidate = float(raw_num)
                    has_curr_sym = any(sym in min_match.group(1) for sym in ("$", "€", "£")) or cls._is_monetary_token(following_word)
                    if not (1900 <= candidate <= 2099 and not has_curr_sym):
                        price_min = candidate

        # 4. Explicit Currency Symbol with Number (e.g. "$800", "€450")
        if price_max is None and price_min is None:
            explicit_sym = re.search(r"([\$€£])\s*(\d+(?:\.\d+)?)\b", q)
            if explicit_sym:
                val = float(explicit_sym.group(2))
                price_max = val
                soft_target = val

        return price_max, price_min, detected_curr, soft_target

    @staticmethod
    def _clean_use_case(val: Any) -> Optional[str]:
        if not val or not isinstance(val, str):
            return None
        v_clean = val.strip()
        v_low = v_clean.lower()
        if re.match(r"^(?:buy(?:ing)?|purchas(?:e|ing)|get(?:ting)?|shop(?:ping)?|look(?:ing)?\s+for|find(?:ing)?|order(?:ing)?|need(?:ing)?|want(?:ing)?)\b", v_low):
            return None
        if v_low in {"buy", "purchase", "shopping", "personal", "general", "use", "using", "me", "myself", "ebay", "sale", "online"}:
            return None
        return v_clean

    @classmethod
    def _deterministic_fallback(cls, query: str) -> Dict[str, Any]:
        """Pure, domain-agnostic linguistic & quantitative fallback extraction.
        ZERO product dictionaries, ZERO brand lists, ZERO unit blacklists.
        """
        q_raw = query.strip()
        q_clean = q_raw
        q_lower = q_clean.lower()

        # 1. Universal Currency and Price Extraction
        p_max, p_min, detected_curr, soft_target = cls._extract_currency_and_price(q_clean)

        # 2. Universal Protocol Condition Extraction
        conditions: List[str] = []
        if re.search(r"\b(?:brand\s+new|new)\b", q_lower):
            conditions.append("New")
        if re.search(r"\b(?:open\s*box|like\s*new)\b", q_lower):
            conditions.append("Open box")
        if re.search(r"\b(?:refurbished|certified\s+refurbished|seller\s+refurbished)\b", q_lower):
            conditions.append("Refurbished")
        if re.search(r"\b(?:used|pre-?owned)\b", q_lower):
            conditions.append("Used")

        # 3. Universal Use-Case & Purpose Extraction (Linguistic Prepositions)
        use_case = None
        purpose_match = re.search(
            r"\b(?:intended\s+for|used\s+for|good\s+for|suited\s+for|ideal\s+for|need(?:\s+it)?\s+for|for)\s+([a-zA-Z0-9\s/&'-]+?)(?=\s+(?:under|below|less\s+than|above|[\$€£]|\d+\s*[a-zA-Z]+|with|in|at|and\s+has|and\s+with)|[.,;!?]|$)",
            q_lower,
            re.I,
        )
        if purpose_match:
            candidate_uc = purpose_match.group(1).strip()
            candidate_uc = re.sub(r"^(?:my|a|an|the|some)\s+", "", candidate_uc).strip()
            if candidate_uc and len(candidate_uc) >= 3 and candidate_uc not in {"sale", "ebay", "me", "shipping"}:
                use_case = candidate_uc

        # 4. Pure Universal Measurement Extraction
        # Captures ANY number followed by any alphabetic unit (without predicting aspect names)
        # Category taxonomy will bind these measurements to applicable leaf aspects dynamically!
        aspect_filters: Dict[str, List[str]] = {}
        all_measurements: List[str] = []

        meas_matches = re.finditer(r"\b(\d+(?:\.\d+)?)\s*([a-zA-Z\"%]+)\b", q_clean)
        for mm in meas_matches:
            val_str = mm.group(1)
            raw_unit = mm.group(2).strip()
            # If unit is currency or grammatical word, skip
            if cls._is_monetary_token(raw_unit) or raw_unit.lower() in GRAMMATICAL_STOP_WORDS:
                continue
            all_measurements.append(f"{val_str} {raw_unit}")

        if all_measurements:
            aspect_filters["_measurements"] = all_measurements

        # 5. Buying Options & Standard Marketplace Directives
        buying_option = None
        if re.search(r"\b(?:buy\s+it\s+now|fixed\s+price|bin)\b", q_lower):
            buying_option = "FIXED_PRICE"
        elif re.search(r"\b(?:auctions?|bids?|bidding)\b", q_lower):
            buying_option = "AUCTION"

        returns_accepted = None
        if re.search(r"\breturns?\s*(?:accepted|allowed)\b", q_lower):
            returns_accepted = True

        free_shipping = bool(re.search(r"\bfree\s+(?:shipping|delivery|postage)\b", q_lower))

        # 6. Construct Clean Product Search Query
        # Strip pure filter directives so search query remains pure product semantics
        sq = q_clean
        sq = re.sub(r"\b(?:under|below|less\s+than|above|over|more\s+than|budget(?:\s*of)?)\s*[\$€£]?\s*(?:\d+(?:\.\d+)?)?\b", " ", sq, flags=re.I)
        sq = re.sub(r"\b(?:max|min)\s*(?:of\s*)?[\$€£]?\s*\d+(?:\.\d+)?\b", " ", sq, flags=re.I)
        sq = re.sub(r"[\$€£]\s*\d+(?:\.\d+)?\b", " ", sq)
        sq = re.sub(r"\b(?:free\s+shipping|free\s+returns|buy\s+it\s+now|fixed\s+price|auction)\b", " ", sq, flags=re.I)
        sq = re.sub(r"\b(?:brand\s+new|open\s+box|certified\s+refurbished|refurbished|used|pre-owned)\b", " ", sq, flags=re.I)
        sq = " ".join(sq.split()).strip()

        # Dynamic Category Resolution grounding via shared taxonomy resolver
        cat_id: Optional[str] = None
        try:
            from backend.ebay.category_resolver import CategoryResolver
            cat_id, _, _ = CategoryResolver.resolve_category_sync(sq or q_clean)
        except Exception:
            pass

        return {
            "search_query": sq or q_clean,
            "category_id": cat_id,
            "price_max": p_max,
            "price_min": p_min,
            "soft_price_target": soft_target,
            "currency": detected_curr,
            "conditions": conditions,
            "aspect_filters": aspect_filters,
            "use_case": use_case,
            "buying_option": buying_option,
            "returns_accepted": returns_accepted,
            "free_shipping": free_shipping,
            "source": "deterministic_fallback",
        }

    @classmethod
    async def parse(cls, user_prompt: str) -> Dict[str, Any]:
        """Parses user speech/prompt into eBay structured constraints.
        Attempts fast Gemini structured extraction; falls back safely to deterministic parser.
        """
        clean_prompt = user_prompt.strip()
        det = cls._deterministic_fallback(clean_prompt)

        # Structured Gemini NLU extraction when API key is configured
        now = time.time()
        if settings.GEMINI_API_KEY and now >= cls._llm_failure_until:
            models_to_try = [settings.GEMINI_LITE_MODEL, settings.GEMINI_CORE_MODEL]
            system_prompt = (
                "You are a universal e-commerce intent parser for eBay. "
                "The two-way conversation operates strictly in English. "
                "Extract buyer constraints into structured JSON strictly in English: search_query, category_id, "
                "price_min, price_max, currency, conditions, aspect_filters, soft_preferences, and use_case. "
                "CRITICAL: Treat any user budget as a maximum price constraint in price_max (numeric). "
                "NEVER put budget, price, price_max, price_min, currency, or use_case inside aspect_filters. "
                "Never invent non-existent categories or arbitrary model codes. "
                "All extracted queries, attributes, and text must be strictly in English."
            )
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": system_prompt},
                            {"text": f"User Request: {clean_prompt}"},
                        ]
                    }
                ],
                "generationConfig": {
                    "temperature": 0.0,
                    "responseMimeType": "application/json",
                },
            }
            from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
            llm_resp = await llm_gateway.generate(
                system_prompt=system_prompt,
                user_prompt=f"User shopping request: {clean_prompt}",
                tier=LLMTaskTier.FAST,
                temperature=0.0,
                max_tokens=400,
                response_json=True,
                allow_openai_fallback=False,
                timeout_override=2.5,
                caller="constraint_parser",
            )
            if llm_resp and isinstance(llm_resp.parsed_json, dict):
                cls._llm_failure_until = 0.0
                parsed = llm_resp.parsed_json
                parsed["source"] = f"{llm_resp.provider}_{llm_resp.model}"

                # Reinforce with deterministic bounds & boolean filter safety
                for _det_key in ("price_max", "price_min", "conditions", "search_query", "currency", "category_id", "buying_option", "returns_accepted", "free_shipping"):
                    if parsed.get(_det_key) in (None, "", [], {}) and det.get(_det_key) not in (None, "", [], {}):
                        parsed[_det_key] = det[_det_key]

                parsed["use_case"] = cls._clean_use_case(parsed.get("use_case")) or cls._clean_use_case(det.get("use_case"))
                from backend.filters.runtime_policy import normalize_constraints
                return attach_request_contract(normalize_constraints(parsed, clean_prompt), clean_prompt)
            cls._llm_failure_until = time.time() + 30.0

        # Deterministic extraction fallback
        det["use_case"] = cls._clean_use_case(det.get("use_case"))
        from backend.filters.runtime_policy import normalize_constraints
        return attach_request_contract(normalize_constraints(det, clean_prompt), clean_prompt)


constraint_parser = ConstraintParser()
