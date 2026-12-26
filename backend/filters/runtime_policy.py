"""Canonical values used by compilation, routing and device selection."""
import re

TOGGLES = {
    "free_shipping": "Free Shipping",
    "free_returns": "Free Returns", "returns_accepted": "Returns Accepted",
    "authorized_seller": "Authorized Seller", "completed_items": "Completed Items",
    "sold_items": "Sold Items", "deals_and_savings": "Deals & Savings",
    "sale_items": "Sale Items", "listed_as_lots": "Listed as Lots",
    "search_in_description": "Search in Description", "benefits_charity": "Benefits Charity",
    "psa_vault": "PSA Vault",
}
COUNTRIES = {"us": "US", "usa": "US", "us only": "US", "united states": "US",
             "uk": "GB", "united kingdom": "GB", "japan": "JP", "china": "CN",
             "canada": "CA", "australia": "AU", "germany": "DE", "france": "FR",
             "italy": "IT", "india": "IN", "korea": "KR", "hong kong": "HK"}


def location_filter(value, marketplace="EBAY_US"):
    from backend.filters.location_compiler import LocationCompiler, REGIONAL_CODES
    key = str(value or "").strip().lower()
    code = LocationCompiler.resolve_country_code(key)
    if code:
        return "itemLocationCountry:" + code
    if key in REGIONAL_CODES:
        return "itemLocationRegion:" + REGIONAL_CODES[key]
    return None


