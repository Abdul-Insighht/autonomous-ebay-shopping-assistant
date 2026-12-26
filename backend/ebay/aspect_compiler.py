"""Dynamic Aspect & Constraint Compiler for eBay Browse API (Phase 2).

Converts natural conversational requirements into verified eBay Browse API parameters:
- `q`: Clean target query string
- `category_ids`: Leaf category ID
- `aspect_filter`: Semicolon-delimited aspect constraints (e.g. RAM Size:{16 GB},Screen Size:{24 in|27 in})
- `filter`: Global Browse API filters (e.g. price:[..400],conditions:{NEW|CERTIFIED_REFURBISHED})

Driven by Category-Aware Taxonomy Dynamic Grounding: all aspect names and values are
dynamically resolved against the target category's eBay Taxonomy metadata.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from backend.ebay.aspect_discovery import AspectDiscovery
from backend.ebay.category_resolver import CategoryResolver


class AspectConstraintCompiler:
    """Compiles natural language shopping specifications into structured eBay API constraints using dynamic taxonomy grounding."""

    @classmethod
    def compile_aspects(
        cls,
        text: str,
        category_name: Optional[str] = None,
        category_id: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """
        Extracts structured aspects from user text based on target category context.
        Uses Category-Aware Taxonomy Dynamic Grounding rather than static category heuristics.
        """
        low = (text or "").lower()
        aspects: Dict[str, List[str]] = {}

        # 1. Resolve category ID dynamically if not directly provided
        cat_id = str(category_id) if category_id else None
        if not cat_id and (category_name or text):
            resolved_id, _, _ = CategoryResolver.resolve_category_sync(category_name or text)
            if resolved_id:
                cat_id = str(resolved_id)

        # 2. Retrieve official category aspects dynamically from taxonomy
        cat_aspects = AspectDiscovery.get_aspects_for_category_sync(cat_id) if cat_id else []

        # 3. Dynamic Category-Aware Aspect Grounding
        if cat_aspects:
            aspects.update(cls._ground_against_taxonomy(low, cat_aspects))

        # 4. Universal fallback extraction if taxonomy didn't cover requested specs
        cls._apply_fallback_spec_extraction(low, aspects, cat_aspects)

        return aspects

    @classmethod
    def _ground_against_taxonomy(
        cls,
        text: str,
        cat_aspects: List[Dict[str, Any]],
    ) -> Dict[str, List[str]]:
        """Dynamically matches user requirements against official category taxonomy aspects and values
        without any hardcoded domain keywords or product-specific branches.
        """
        grounded: Dict[str, List[str]] = {}

        for aspect_def in cat_aspects:
            aspect_name = aspect_def.get("localizedAspectName", "")
            if not aspect_name:
                continue
            name_lower = aspect_name.lower()
            aspect_values = [
                str(v.get("localizedValue", "")).strip()
                for v in aspect_def.get("aspectValues", [])
                if v.get("localizedValue")
            ]
            if not aspect_values:
                continue

            # 1. Universal Range matching across numeric aspect values (e.g. "24 to 27 inch", "8 to 16 GB")
            range_match = re.search(
                r"\b(\d+(?:\.\d+)?)\s*(?:to|-)\s*(\d+(?:\.\d+)?)\s*([a-zA-Z\"']*)?\b",
                text,
            )
            if range_match:
                try:
                    min_v = float(range_match.group(1))
                    max_v = float(range_match.group(2))
                    matched_in_range = []
                    for av in aspect_values:
                        m_num = re.match(r"^(\d+(?:\.\d+)?)\s*([a-zA-Z\"']*)$", av.strip(), re.I)
                        if m_num:
                            val_f = float(m_num.group(1))
                            if min_v <= val_f <= max_v:
                                matched_in_range.append(av)
                    if matched_in_range:
                        grounded[aspect_name] = matched_in_range
                        continue
                except (ValueError, TypeError):
                    pass

            # 2. Universal Discrete & Unit-Aware Value Matching
            # Match allowed values directly from category taxonomy metadata
            matched_vals = []
            for av in aspect_values:
                av_clean = av.strip()
                if len(av_clean) < 2:
                    continue
                # Exact token match
                if re.search(rf"\b{re.escape(av_clean.lower())}\b", text):
                    if av_clean not in matched_vals:
                        matched_vals.append(av_clean)
                else:
                    # Also check numeric+unit spacing flexibility (e.g., '16gb' vs '16 GB', '27"' vs '27 in')
                    m_num_unit = re.match(r"^(\d+(?:\.\d+)?)\s*([a-zA-Z\"']+)$", av_clean, re.I)
                    if m_num_unit:
                        n_str, u_str = m_num_unit.group(1), m_num_unit.group(2)
                        flex_pat = rf"\b{re.escape(n_str)}\s*{re.escape(u_str)}\b"
                        if re.search(flex_pat, text, re.I):
                            if av_clean not in matched_vals:
                                matched_vals.append(av_clean)
            if matched_vals:
                grounded[aspect_name] = matched_vals

        return grounded

        return grounded

    @classmethod
    def _apply_fallback_spec_extraction(
        cls,
        text: str,
        aspects: Dict[str, List[str]],
        cat_aspects: List[Dict[str, Any]],
    ) -> None:
        """Universal fallback extraction for common specs when not already captured by taxonomy,
        constrained dynamically by category taxonomy so aspects are never hallucinated on irrelevant categories."""
        supported_names = {
            a.get("localizedAspectName", "").lower(): a.get("localizedAspectName", "")
            for a in (cat_aspects or [])
            if a.get("localizedAspectName")
        }

        def has_aspect(keys: Tuple[str, ...]) -> Optional[str]:
            # If no cat_aspects provided (offline/unresolved), allow standard fallback
            if not supported_names:
                return keys[0]
            for k in keys:
                if k.lower() in supported_names:
                    return supported_names[k.lower()]
            return None

        # 1. Screen size fallback
        target_scr = has_aspect(("Screen Size", "Display Size"))
        if target_scr and target_scr not in aspects:
            # Range check (e.g. "24 to 27 inch")
            range_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:to|-)\s*(\d+(?:\.\d+)?)\s*(?:inch(?:es)?|\"|in)?\b", text)
            if range_m:
                v1, v2 = int(float(range_m.group(1))), int(float(range_m.group(2)))
                aspects[target_scr] = [f"{i} in" for i in range(v1, v2 + 1)]
            else:
                exact_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:inch(?:es)?|\"|in)\b", text)
                if exact_m:
                    aspects[target_scr] = [f"{exact_m.group(1)} in"]

        # 2. RAM Size fallback
        target_ram = has_aspect(("RAM Size", "Installed Memory", "Memory", "System Memory"))
        if target_ram and target_ram not in aspects:
            ram_m = re.search(r"\b(\d+)\s*gb\s*(?:ram|memory)\b", text) or re.search(r"\b(\d+)\s*gb(?=\s*(?:ram|memory|ddr))\b", text)
            if ram_m:
                aspects[target_ram] = [f"{ram_m.group(1)} GB"]

        # 3. SSD / Storage Capacity fallback
        target_storage = has_aspect(("SSD Capacity", "Storage Capacity", "Hard Drive Capacity"))
        if target_storage and target_storage not in aspects:
            ssd_m = re.search(r"\b(\d+)\s*(tb|gb)\s*(?:ssd|storage|nvme|drive)\b", text)
            if ssd_m:
                aspects[target_storage] = [f"{ssd_m.group(1)} {ssd_m.group(2).upper()}"]

        # 4. Maximum Resolution fallback
        target_res = has_aspect(("Maximum Resolution", "Native Resolution", "Resolution"))
        if target_res and target_res not in aspects:
            if re.search(r"\b(?:4k|3840\s*x\s*2160|uhd)\b", text):
                aspects[target_res] = ["3840 x 2160"]
            elif re.search(r"\b(?:1440p|2560\s*x\s*1440|qhd|2k)\b", text):
                aspects[target_res] = ["2560 x 1440"]
            elif re.search(r"\b(?:1080p|1920\s*x\s*1080|fhd)\b", text):
                aspects[target_res] = ["1920 x 1080"]

        # 5. Connectivity fallback
        target_conn = has_aspect(("Connectivity", "Wireless Technology"))
        if target_conn and target_conn not in aspects:
            if re.search(r"\b(?:wireless|bluetooth)\b", text):
                aspects[target_conn] = ["Wireless", "Bluetooth"]
            elif re.search(r"\b(?:wired|usb-c)\b", text):
                aspects[target_conn] = ["Wired"]

        # 6. Sizing fallback (Apparel, Footwear, Bedding, Sporting Goods)
        target_size = has_aspect(("Size", "US Shoe Size", "Shoe Size", "Clothing Size", "Apparel Size"))
        if target_size and target_size not in aspects:
            size_m = re.search(r"\bsize\s+([0-9]+(?:\.[0-9]+)?|[smlx]{1,4}|small|medium|large|xl|xxl|xxxl)\b", text)
            if size_m:
                aspects[target_size] = [size_m.group(1).upper()]

        # 7. Voltage / Power Source fallback (Tools, Appliances, Electronics)
        target_volt = has_aspect(("Voltage", "Input Voltage"))
        if target_volt and target_volt not in aspects:
            volt_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:v|volts?)\b", text)
            if volt_m:
                aspects[target_volt] = [f"{volt_m.group(1)} V"]

        target_power = has_aspect(("Power Source", "Power Type"))
        if target_power and target_power not in aspects:
            if re.search(r"\b(?:cordless|battery(?:\s+powered)?)\b", text):
                aspects[target_power] = ["Battery", "Cordless"]
            elif re.search(r"\b(?:corded(?:\s+electric)?|ac(?:\s+power)?)\b", text):
                aspects[target_power] = ["Corded Electric"]

        # 8. Capacity / Volume fallback (Appliances, Batteries, Cookware, HVAC)
        target_cap = has_aspect(("Capacity", "Volume", "Battery Capacity"))
        if target_cap and target_cap not in aspects:
            cap_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(mah|ah|qt|quarts?|gal|gallons?|liters?|litres?|ml|oz|lbs?|kg|tons?)\b", text)
            if cap_m:
                aspects[target_cap] = [f"{cap_m.group(1)} {cap_m.group(2).upper()}"]

    @classmethod
    def format_aspect_filter(cls, aspects: Dict[str, List[str]]) -> str:
        """
        Formats aspects dictionary into eBay's official aspect_filter parameter format.
        Example: {'RAM Size': ['16 GB'], 'SSD Capacity': ['2 TB']} -> 'RAM Size:{16 GB},SSD Capacity:{2 TB}'
        Values with pipe are escaped according to eBay spec.
        """
        if not aspects:
            return ""
        chunks = []
        for name, vals in aspects.items():
            if not vals:
                continue
            escaped_vals = [str(v).replace("|", r"\|") for v in vals]
            joined = "|".join(escaped_vals)
            chunks.append(f"{name}:{{{joined}}}")
        return ",".join(chunks)

    @classmethod
    def compile_search_bundle(
        cls,
        user_query: str,
        active_category_id: Optional[str] = None,
        active_category_name: Optional[str] = None,
        existing_aspects: Optional[Dict[str, List[str]]] = None,
        price_max: Optional[float] = None,
        price_min: Optional[float] = None,
        toggles: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Produces the full set of compiled search parameters ready for BrowseClient.search().
        Uses dynamic Category-Aware Taxonomy Grounding.
        """
        compiled_aspects = dict(existing_aspects or {})
        extracted = cls.compile_aspects(
            user_query,
            category_name=active_category_name,
            category_id=active_category_id,
        )
        for k, v in extracted.items():
            compiled_aspects[k] = v

        # Extract budget from query if not already provided
        if price_max is None:
            m = re.search(r"(?:under|below|less\s+than|[$£€¥₹₩₽₪₫])\s*([\d,]+(?:\.\d+)?)", user_query, re.I)
            if m:
                try:
                    price_max = float(m.group(1).replace(",", ""))
                except (ValueError, TypeError):
                    pass

        # Build clean query string dynamically stripping extracted aspect values, budget, and conversational noise
        clean_q = user_query

        # Dynamically strip compiled aspect values using universal AspectCompiler semantic classification
        try:
            from artemis.ebay.aspect_compiler import AspectCompiler
            for asp_name, vals in compiled_aspects.items():
                for v in vals:
                    v_clean = str(v).strip()
                    if v_clean:
                        clean_q = AspectCompiler._strip_facet_from_query(
                            clean_q,
                            asp_name,
                            v_clean,
                            filter_applied=True,
                        )
        except Exception:
            for vals in compiled_aspects.values():
                for v in vals:
                    v_clean = str(v).strip()
                    if v_clean:
                        clean_q = re.sub(rf"\b{re.escape(v_clean)}\b", " ", clean_q, flags=re.I)

        # Dynamically strip common specification, unit, and budget patterns across all domains
        for strip_pat in [
            r"\bunder\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?\b",
            r"\bbelow\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?\b",
            r"\bless\s+than\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?\b",
            r"[$£€¥₹₩₽₪₫]\s*\d+(?:\.\d+)?",
            r"\b(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won)\b",
            r"\b\d+(?:\.\d+)?\s*(?:gb|tb|mb|kb|hz|khz|mhz|ghz|w|watt|watts|kw|v|volt|volts|mah|ah|amp|amps)\b(?:\s*(?:ram|memory|ssd|storage|nvme|drive|hdd))?",
            r"\b\d+(?:\.\d+)?\s*(?:to|-)\s*\d+(?:\.\d+)?\s*(?:inch(?:es)?|\"|in|cm|mm|m|ft|yd|oz|lbs?|kg|g|l|ml|gal|tons?|btu(?:/h)?|hp|cc)?\b",
            r"\b\d+(?:\.\d+)?\s*(?:inch(?:es)?|\"|in|cm|mm|m|ft|yd|oz|lbs?|kg|g|l|ml|gal|tons?|btu(?:/h)?|hp|cc)\b",
            r"\bplease\b",
            r"\bfind(?:\s+me)?\b",
            r"\bshow(?:\s+me)?\b",
            r"\bi\s*want(?:\s+to\s+buy)?\b",
            r"\bi\s*need\b",
            r"\blooking\s+for(?:\s+a)?\b",
            r"\brecommend(?:\s+me)?\b",
            r"\bwith\b",
            r"\band\b",
        ]:
            clean_q = re.sub(strip_pat, " ", clean_q, flags=re.I)
        clean_q = re.sub(r"\s+", " ", clean_q).strip()

        # Build global filter string (price, condition)
        filter_parts = []
        if price_max is not None and price_min is not None:
            filter_parts.append(f"price:[{price_min:.2f}..{price_max:.2f}]")
        elif price_max is not None:
            filter_parts.append(f"price:[..{price_max:.2f}]")
        elif price_min is not None:
            filter_parts.append(f"price:[{price_min:.2f}..]")

        # Default multi-condition filter for retail-grade products
        filter_parts.append("conditions:{NEW|LIKE_NEW|EXCELLENT_REFURBISHED|VERY_GOOD_REFURBISHED|GOOD_REFURBISHED|USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD}")

        # Universal Toggle Extraction (Free Shipping, Free Returns, Condition, Buy It Now)
        from backend.conversation.category_inspector import UniversalCategoryInspector
        extracted_toggles = UniversalCategoryInspector.extract_toggles(user_query)
        if toggles:
            extracted_toggles.update(toggles)

        if extracted_toggles.get("free_shipping"):
            filter_parts.append("delivery_options:FREE_SHIPPING")
        if extracted_toggles.get("returns_accepted"):
            filter_parts.append("returns_accepted:true")
        if extracted_toggles.get("condition") == "NEW":
            filter_parts = [f for f in filter_parts if not f.startswith("conditions:")]
            filter_parts.append("conditions:{NEW}")
        elif extracted_toggles.get("condition") == "REFURBISHED":
            filter_parts = [f for f in filter_parts if not f.startswith("conditions:")]
            filter_parts.append("conditions:{EXCELLENT_REFURBISHED|VERY_GOOD_REFURBISHED|GOOD_REFURBISHED}")
        elif extracted_toggles.get("condition") == "USED":
            filter_parts = [f for f in filter_parts if not f.startswith("conditions:")]
            filter_parts.append("conditions:{USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD}")
        elif extracted_toggles.get("condition") == "OPEN_BOX":
            filter_parts = [f for f in filter_parts if not f.startswith("conditions:")]
            filter_parts.append("conditions:{LIKE_NEW|OPEN_BOX}")
        if extracted_toggles.get("buying_format") == "FIXED_PRICE":
            filter_parts.append("buying_options:{FIXED_PRICE}")

        params: Dict[str, Any] = {
            "q": clean_q or (active_category_name or "products"),
            "limit": "20",
        }
        if active_category_id:
            params["category_ids"] = str(active_category_id)

        aspect_filter_str = cls.format_aspect_filter(compiled_aspects)
        if aspect_filter_str:
            params["aspect_filter"] = aspect_filter_str

        if filter_parts:
            params["filter"] = ",".join(filter_parts)

        return {
            "params": params,
            "compiled_aspects": compiled_aspects,
            "price_max": price_max,
            "price_min": price_min,
            "clean_query": clean_q,
        }
