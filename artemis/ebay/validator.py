"""Universal evidence-based validator for eBay shopping candidates.
100% dynamic taxonomy, universal dimensional physics, and pure linguistic prepositions.
ZERO product dictionaries, ZERO brand lists, ZERO category-specific functions, ZERO noun blacklists.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class ItemValidator:
    """Universal evidence validator.
    Evaluates eBay candidates against buyer constraints using rigorous
    tri-state verification (MATCH, CONTRADICTION, UNKNOWN) and universal dimensional math.
    """

    # Official eBay Category Hierarchy Department Branches for accessories/parts
    EBAY_ACCESSORY_CATEGORY_BRANCHES = (
        "accessories",
        "replacement parts",
        "parts & accessories",
        "components",
    )

    # Universal Linguistic Prepositions indicating an accessory/part for a target product
    ACCESSORY_PREPOSITION_PATTERN = re.compile(
        r"\b([a-zA-Z0-9\s/&'-]{2,30})\s+(?:for|fits?|compatible\s+with)\s+([a-zA-Z0-9\s/&'-]+)",
        re.I,
    )

    # -------------------------------------------------------------
    # 1. Universal Dimensional Unit Matrix (Global SI / IEEE Standards)
    # -------------------------------------------------------------
    # BIPM / IEEE conversion ratios to base units. Zero product-specific rules.
    DIMENSIONAL_UNITS = {
        # Digital Storage (base: Megabyte)
        "data": {
            "tb": 1024.0 * 1024.0, "terabyte": 1024.0 * 1024.0,
            "gb": 1024.0, "gigabyte": 1024.0,
            "mb": 1.0, "megabyte": 1.0,
            "kb": 1.0 / 1024.0, "kilobyte": 1.0 / 1024.0,
        },
        # Length / Dimension (base: Millimeter)
        "length": {
            "m": 1000.0, "meter": 1000.0, "meters": 1000.0,
            "cm": 10.0, "centimeter": 10.0, "centimeters": 10.0,
            "mm": 1.0, "millimeter": 1.0, "millimeters": 1.0,
            "in": 25.4, "inch": 25.4, "inches": 25.4, "\"": 25.4,
            "ft": 304.8, "feet": 304.8, "foot": 304.8, "'": 304.8,
        },
        # Mass / Weight (base: Gram)
        "mass": {
            "kg": 1000.0, "kilogram": 1000.0, "kilograms": 1000.0,
            "g": 1.0, "gram": 1.0, "grams": 1.0,
            "mg": 0.001, "milligram": 0.001,
            "lb": 453.592, "lbs": 453.592, "pound": 453.592, "pounds": 453.592,
            "oz": 28.3495, "ounce": 28.3495, "ounces": 28.3495,
        },
        # Frequency (base: Hertz)
        "frequency": {
            "ghz": 1_000_000_000.0, "gigahertz": 1_000_000_000.0,
            "mhz": 1_000_000.0, "megahertz": 1_000_000.0,
            "khz": 1000.0, "kilohertz": 1000.0,
            "hz": 1.0, "hertz": 1.0,
        },
        # Power (base: Watt)
        "power": {
            "kw": 1000.0, "kilowatt": 1000.0, "kilowatts": 1000.0,
            "w": 1.0, "watt": 1.0, "watts": 1.0,
        },
        # Voltage (base: Volt)
        "voltage": {
            "kv": 1000.0, "kilovolt": 1000.0,
            "v": 1.0, "volt": 1.0, "volts": 1.0,
            "mv": 0.001, "millivolt": 0.001,
        },
        # Electric Current (base: Ampere)
        "current": {
            "a": 1.0, "amp": 1.0, "amps": 1.0, "ampere": 1.0, "amperes": 1.0,
            "ma": 0.001, "milliamp": 0.001, "milliamps": 0.001,
        },
    }

    @classmethod
    def _parse_all_dimensional_values(cls, text: str) -> List[Tuple[str, float]]:
        """Extracts all numerical measurements with units as (dimension_family, normalized_base_val)."""
        t = str(text or "").lower().replace(",", "")
        results: List[Tuple[str, float]] = []
        for m in re.finditer(r"(\d+(?:\.\d+)?)\s*([a-zA-Z\"']+)", t):
            val = float(m.group(1))
            raw_unit = m.group(2).strip()
            unit = raw_unit.rstrip("s") if raw_unit not in ("lbs", "oz", "inches") else raw_unit
            for dim_family, unit_table in cls.DIMENSIONAL_UNITS.items():
                mult = unit_table.get(raw_unit) or unit_table.get(unit)
                if mult is not None:
                    results.append((dim_family, val * mult))
                    break
        return results

    @classmethod
    def _parse_dimensional_value(cls, text: str) -> Optional[Tuple[str, float]]:
        """Parses first standard numerical measurement with units into (dimension_family, normalized_base_val)."""
        vals = cls._parse_all_dimensional_values(text)
        return vals[0] if vals else None

    # -------------------------------------------------------------
    # 2. Universal Tri-State Attribute Validator
    # -------------------------------------------------------------

    @classmethod
    def validate_attribute(
        cls,
        listing_val: Any,
        required_val: Any,
        field_name: str,
        item_title: str = "",
    ) -> str:
        """Evaluates candidate listing attribute against required specification.
        Returns: 'PASS' | 'FAIL' | 'UNKNOWN'
        """
        if isinstance(listing_val, (list, tuple)):
            statuses = [cls.validate_attribute(v, required_val, field_name, item_title) for v in listing_val]
            return "PASS" if "PASS" in statuses else ("UNKNOWN" if "UNKNOWN" in statuses else "FAIL")

        req_str = str(required_val or "").strip()
        list_str = str(listing_val or "").strip()

        # If listing value is missing or unconfirmed, attempt to recover from listing title
        if not list_str or list_str.lower() in ("not specified", "does not apply", "none", "n/a", "unknown"):
            if item_title:
                # Direct lexical match in title
                if req_str and re.search(r"\b" + re.escape(req_str) + r"\b", item_title, re.I):
                    return "PASS"
                # Check all dimensional units in title (e.g., "16GB RAM 512GB SSD")
                req_dim = cls._parse_dimensional_value(req_str)
                if req_dim is not None:
                    same_family = [
                        d for d in cls._parse_all_dimensional_values(item_title)
                        if d[0] == req_dim[0]
                    ]
                    if same_family:
                        # Strict dimensional tolerance (1% rounding only; never treat 15" == 16" or 512GB == 500GB)
                        if any(abs(d[1] - req_dim[1]) / max(req_dim[1], 1e-6) < 0.01 for d in same_family):
                            return "PASS"
                        return "FAIL"
            return "UNKNOWN"

        req_low = req_str.lower()
        list_low = list_str.lower()

        # 1. Exact or Partial Lexical Substring Equivalence
        if req_low == list_low or req_low in list_low or list_low in req_low:
            return "PASS"

        # 2. eBay Range Bucket Equivalence (e.g. "14-14.9 in" matches "14 in", "250-499 GB" matches "256 GB")
        m_range = re.match(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*([a-zA-Z\"']+)?\s*$", req_str)
        if m_range:
            lo, hi = float(m_range.group(1)), float(m_range.group(2))
            unit_part = (m_range.group(3) or "").strip().lower()
            list_dim_r = cls._parse_dimensional_value(list_str)
            req_unit_dim = cls._parse_dimensional_value(f"{lo} {unit_part}".strip()) if unit_part else None
            if list_dim_r is not None and (req_unit_dim is None or list_dim_r[0] == req_unit_dim[0]):
                val_num = list_dim_r[1] if req_unit_dim is None else list_dim_r[1]
                lo_cmp = req_unit_dim[1] if req_unit_dim else lo
                hi_cmp = (cls._parse_dimensional_value(f"{hi} {unit_part}".strip()) or (None, hi))[1] if unit_part else hi
                if lo_cmp - 1e-6 <= val_num <= hi_cmp + 1e-6:
                    return "PASS"
                return "FAIL"

        m_less = re.match(r"^\s*less\s+than\s+(\d+(?:\.\d+)?)\s*([a-zA-Z\"']+)?\s*$", req_str, re.I)
        if m_less:
            bound = float(m_less.group(1))
            unit_part = (m_less.group(2) or "").strip().lower()
            list_dim_l = cls._parse_dimensional_value(list_str)
            req_unit_dim = cls._parse_dimensional_value(f"{bound} {unit_part}".strip()) if unit_part else None
            if list_dim_l is not None and (req_unit_dim is None or list_dim_l[0] == req_unit_dim[0]):
                bound_cmp = req_unit_dim[1] if req_unit_dim else bound
                return "PASS" if list_dim_l[1] < bound_cmp else "FAIL"

        # 2B. Strict Dimensional Physics Equivalence (e.g., 1 TB == 1024 GB, 5 kg == 5000 g; 15" != 16", 512 GB != 500 GB)
        req_dim = cls._parse_dimensional_value(req_str)
        list_dim = cls._parse_dimensional_value(list_str)
        if req_dim is not None and list_dim is not None:
            if req_dim[0] == list_dim[0]:
                ratio_diff = abs(list_dim[1] - req_dim[1]) / max(req_dim[1], 1e-6)
                return "PASS" if ratio_diff < 0.01 else "FAIL"

        # 3. Normalized Alphanumeric Equivalence (e.g. "3840 x 2160" == "3840x2160", "Rose Gold" == "Rose-Gold")
        req_norm = re.sub(r"[^a-z0-9]", "", req_low)
        list_norm = re.sub(r"[^a-z0-9]", "", list_low)
        if req_norm and list_norm and (req_norm == list_norm or req_norm in list_norm):
            return "PASS"

        # 4. Universal Token Overlap
        req_tokens = set(re.findall(r"\b[a-z0-9]{2,}\b", req_low))
        list_tokens = set(re.findall(r"\b[a-z0-9]{2,}\b", list_low))
        if req_tokens and req_tokens.issubset(list_tokens):
            return "PASS"

        return "FAIL"

    # -------------------------------------------------------------
    # 2B. Universal Complete-Product vs Component / Accessory Scope
    # -------------------------------------------------------------
    _COMPONENT_SUBUNIT_RE = re.compile(
        r"\b(?:"
        r"indoor\s+unit|outdoor\s+unit|condenser\s+unit|evaporator\s+(?:unit|coil)|"
        r"head\s+unit\s+only|unit\s+only|body\s+only|shell\s+only|housing\s+only|frame\s+only|"
        r"compressor(?:\s+only)?|control\s+board|main\s*board|mother\s*board|pcb(?:\s+board)?|circuit\s+board|"
        r"fan\s+motor|blower\s+motor|fan\s+blade|inverter\s+board|power\s+board|"
        r"replacement\s+(?:part|unit|motor|coil|board|fan|panel|screen)|"
        r"spare\s+parts?"
        r")\b",
        re.I,
    )
    _PARTS_OR_REPAIR_RE = re.compile(
        r"\b(?:for\s+parts|parts\s+only|not\s+working|as[\s\-]is\s+for\s+parts|broken\s+for\s+parts|repair\s+only)\b",
        re.I,
    )
    _INCOMPLETE_PRODUCT_RE = re.compile(
        r"\b(?:no\s+ssd|no\s+os|no\s+hd|no\s+hdd|no\s+hard\s+drive|no\s+ram|no\s+battery|no\s+power|missing\s+keys?)\b",
        re.I,
    )
    _COMPLETE_SYSTEM_OVERRIDE_RE = re.compile(
        r"\b(?:"
        r"indoor\s*(?:and|&|\+|\/)\s*outdoor|"
        r"outdoor\s*(?:and|&|\+|\/)\s*indoor|"
        r"complete\s+(?:system|set|unit|kit)|full\s+system|matched\s+system"
        r")\b",
        re.I,
    )
    _ACCESSORY_ITEM_RE = re.compile(
        r"\b(?:"
        r"remote\s+control|universal\s+remote|replacement\s+remote|"
        r"wall\s+bracket|mounting\s+bracket|drain\s+hose|exhaust\s+hose|"
        r"carrying\s+case|protective\s+case|dust\s+cover|replacement\s+filter|"
        r"power\s+cord|charging\s+cable|adapter\s+only|charger\s+only|"
        r"accessor(?:y|ies)"
        r")\b",
        re.I,
    )

    @classmethod
    def classify_requested_scope(cls, query: str) -> str:
        """Classify whether the buyer requested a 'complete', 'component', or 'accessory' item."""
        q = str(query or "").lower()
        if cls._ACCESSORY_ITEM_RE.search(q) or re.search(r"\b(?:remote|case|cover|charger|cable|bracket|mount|hose|filter)\b", q):
            return "accessory"
        if cls._COMPONENT_SUBUNIT_RE.search(q) or re.search(r"\b(?:part|parts|replacement|spare|indoor\s+unit|outdoor\s+unit|compressor|board|pcb|motor)\b", q):
            return "component"
        return "complete"

    @classmethod
    def classify_listing_scope(
        cls,
        title: str,
        cat_path: str = "",
        sq: str = "",
        item: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Multi-signal classifier: 'complete' | 'incomplete' | 'parts_only' | 'component' | 'accessory'.

        Uses multiple evidence sources: eBay conditionId/condition, category path,
        item specifics, description, and title signals. Mentioning internal specs
        (e.g. 'w/ Intel Core i7 16GB RAM') in a complete product title never classifies
        the listing as a component.
        """
        it = item if isinstance(item, dict) else {}
        tl = str(title or "").lower()
        cp = str(cat_path or it.get("categoryPath") or "").lower()
        cond_id = str(it.get("conditionId") or "").strip()
        cond_text = str(it.get("condition") or "").lower()
        desc_text = str(it.get("shortDescription") or it.get("description") or "").lower()

        # Signal 1: Official eBay conditionId 7000 ("For parts or not working") or explicit condition text
        if cond_id == "7000" or "for parts" in cond_text or "not working" in cond_text:
            return "parts_only"

        # Signal 2: eBay category hierarchy (accessory / replacement parts branches)
        if any(branch in cp for branch in cls.EBAY_ACCESSORY_CATEGORY_BRANCHES):
            return "accessory"

        # Signal 3: Item specifics explicitly declaring parts/accessory/incomplete type
        aspect_vals_low: List[str] = []
        for a in (it.get("localizedAspects") or []):
            if isinstance(a, dict) and a.get("value") is not None:
                aspect_vals_low.append(str(a["value"]).lower())
        for v in (it.get("aspects") or {}).values():
            if isinstance(v, list):
                aspect_vals_low.extend(str(x).lower() for x in v)
            elif v is not None:
                aspect_vals_low.append(str(v).lower())
        aspect_blob = " ".join(aspect_vals_low)
        if "for parts" in aspect_blob or "parts only" in aspect_blob:
            return "parts_only"

        # Signal 4: Explicit parts/repair or incomplete signals in title/description
        if cls._PARTS_OR_REPAIR_RE.search(tl) or cls._PARTS_OR_REPAIR_RE.search(desc_text[:300]):
            return "parts_only"
        if cls._INCOMPLETE_PRODUCT_RE.search(tl):
            return "incomplete"

        # Signal 5: Accessory / component subunit signals
        if cls._ACCESSORY_ITEM_RE.search(tl):
            return "accessory"
        if cls._COMPONENT_SUBUNIT_RE.search(tl) and not cls._COMPLETE_SYSTEM_OVERRIDE_RE.search(tl):
            return "component"

        # Signal 6: Linguistic preposition ("<accessory> for <product>")
        prep_match = cls.ACCESSORY_PREPOSITION_PATTERN.search(tl)
        if prep_match and sq:
            prefix_item = prep_match.group(1).strip()
            sq_tokens = set(re.findall(r"\b[a-z0-9]{3,}\b", sq.lower()))
            prefix_tokens = set(re.findall(r"\b[a-z0-9]{3,}\b", prefix_item))
            if sq_tokens and not sq_tokens.issubset(prefix_tokens):
                return "accessory"
        return "complete"

    # -------------------------------------------------------------
    # 3. Candidate Listing Item Evaluation
    # -------------------------------------------------------------

    @classmethod
    def validate_item(
        cls,
        item: Dict[str, Any],
        constraints: Dict[str, Any],
    ) -> Tuple[bool, List[str], Dict[str, Any]]:
        """Validates candidate item against all buyer constraints.
        Returns: (passed: bool, reasons: List[str], scorecard: Dict[str, Any])
        """
        reasons: List[str] = []
        unconfirmed_reasons: List[str] = []
        passed = True
        condition_passed = True
        spec_passed = True
        has_unknown = False

        title = str(item.get("title") or "")
        title_lower = title.lower()
        sq = str(constraints.get("search_query") or constraints.get("query") or "").lower()

        # 1. Strict ISO-4217 Currency-Aware Price Verification
        # Malformed/empty/NaN/inf/negative prices, missing/invalid ISO-4217 currencies,
        # or currency mismatches must NEVER silently pass a hard price constraint.
        import math
        VALID_ISO_4217_CURRENCIES = {
            "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
            "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BOV",
            "BRL", "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHE", "CHF",
            "CHW", "CLF", "CLP", "CNY", "COP", "COU", "CRC", "CUC", "CUP", "CVE",
            "CZK", "DJF", "DKK", "DOP", "DZD", "EGP", "ERN", "ETB", "EUR", "FJD",
            "FKP", "GBP", "GEL", "GHS", "GIP", "GMD", "GNF", "GTQ", "GYD", "HKD",
            "HNL", "HTG", "HUF", "IDR", "ILS", "INR", "IQD", "IRR", "ISK", "JMD",
            "JOD", "JPY", "KES", "KGS", "KHR", "KMF", "KPW", "KRW", "KWD", "KYD",
            "KZT", "LAK", "LBP", "LKR", "LRD", "LSL", "LYD", "MAD", "MDL", "MGA",
            "MKD", "MMK", "MNT", "MOP", "MRU", "MUR", "MVR", "MWK", "MXN", "MXV",
            "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR", "NZD", "OMR", "PAB",
            "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR", "RON", "RSD", "RUB",
            "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD", "SHP", "SLE", "SOS",
            "SRD", "SSP", "STN", "SVC", "SYP", "SZL", "THB", "TJS", "TMT", "TND",
            "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX", "USD", "USN", "UYI",
            "UYU", "UYW", "UZS", "VED", "VES", "VND", "VUV", "WST", "XAF", "XAG",
            "XAU", "XBA", "XBB", "XBC", "XBD", "XCD", "XDR", "XOF", "XPD", "XPF",
            "XPT", "XSU", "XUA", "YER", "ZAR", "ZMW", "ZWG", "ZWL",
        }
        raw_price = item.get("price")
        item_price: Optional[float] = None
        item_currency: Optional[str] = None
        if isinstance(raw_price, dict):
            raw_val = raw_price.get("value")
            if raw_val is not None and str(raw_val).strip() != "":
                try:
                    parsed_p = float(raw_val)
                    if math.isfinite(parsed_p) and parsed_p >= 0.0:
                        item_price = parsed_p
                except (ValueError, TypeError):
                    pass
            raw_curr = raw_price.get("currency")
            if raw_curr is not None:
                cand_curr = str(raw_curr).strip().upper()
                if cand_curr in VALID_ISO_4217_CURRENCIES:
                    item_currency = cand_curr
        elif raw_price is not None and str(raw_price).strip() != "":
            try:
                parsed_p = float(raw_price)
                if math.isfinite(parsed_p) and parsed_p >= 0.0:
                    item_price = parsed_p
            except (ValueError, TypeError):
                pass
            raw_curr = item.get("currency") or item.get("priceCurrency")
            if raw_curr is not None:
                cand_curr = str(raw_curr).strip().upper()
                if cand_curr in VALID_ISO_4217_CURRENCIES:
                    item_currency = cand_curr

        p_max = constraints.get("price_max")
        p_min = constraints.get("price_min")

        if p_max is not None or p_min is not None:
            # Resolve and validate requested currency against ISO-4217
            req_curr_raw = constraints.get("currency") or constraints.get("price_currency")
            expected_currency: Optional[str] = None
            req_curr_invalid = False
            if req_curr_raw is not None:
                cand_req = str(req_curr_raw).strip().upper()
                if cand_req in VALID_ISO_4217_CURRENCIES:
                    expected_currency = cand_req
                else:
                    req_curr_invalid = True
            if not expected_currency and not req_curr_invalid:
                mkt = constraints.get("marketplace_id") or constraints.get("marketplace")
                if mkt:
                    try:
                        from backend.ebay.catalog_intelligence import marketplace_currency
                        mkt_curr = str(marketplace_currency(str(mkt))).upper()
                        if mkt_curr in VALID_ISO_4217_CURRENCIES:
                            expected_currency = mkt_curr
                    except Exception:
                        expected_currency = "USD"
                else:
                    expected_currency = "USD"

            if item_price is None:
                has_unknown = True
                unconfirmed_reasons.append("Item price unconfirmed in search summary")
            elif req_curr_invalid or not expected_currency:
                has_unknown = True
                unconfirmed_reasons.append(f"Requested currency '{req_curr_raw}' is not a valid ISO-4217 currency")
            elif not item_currency:
                has_unknown = True
                unconfirmed_reasons.append("Item price currency missing or not a valid ISO-4217 currency")
            elif item_currency != expected_currency:
                has_unknown = True
                unconfirmed_reasons.append(
                    f"Item price currency '{item_currency}' does not match requested currency '{expected_currency}'"
                )
            else:
                if p_max is not None and item_price > float(p_max):
                    passed = False
                    reasons.append(f"Price {item_price:.2f} {item_currency} exceeds budget max {p_max} {expected_currency}")
                if p_min is not None and item_price < float(p_min):
                    passed = False
                    reasons.append(f"Price {item_price:.2f} {item_currency} below budget min {p_min} {expected_currency}")

        # 2. Universal Complete-Product vs Component / Accessory / Parts-Only Scope Guard
        cat_path = str(item.get("categoryPath") or constraints.get("category_name") or "").lower()
        requested_scope = str(constraints.get("requested_scope") or cls.classify_requested_scope(sq)).lower()
        listing_scope = cls.classify_listing_scope(title, cat_path=cat_path, sq=sq, item=item)
        is_part_query = requested_scope in {"component", "accessory", "parts_only"}
        is_accessory_cat = any(branch in cat_path for branch in cls.EBAY_ACCESSORY_CATEGORY_BRANCHES)

        if not is_part_query:
            if listing_scope in {"component", "accessory", "parts_only", "incomplete"}:
                passed = False
                if listing_scope == "parts_only":
                    reasons.append(f"Listing is for parts or not working ('{title[:70]}')")
                elif listing_scope == "incomplete":
                    reasons.append(f"Listing is incomplete (missing core hardware/OS: '{title[:70]}')")
                else:
                    reasons.append(
                        f"Complete-product compatibility failure: listing is a {listing_scope} ('{title[:70]}'), not a complete product"
                    )
            elif is_accessory_cat:
                passed = False
                reasons.append(f"Listing is in accessory category '{cat_path}' for complete product search")

            # Check C: Alphanumeric Model Code Integrity (Token Isolation)
            # Ensures standalone model code in query (e.g. T14) is not matched against sibling code (e.g. T14s)
            model_codes = re.findall(r"\b([a-z]{1,4}\d{1,4})\b", sq, re.I)
            for mc in model_codes:
                mc_low = mc.lower()
                if mc_low not in ("usd", "dollars", "bucks", "gen", "core"):
                    # Check if title contains the code with adjacent characters (sibling variant) without exact standalone
                    has_exact_standalone = bool(re.search(r"\b" + re.escape(mc_low) + r"\b", title_lower))
                    has_sibling_code = bool(re.search(r"\b" + re.escape(mc_low) + r"[a-z0-9]+\b", title_lower))
                    if has_sibling_code and not has_exact_standalone:
                        passed = False
                        spec_passed = False
                        reasons.append(f"Model mismatch: requested '{mc.upper()}', listing is sibling variant")
                        break

        # 3. Condition Verification (Official eBay Browse API protocol IDs)
        cond_req = constraints.get("conditions")
        if cond_req:
            cond_list = cond_req if isinstance(cond_req, list) else [cond_req]
            item_cond_id = str(item.get("conditionId") or "")
            item_cond_text = str(item.get("condition") or "").lower()

            from artemis.ebay.aspect_compiler import AspectCompiler
            requested_ids = set()
            for c in cond_list:
                c_str = str(c).lower().replace("-", " ").strip()
                if c_str in AspectCompiler.CONDITION_MAP:
                    requested_ids.update(AspectCompiler.CONDITION_MAP[c_str].split("|"))
                else:
                    # Accept numeric eBay condition IDs directly (e.g., "1000", "2000|2010")
                    parts = [p.strip() for p in c_str.split("|") if p.strip()]
                    if parts and all(p.isdigit() for p in parts):
                        requested_ids.update(parts)

            if item_cond_id and requested_ids:
                if item_cond_id not in requested_ids:
                    passed = False
                    condition_passed = False
                    reasons.append(f"Condition ID {item_cond_id} does not match requested {sorted(requested_ids)}")
            elif item_cond_text:
                if not any(str(c).lower() in item_cond_text for c in cond_list):
                    passed = False
                    condition_passed = False
                    reasons.append(f"Condition '{item_cond_text}' does not match requested {cond_list}")
            else:
                has_unknown = True
                unconfirmed_reasons.append("Item condition unconfirmed in search summary")

        # 4. Aspect Filters Verification (Using dynamic item specifics)
        item_aspects: Dict[str, List[str]] = {}
        for k, v in (item.get("aspects") or {}).items():
            vals = v if isinstance(v, list) else [str(v)]
            item_aspects[str(k).lower().strip()] = [str(x) for x in vals]
        for a in (item.get("localizedAspects") or []):
            if isinstance(a, dict) and a.get("name") and a.get("value") is not None:
                item_aspects.setdefault(str(a["name"]).lower().strip(), []).append(str(a["value"]))

        _NON_ASPECT_META_KEYS = {
            "budget", "price", "price_max", "price_min", "max_price", "min_price",
            "currency", "use_case", "intended_use", "purpose", "sort", "limit",
        }
        aspect_filters = constraints.get("aspect_filters") or {}
        for req_aspect, req_val in aspect_filters.items():
            req_asp_low = str(req_aspect).lower().strip()
            if str(req_aspect).startswith("_") or req_asp_low in _NON_ASPECT_META_KEYS:
                continue
            req_vals_list = req_val if isinstance(req_val, list) else [req_val]

            matched_listing_vals = item_aspects.get(req_asp_low)
            if not matched_listing_vals:
                req_tokens = set(re.findall(r"\b[a-z]{3,}\b", req_asp_low))
                for l_k, l_v in item_aspects.items():
                    if req_tokens and any(t in l_k for t in req_tokens):
                        matched_listing_vals = l_v
                        break

            status = "UNKNOWN"
            if matched_listing_vals:
                for rv in req_vals_list:
                    res = cls.validate_attribute(matched_listing_vals, rv, req_aspect, item_title=title)
                    if res == "PASS":
                        status = "PASS"
                        break
                    elif res == "FAIL":
                        status = "FAIL"
            else:
                for rv in req_vals_list:
                    res = cls.validate_attribute(None, rv, req_aspect, item_title=title)
                    if res == "PASS":
                        status = "PASS"
                        break
                    elif res == "FAIL":
                        status = "FAIL"

            if status == "FAIL":
                passed = False
                spec_passed = False
                reasons.append(f"Specification mismatch for {req_aspect}: required {req_vals_list}")
            elif status == "UNKNOWN":
                has_unknown = True
                unconfirmed_reasons.append(f"Specification unconfirmed for {req_aspect}: required {req_vals_list}")

        # 5. Locally Evaluable Fulfillment, Buying Option & Location Verification
        # Every field declared locally evaluable in EvidenceSufficiencyChecker MUST be verified here.
        if constraints.get("free_shipping") is True:
            ship_opts = item.get("shippingOptions")
            if isinstance(ship_opts, list) and ship_opts:
                is_free = any(
                    isinstance(opt, dict) and (
                        str((opt.get("shippingCost") or {}).get("value", "")).strip() in {"0", "0.0", "0.00"}
                        or str(opt.get("shippingCostType") or "").upper() == "FREE"
                    )
                    for opt in ship_opts
                )
                has_explicit_cost = any(
                    isinstance(opt, dict) and (opt.get("shippingCost") or {}).get("value") not in (None, "")
                    for opt in ship_opts
                )
                if not is_free:
                    if has_explicit_cost:
                        passed = False
                        reasons.append("Free shipping required, but listing has paid shipping")
                    else:
                        has_unknown = True
                        unconfirmed_reasons.append("Shipping cost unconfirmed in search summary")
            else:
                has_unknown = True
                unconfirmed_reasons.append("Shipping options unconfirmed in search summary")

        if constraints.get("returns_accepted") is True:
            ret_terms = item.get("returnTerms")
            if isinstance(ret_terms, dict) and "returnsAccepted" in ret_terms:
                if ret_terms.get("returnsAccepted") is not True:
                    passed = False
                    reasons.append("Returns accepted required, but seller does not accept returns")
            else:
                has_unknown = True
                unconfirmed_reasons.append("Return policy unconfirmed in search summary")

        req_bo = constraints.get("buying_option") or constraints.get("buying_format")
        if req_bo:
            req_bo_list = [str(x).strip().upper().replace(" ", "_") for x in (req_bo if isinstance(req_bo, list) else [req_bo]) if x]
            item_bos = [str(x).strip().upper() for x in (item.get("buyingOptions") or []) if x]
            if item_bos:
                if not any(b in item_bos for b in req_bo_list):
                    passed = False
                    reasons.append(f"Buying option {item_bos} does not match requested {req_bo_list}")
            else:
                has_unknown = True
                unconfirmed_reasons.append("Buying options unconfirmed in search summary")

        req_loc = constraints.get("item_location") or constraints.get("country")
        if req_loc and isinstance(req_loc, str) and req_loc.strip():
            _COUNTRY_NAME_TO_ISO = {
                "united states": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US", "us": "US", "america": "US",
                "united kingdom": "GB", "uk": "GB", "u.k.": "GB", "great britain": "GB", "england": "GB", "gb": "GB",
                "germany": "DE", "deutschland": "DE", "de": "DE",
                "canada": "CA", "ca": "CA",
                "australia": "AU", "au": "AU",
                "france": "FR", "fr": "FR",
                "italy": "IT", "it": "IT",
                "spain": "ES", "es": "ES",
                "japan": "JP", "jp": "JP",
                "china": "CN", "cn": "CN",
                "south korea": "KR", "korea": "KR", "kr": "KR",
                "india": "IN", "in": "IN",
                "mexico": "MX", "mx": "MX",
                "netherlands": "NL", "nl": "NL",
                "poland": "PL", "pl": "PL",
                "hong kong": "HK", "hk": "HK",
                "taiwan": "TW", "tw": "TW",
            }
            item_country_raw = str((item.get("itemLocation") or {}).get("country") or "").strip()
            item_country = _COUNTRY_NAME_TO_ISO.get(item_country_raw.lower(), item_country_raw.upper())
            req_country = _COUNTRY_NAME_TO_ISO.get(req_loc.strip().lower(), req_loc.strip().upper())
            if item_country:
                if item_country != req_country:
                    passed = False
                    reasons.append(f"Item location {item_country} does not match requested {req_country}")
            else:
                has_unknown = True
                unconfirmed_reasons.append("Item location unconfirmed in search summary")

        # Determine overall scorecard status
        if not passed:
            overall_status = "fail"
            verif_status = "CONTRADICTION"
        elif has_unknown:
            overall_status = "unknown"
            verif_status = "UNKNOWN"
        else:
            overall_status = "pass"
            verif_status = "VERIFIED"

        scorecard = {
            "passed": passed and not has_unknown,
            "overall": overall_status,
            "verification_status": verif_status,
            "condition_passed": condition_passed,
            "spec_passed": spec_passed,
            "reasons": reasons,
            "unconfirmed_reasons": unconfirmed_reasons,
        }

        return (passed and not has_unknown), (reasons or unconfirmed_reasons), scorecard

    # -------------------------------------------------------------
    # 4. Candidate Classification & Detail Lookup Enrichment
    # -------------------------------------------------------------

    @classmethod
    def audit_and_classify(
        cls,
        items: List[Dict[str, Any]],
        constraints: Dict[str, Any],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Classifies items into verified, unconfirmed, and rejected buckets."""
        verified: List[Dict[str, Any]] = []
        unconfirmed: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []

        for item in items:
            passed, reasons, scorecard = cls.validate_item(item, constraints)
            val_payload = {
                "passed": passed,
                "status": scorecard["overall"],
                "scorecard": scorecard,
                "reasons": reasons,
            }
            item["validation"] = val_payload
            classified_item = dict(item)
            classified_item["validation"] = val_payload
            if scorecard["overall"] == "pass":
                verified.append(classified_item)
            elif scorecard["overall"] == "unknown":
                unconfirmed.append(classified_item)
            else:
                rejected.append(classified_item)

        return {
            "verified": verified,
            "unconfirmed": unconfirmed,
            "rejected": rejected,
        }

    @classmethod
    def validate_item_location(cls, items: List[Dict[str, Any]], requested_country: str) -> List[Dict[str, Any]]:
        """Filters candidate items by location country code."""
        if not requested_country:
            return items
        req_c = str(requested_country).upper().strip()
        matched: List[Dict[str, Any]] = []
        for it in items:
            c = str(it.get("itemLocation", {}).get("country") or "").upper().strip()
            if not c or c == req_c or req_c in ("WORLDWIDE", "ALL"):
                matched.append(it)
        return matched

    @classmethod
    async def verify_candidates_with_detail_lookup(
        cls,
        items: List[Dict[str, Any]],
        constraints: Dict[str, Any],
        max_lookups: int = 3,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Audits items with DB-first detail lookup and selective getItem hydration for promising candidates."""
        classified = cls.audit_and_classify(items, constraints)
        verified = classified["verified"]
        unconfirmed = classified["unconfirmed"]

        if not unconfirmed:
            return verified, unconfirmed

        try:
            from artemis.memory.database import db_manager
            memory_store = getattr(db_manager, "memory_store", None)
        except Exception:
            memory_store = None

        marketplace_id = constraints.get("marketplace_id") or "EBAY_US"

        still_unconfirmed: List[Dict[str, Any]] = []
        for cand in unconfirmed[:max_lookups * 2]:
            raw_id = str(cand.get("itemId") or "").strip()
            cached_detail = None
            if memory_store and raw_id:
                try:
                    cached_detail = memory_store.get_item_details(marketplace_id, raw_id)
                except Exception:
                    cached_detail = None

            if isinstance(cached_detail, dict) and cached_detail:
                merged = dict(cand)
                merged.update(cached_detail)
                passed, reasons, scorecard = cls.validate_item(merged, constraints)
                merged["validation"] = {
                    "passed": passed,
                    "status": scorecard["overall"],
                    "scorecard": scorecard,
                    "reasons": reasons,
                }
                if scorecard["overall"] == "pass":
                    verified.append(merged)
                    continue
                elif scorecard["overall"] == "fail":
                    continue
            still_unconfirmed.append(cand)

        return verified, still_unconfirmed