def canonical_aspects(aspects, category_id, category_name=None):
    """
    Merge and canonicalize category aspects via 5-step dynamic grounding:
    Step 1: Dynamic Category Aspects Retrieval (Official Taxonomy)
    Step 2: Semantic Equivalence & Category Grounding
    Step 3: Value Magnitude Grounding (disambiguate capacity by size)
    Step 4: Disambiguation Guard (never guess on ambiguous terms without evidence)
    Step 5: Value Formatting & FilterAST compliance
    """
    merged = {}
    cat_str = str(category_id or "").strip()
    cat_name_lower = str(category_name or "").strip().lower()

    if not cat_name_lower and cat_str:
        try:
            from backend.filters.registry_store import FilterRegistryStore
            cat_info = FilterRegistryStore.get_category_node(cat_str)
            if cat_info and cat_info.get("name"):
                cat_name_lower = cat_info["name"].lower()
        except Exception:
            pass

    # Step 1: Dynamic Category Aspects Retrieval
    available_aspect_names: set[str] = set()
    if cat_str:
        try:
            from backend.ebay.aspect_discovery import AspectDiscovery
            raw_names = AspectDiscovery.get_aspect_names_sync(cat_str)
            if raw_names:
                available_aspect_names = {str(n).strip() for n in raw_names}
        except Exception:
            available_aspect_names = set()

    for name, values in (aspects or {}).items():
        norm_name = name
        vals_list = values if isinstance(values, list) else [values]
        has_capacity_units = any(re.search(r"\b\d+\s*(?:gb|tb|mb)\b", str(v), re.I) for v in vals_list)

        # Step 2 & 3: Storage & Capacity Magnitude Disambiguation Guard
        if (norm_name.lower() in {"storage", "capacity", "storage capacity", "ssd capacity", "hard drive capacity", "storage type", "storage size"}
                and has_capacity_units):
            val_sample = str(vals_list[0] if vals_list else "")
            m_gb = re.search(r"(\d+)\s*(?:gb|tb)", val_sample, re.I)
            num_gb = int(m_gb.group(1)) * (1024 if "tb" in val_sample.lower() else 1) if m_gb else None

            if norm_name.lower() in {"capacity"} and num_gb is not None and num_gb <= 32 and "RAM Size" in available_aspect_names:
                norm_name = "RAM Size"
            elif "Storage Capacity" in available_aspect_names and "SSD Capacity" not in available_aspect_names:
                norm_name = "Storage Capacity"
            elif "SSD Capacity" in available_aspect_names and "Storage Capacity" not in available_aspect_names:
                norm_name = "SSD Capacity"
            elif "Hard Drive Capacity" in available_aspect_names and "Storage Capacity" not in available_aspect_names and "SSD Capacity" not in available_aspect_names:
                norm_name = "Hard Drive Capacity"
            elif available_aspect_names:
                if num_gb is not None and num_gb >= 128:
                    norm_name = "SSD Capacity" if "SSD Capacity" in available_aspect_names else "Storage Capacity"
                elif num_gb is not None and num_gb <= 32 and norm_name.lower() in {"capacity"} and "RAM Size" in available_aspect_names:
                    norm_name = "RAM Size"
                else:
                    norm_name = "SSD Capacity" if "SSD Capacity" in available_aspect_names else "Storage Capacity"
            elif any(k in cat_name_lower for k in ("phone", "smartphone", "cell", "tablet")):
                norm_name = "Storage Capacity"
            elif any(k in cat_name_lower for k in ("laptop", "computer", "desktop", "macbook")):
                if norm_name.lower() in {"capacity"} and num_gb is not None and num_gb <= 32:
                    norm_name = "RAM Size"
                else:
                    norm_name = "SSD Capacity"
            else:
                norm_name = "Storage Capacity"
        elif cat_str:
            # Dynamic Category Taxonomy Grounding for other aspects
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                resolved_dyn = AspectDiscovery.resolve_canonical_aspect_name_sync(cat_str, norm_name)
                if resolved_dyn:
                    norm_name = resolved_dyn
            except Exception:
                pass

        # Step 4: Semantic Equivalence & Disambiguation Guard
        if norm_name == name:
            if norm_name in {"SSD Capacity", "Hard Drive Capacity", "Storage Capacity", "Storage", "Capacity", "capacity"}:
                # Category-grounded dynamic resolution
                if "Storage Capacity" in available_aspect_names and "SSD Capacity" not in available_aspect_names:
                    norm_name = "Storage Capacity"
                elif "SSD Capacity" in available_aspect_names and "Storage Capacity" not in available_aspect_names:
                    norm_name = "SSD Capacity"
                elif "Hard Drive Capacity" in available_aspect_names and "Storage Capacity" not in available_aspect_names and "SSD Capacity" not in available_aspect_names:
                    norm_name = "Hard Drive Capacity"
                elif available_aspect_names:
                    val_sample = str((values if isinstance(values, list) else [values])[0] or "")
                    m_gb = re.search(r"(\d+)\s*(?:gb|tb)", val_sample, re.I)
                    if m_gb:
                        num = int(m_gb.group(1)) * (1024 if "tb" in val_sample.lower() else 1)
                        if num >= 128:
                            norm_name = "SSD Capacity" if "SSD Capacity" in available_aspect_names else "Storage Capacity"
                        elif num <= 32 and "RAM Size" in available_aspect_names and norm_name in {"Capacity", "capacity"}:
                            norm_name = "RAM Size"
                        else:
                            norm_name = "Storage Capacity" if "Storage Capacity" in available_aspect_names else "SSD Capacity"
                    else:
                        norm_name = "Storage Capacity" if "Storage Capacity" in available_aspect_names else "SSD Capacity"
                else:
                    if any(k in cat_name_lower for k in ("phone", "smartphone", "cell", "tablet")):
                        norm_name = "Storage Capacity"
                    elif any(k in cat_name_lower for k in ("laptop", "computer", "desktop", "macbook")):
                        norm_name = "SSD Capacity"
                    else:
                        norm_name = "Storage Capacity"
            elif norm_name in {"Resolution", "Max Resolution", "Camera Resolution"}:
                norm_name = "Maximum Resolution"
            elif norm_name in {"Display Size"}:
                norm_name = "Screen Size"
            elif norm_name in {"Channels"}:
                norm_name = "Number of Channels"
            elif norm_name in {"Wattage"}:
                norm_name = "Maximum Power"
            elif norm_name in {"Sensor"}:
                norm_name = "Sensor Size"

        values = values if isinstance(values, list) else [values]
        for value in values:
            if value is None:
                continue
            val_str = str(value).strip()
            # Canonical unit formatting
            val_str = re.sub(r"\b(\d+)\s*(gb|tb|mb)\b", lambda m: m[1] + " " + m[2].upper(), val_str, flags=re.I)
            val_str = re.sub(r"\b(\d+)\s*(?:w|watt|watts)\b", r"\1 W", val_str, flags=re.I)
            val_str = re.sub(r"\b(\d+(?:\.\d+)?)\s*(?:in|inch|inches|\")\b", r"\1 in", val_str, flags=re.I)

            # Value canonicalization per category via Dynamic Taxonomy Grounding
            if norm_name == "Scale":
                val_str = val_str.replace("/", ":")
            elif norm_name == "Maximum Resolution":
                tax_vals = []
                if cat_str:
                    try:
                        from backend.ebay.aspect_discovery import AspectDiscovery
                        tax_vals = AspectDiscovery.get_category_aspect_values_sync(cat_str, norm_name)
                    except Exception:
                        pass
                if tax_vals:
                    val_low = val_str.lower()
                    matched_tax = None
                    for tv in tax_vals:
                        tv_low = tv.lower()
                        if val_low in tv_low or tv_low in val_low:
                            matched_tax = tv
                            break
                        if ("4k" in val_low or "2160" in val_low) and ("4k" in tv_low or "2160" in tv_low or "3840" in tv_low):
                            matched_tax = tv
                            break
                        if ("1440" in val_low or "2k" in val_low or "qhd" in val_low) and ("1440" in tv_low or "2560" in tv_low):
                            matched_tax = tv
                            break
                        if ("1080" in val_low or "fhd" in val_low) and ("1080" in tv_low or "1920" in tv_low):
                            matched_tax = tv
                            break
                    if matched_tax:
                        val_str = matched_tax
                elif not tax_vals:
                    # Universal standard resolution mapping when taxonomy aspect values are unavailable
                    if val_str.lower() in ("1440p", "2k", "qhd"):
                        val_str = "2560 x 1440"
                    elif val_str.lower() in ("4k", "2160p", "4k uhd"):
                        val_str = "3840 x 2160"
                    elif val_str.lower() in ("1080p", "fhd"):
                        val_str = "1920 x 1080"
            elif norm_name == "Screen Size":
                # Ensure spacing e.g. 65" -> 65 in, 27" -> 27 in
                m_sz = re.search(r"(\d+(?:\.\d+)?)", val_str)
                if m_sz:
                    val_str = f"{m_sz.group(1)} in"

            if val_str and val_str not in merged.setdefault(norm_name, []):
                merged[norm_name].append(val_str)

    # Subsume shorter single-word values if a longer multi-word value containing it exists (e.g. "steel" vs "Stainless Steel")
    for k, vlist in list(merged.items()):
        if len(vlist) > 1:
            cleaned = []
            for v in vlist:
                v_lower = v.lower()
                if any(v_lower != other.lower() and v_lower in other.lower().split() for other in vlist):
                    continue
                cleaned.append(v)
            merged[k] = cleaned or vlist

    # Disambiguate technical rating (e.g. 80 Plus Gold) vs cosmetic Color Gold universally
    if "Efficiency Rating" in merged or any("80 Plus" in str(v) for v in merged.get("Efficiency", [])):
        merged.pop("Color", None)

    return merged


def normalize_constraints(data, prompt):
    result = dict(data)
    q = prompt.lower()
    # These grades are exposed by the native Condition menu. Preserve the grade
    # actually requested instead of accepting a conflicting LLM certification.
    for pattern, grade in ((r"\bexcellent\s+(?:-\s*)?(?:condition|refurbished)\b", "Excellent - Refurbished"),
                           (r"\bvery\s+good\s+(?:-\s*)?(?:condition|refurbished)\b", "Very Good - Refurbished"),
                           (r"\bgood\s+(?:-\s*)?(?:condition|refurbished)\b", "Good - Refurbished")):
        if re.search(pattern, q):
            result["conditions"] = [grade]
            aspects = dict(result.get("aspect_filters") or {})
            aspects.pop("Cosmetic Condition", None)
            result["aspect_filters"] = aspects
            break
    # A certification or grade must be requested explicitly, never invented by the LLM.
    if re.search(r"\brefurb(?:ished)?\b", q) and not re.search(
            r"\b(?:exclude|not|no|non|without)\s+refurb|\b(?:certified|excellent|very\s+good|good|seller)\b", q):
        result["conditions"] = ["Refurbished"]
    from backend.filters.declarative_engine import DeclarativeFilterEngine
    detected = DeclarativeFilterEngine.detect_filters(prompt)
    for field, val in detected.items():
        if val is not None:
            result[field] = val
    from backend.filters.location_compiler import LocationCompiler
    loc_intents = LocationCompiler.detect_location_intents(prompt)
    if loc_intents.get("location"):
        result["location"] = loc_intents["location"]
    if loc_intents.get("item_location"):
        result["item_location"] = loc_intents["item_location"]
    if loc_intents.get("delivery_location"):
        result["delivery_location"] = loc_intents["delivery_location"]
    if loc_intents.get("region"):
        result["region"] = loc_intents["region"]
    if loc_intents.get("target_audience"):
        result["target_audience"] = loc_intents["target_audience"]
    if loc_intents.get("manufacturing_origin"):
        result["manufacturing_origin"] = loc_intents["manufacturing_origin"]
    if loc_intents.get("plug_compatibility"):
        result["plug_compatibility"] = loc_intents["plug_compatibility"]
    if loc_intents.get("language_feature"):
        result["language_feature"] = loc_intents["language_feature"]
    if loc_intents.get("is_multi_country"):
        result["is_multi_country"] = loc_intents["is_multi_country"]
    if loc_intents.get("location_limitation"):
        result["location_limitation"] = loc_intents["location_limitation"]
    if loc_intents.get("excluded_country"):
        result["excluded_country"] = loc_intents["excluded_country"]
    if loc_intents.get("preferred_location"):
        result["preferred_location"] = loc_intents["preferred_location"]

    if "currency" not in result or not result["currency"]:
        if re.search(r"a\$|(?:\baud\b)", q, re.I):
            result["currency"] = "AUD"
        elif re.search(r"c\$|(?:\bcad\b)", q, re.I):
            result["currency"] = "CAD"
        elif re.search(r"[£]|(?:\b(?:pounds?|gbp)\b)", q, re.I):
            result["currency"] = "GBP"
        elif re.search(r"[€]|(?:\b(?:euros?|eur)\b)", q, re.I):
            result["currency"] = "EUR"
        elif re.search(r"[¥]|(?:\b(?:jpy|yen)\b)", q, re.I):
            result["currency"] = "JPY"
        elif re.search(r"[₹]|(?:\b(?:inr|rupees?)\b)", q, re.I):
            result["currency"] = "INR"
        elif re.search(r"\b(?:pkr|rs\.?)\b", q, re.I):
            result["currency"] = "PKR"
        elif re.search(r"[₩]|(?:\b(?:krw|won)\b)", q, re.I):
            result["currency"] = "KRW"
        elif re.search(r"[₽]|(?:\b(?:rub|rubles?)\b)", q, re.I):
            result["currency"] = "RUB"
        elif re.search(r"[₪]|(?:\b(?:ils|shekels?)\b)", q, re.I):
            result["currency"] = "ILS"
        elif re.search(r"[₫]|(?:\b(?:vnd|dong)\b)", q, re.I):
            result["currency"] = "VND"
        elif re.search(r"\b(?:chf|francs?)\b", q, re.I):
            result["currency"] = "CHF"
        elif re.search(r"r\$|(?:\b(?:brl|reais|real)\b)", q, re.I):
            result["currency"] = "BRL"
        elif re.search(r"\b(?:mxn|pesos?)\b", q, re.I):
            result["currency"] = "MXN"
        elif re.search(r"\b(?:pln|zloty|zł)\b", q, re.I):
            result["currency"] = "PLN"
        elif re.search(r"\b(?:sek|krona)\b", q, re.I):
            result["currency"] = "SEK"
        elif re.search(r"[\$]|(?:\b(?:dollars?|bucks?|usd)\b)", q, re.I):
            result["currency"] = "USD"

    aspects = dict(result.get("aspect_filters") or {})
    # Never allow budget/price/meta keys inside aspect_filters; promote numeric budget to price_max
    _NON_ASPECT_META_KEYS = {
        "budget", "price", "price_max", "price_min", "max_price", "min_price",
        "max price", "min price", "currency", "use_case", "use case",
        "intended_use", "purpose", "sort", "limit",
    }
    for _ak in list(aspects.keys()):
        _ak_low = str(_ak).strip().lower()
        if _ak_low in _NON_ASPECT_META_KEYS:
            _raw_meta = aspects.pop(_ak)
            if _ak_low in {"budget", "price", "price_max", "max_price", "max price"} and result.get("price_max") is None:
                _sample = _raw_meta[0] if isinstance(_raw_meta, list) and _raw_meta else _raw_meta
                _m_num = re.search(r"\d+(?:\.\d+)?", str(_sample or ""))
                if _m_num:
                    result["price_max"] = float(_m_num.group(0))
            elif _ak_low in {"price_min", "min_price", "min price"} and result.get("price_min") is None:
                _sample = _raw_meta[0] if isinstance(_raw_meta, list) and _raw_meta else _raw_meta
                _m_num = re.search(r"\d+(?:\.\d+)?", str(_sample or ""))
                if _m_num:
                    result["price_min"] = float(_m_num.group(0))
    if loc_intents.get("manufacturing_origin"):
        aspects.setdefault("Country/Region of Manufacture", [loc_intents["manufacturing_origin"]["country_name"]])
    if loc_intents.get("language_feature"):
        aspects.setdefault("Language", [loc_intents["language_feature"]])
    if re.search(r"\b(?:hard\s*(?:drive|disk)?|hdd)\b", q) and "ssd" not in q:
        for key in ("SSD Capacity", "Storage", "Storage Capacity"):
            if key in aspects:
                aspects["Hard Drive Capacity"] = aspects.pop(key)
    result["aspect_filters"] = canonical_aspects(aspects, result.get("category_id"))
    sq = result.get("search_query") or ""
    patterns = [r"\b(?:newly\s+listed|ending\s+soonest|ending\s+soon|best\s+match|nearest\s+first|nearest|newest|latest)\b",
                r"\b(?:hard\s*(?:drive|disk)|hdd)\b",
                r"\b(?:for|in|from|located\s+in)?\s*(?:asia|europe|north\s+america|worldwide)\b"]
    patterns += [r"\b" + re.escape(label).replace(r"\ ", r"\s+") + r"\b" for label in TOGGLES.values()]
    patterns += [r"\b(?:turn\s+off|turn\s+on|enable|disable)\b"]
    for pattern in patterns:
        sq = re.sub(pattern, " ", sq, flags=re.I)
    result["search_query"] = DeclarativeFilterEngine.clean_product_query(sq)
    return result
