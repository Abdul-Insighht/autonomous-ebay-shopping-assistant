"""
Location Compiler (Stage 3 & Stage 5).
Single Source of Truth (SSOT) for country code resolution, location intent extraction,
Browse API location filter compilation, query clause sanitization, and local post-search validation.
"""

from typing import Any, Dict, List, Optional, Tuple
import re

# ==============================================================================
# Comprehensive ISO 3166-1 Alpha-2 Country Dataset & Common Aliases
# ==============================================================================

# Complete official ISO-3166-1 alpha-2 codes and comprehensive english aliases
COUNTRY_MAP: Dict[str, str] = {
    # North America
    "united states": "US", "usa": "US", "us": "US", "u.s.": "US", "u.s.a.": "US", "america": "US", "domestic": "US",
    "canada": "CA", "mexico": "MX",
    # Europe
    "united kingdom": "GB", "uk": "GB", "u.k.": "GB", "great britain": "GB", "britain": "GB", "england": "GB", "scotland": "GB", "wales": "GB",
    "germany": "DE", "deutschland": "DE", "france": "FR", "italy": "IT", "italia": "IT", "spain": "ES", "espana": "ES",
    "netherlands": "NL", "holland": "NL", "belgium": "BE", "switzerland": "CH", "austria": "AT", "sweden": "SE",
    "norway": "NO", "denmark": "DK", "finland": "FI", "ireland": "IE", "poland": "PL", "portugal": "PT", "greece": "GR",
    "czech republic": "CZ", "czechia": "CZ", "hungary": "HU", "romania": "RO", "bulgaria": "BG", "croatia": "HR",
    "slovakia": "SK", "slovenia": "SI", "estonia": "EE", "latvia": "LV", "lithuania": "LT", "cyprus": "CY", "malta": "MT",
    "luxembourg": "LU", "iceland": "IS", "ukraine": "UA", "russia": "RU", "russian federation": "RU", "serbia": "RS",
    # Asia & Middle East
    "pakistan": "PK", "japan": "JP", "china": "CN", "india": "IN", "south korea": "KR", "korea": "KR",
    "taiwan": "TW", "hong kong": "HK", "singapore": "SG", "malaysia": "MY", "thailand": "TH", "indonesia": "ID",
    "vietnam": "VN", "philippines": "PH", "bangladesh": "BD", "sri lanka": "LK", "nepal": "NP",
    "saudi arabia": "SA", "united arab emirates": "AE", "uae": "AE", "u.a.e.": "AE", "israel": "IL", "turkey": "TR", "turkiye": "TR",
    "qatar": "QA", "kuwait": "KW", "bahrain": "BH", "oman": "OM", "jordan": "JO", "lebanon": "LB",
    # Oceania
    "australia": "AU", "new zealand": "NZ",
    # South & Central America
    "brazil": "BR", "brasil": "BR", "argentina": "AR", "chile": "CL", "colombia": "CO", "peru": "PE",
    "venezuela": "VE", "ecuador": "EC", "panama": "PA", "costa rica": "CR",
    # Africa
    "south africa": "ZA", "egypt": "EG", "nigeria": "NG", "kenya": "KE", "morocco": "MA", "ghana": "GH"
}

# Optional dynamic extension via pycountry if available
try:
    import pycountry
    for c in pycountry.countries:
        COUNTRY_MAP.setdefault(c.name.lower(), c.alpha_2)
        if hasattr(c, "common_name"):
            COUNTRY_MAP.setdefault(c.common_name.lower(), c.alpha_2)
except Exception:
    pass

# Regions supported by eBay Browse API
REGIONAL_CODES: Dict[str, str] = {
    "worldwide": "WORLDWIDE",
    "global": "WORLDWIDE",
    "north america": "NORTH_AMERICA",
}

REGIONAL_COUNTRY_GROUPS: Dict[str, str] = {
    "asia": "CN|JP|KR|SG|TW|IN",
    "europe": "DE|FR|GB|IT|ES",
}

# Demonyms / Nationalities to ISO country codes
DEMONYM_MAP: Dict[str, str] = {
    "pakistani": "PK", "japanese": "JP", "german": "DE", "american": "US", "british": "GB", "english": "GB",
    "chinese": "CN", "canadian": "CA", "swiss": "CH", "korean": "KR", "south korean": "KR", "french": "FR",
    "italian": "IT", "indian": "IN", "australian": "AU", "mexican": "MX", "spanish": "ES", "dutch": "NL",
    "swedish": "SE", "russian": "RU", "brazilian": "BR", "turkish": "TR", "irish": "IE"
}

CODE_TO_NAME: Dict[str, str] = {
    "PK": "Pakistan", "JP": "Japan", "DE": "Germany", "US": "United States", "GB": "United Kingdom",
    "CN": "China", "CA": "Canada", "CH": "Switzerland", "KR": "South Korea", "FR": "France",
    "IT": "Italy", "IN": "India", "AU": "Australia", "MX": "Mexico", "ES": "Spain", "NL": "Netherlands"
}


class LocationCompiler:
    """Stage 3 & Stage 5 Location Engine."""

    @classmethod
    def resolve_country_code(cls, name_or_code: str) -> Optional[str]:
        if not name_or_code:
            return None
        raw = str(name_or_code).strip().lower()
        raw = re.sub(r"\s+only$", "", raw).strip()
        if raw.upper() in COUNTRY_MAP.values():
            return raw.upper()
        return COUNTRY_MAP.get(raw)

    @classmethod
    def detect_location_intents(cls, query: str) -> Dict[str, Any]:
        """
        Stage 2: Deterministic Linguistic Location & Origin Classifier.
        Distinguishes between:
        1. Target Audience: 'for Pakistani customers' -> target_audience (NO item location)
        2. Country of Origin: 'Japanese-made' -> manufacturing_origin (NO item location)
        3. Technical Compatibility: 'compatible with UK power plugs' -> plug_compatibility (NO item location)
        4. Language Feature: 'support Japanese language' -> language_feature (NO item location)
        5. Multi-Country Union: 'from the US or Japan' -> itemLocationCountry:US|JP
        6. Physical Item Location: 'from Pakistan' -> itemLocationCountry:PK
        7. Delivery Location: 'shipping to Canada' -> deliveryCountry:CA
        """
        if not query:
            return {}

        text = query.lower()
        results: Dict[str, Any] = {
            "item_location": None,
            "delivery_location": None,
            "region": None,
            "target_audience": None,
            "manufacturing_origin": None,
            "plug_compatibility": None,
            "language_feature": None,
            "is_multi_country": False,
        }

        # 0A. Target Audience extraction: for X customers / users / audience / buyers
        m_aud = re.search(r"\bfor\s+(?:the\s+)?([a-z\s]+?)\s+(?:customers|users|buyers|audience|market|students|people|professionals)\b", text)
        if m_aud:
            raw_aud = m_aud.group(1).strip()
            aud_code = DEMONYM_MAP.get(raw_aud) or cls._match_country(raw_aud)
            if aud_code:
                results["target_audience"] = {
                    "demonym": raw_aud.title(),
                    "country_name": CODE_TO_NAME.get(aud_code, raw_aud.title()),
                    "country_code": aud_code,
                    "intent": "TARGET_AUDIENCE"
                }

        # 0B. Country/Region of Manufacture: e.g. Japanese-made, Pakistan-made, Made in Japan
        m_origin = re.search(r"\b([a-z]+)(?:-made|\s+made)\b|\bmade\s+in\s+([a-z\s]+?)(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", text)
        if m_origin:
            raw_orig = (m_origin.group(1) or m_origin.group(2) or "").strip()
            orig_code = DEMONYM_MAP.get(raw_orig) or cls._match_country(raw_orig)
            if orig_code:
                results["manufacturing_origin"] = {
                    "country_name": CODE_TO_NAME.get(orig_code, raw_orig.title()),
                    "country_code": orig_code,
                    "aspect_name": "Country/Region of Manufacture"
                }

        # 0C. Technical Plug / Power Compatibility: e.g. compatible with UK power plugs, UK plug
        m_plug = re.search(r"\b(?:compatible\s+with|[a-z]+\s+with)\s+(?:the\s+)?([a-z\s]+?)\s+(?:power\s+)?(?:plugs?|adapters?|sockets?|voltage)\b", text)
        if m_plug:
            plug_region = m_plug.group(1).strip()
            results["plug_compatibility"] = plug_region.upper()

        # 0D. Language Feature: e.g. support Japanese language, with Arabic language
        m_lang = re.search(r"\b(?:support|supports|with|in)\s+([a-z]+)\s+language\b", text)
        if m_lang:
            results["language_feature"] = m_lang.group(1).title()

        # 0E. Multi-Country Union: e.g. from the US or Japan, located in USA or Canada
        m_multi = re.search(r"\b(?:from|located\s+in|based\s+in)\s+(?:the\s+)?([a-z\s]+?)\s+or\s+(?:the\s+)?([a-z\s]+?)(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", text)
        if m_multi:
            c1_raw = m_multi.group(1).strip()
            c2_raw = m_multi.group(2).strip()
            code1 = COUNTRY_MAP.get(c1_raw) or DEMONYM_MAP.get(c1_raw)
            code2 = COUNTRY_MAP.get(c2_raw) or DEMONYM_MAP.get(c2_raw)
            if code1 and code2:
                results["item_location"] = {
                    "country_name": f"{CODE_TO_NAME.get(code1, c1_raw.title())} / {CODE_TO_NAME.get(code2, c2_raw.title())}",
                    "country_code": f"{code1}|{code2}",
                    "country_codes": [code1, code2],
                    "location_type": "ITEM_LOCATION",
                    "is_multi_country": True
                }
                results["is_multi_country"] = True

        # 0F. Negative Country Exclusion: e.g. not from China, except Pakistan, excluding China
        m_neg = re.search(r"\b(?:not\s+from|except\s+for|except|excluding|outside\s+(?:of\s+)?|other\s+than)\s+(?:the\s+)?([a-z\s]+?)(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", text)
        if m_neg:
            raw_neg = m_neg.group(1).strip()
            neg_code = cls._match_country(raw_neg) or DEMONYM_MAP.get(raw_neg)
            if neg_code:
                c_name = CODE_TO_NAME.get(neg_code, raw_neg.title())
                results["excluded_country"] = {
                    "country_name": c_name,
                    "country_code": neg_code,
                    "limitation_reported": True,
                    "limitation_reason": f"eBay search engine does not support negative country exclusion filters (cannot exclude items from {c_name}).",
                    "recommended_alternative": "US, Europe, or North America"
                }
                results["location_limitation"] = results["excluded_country"]

        # 0G. Preferred Location with Fallback Policy: e.g. somewhere in Europe, preferably Germany
        m_pref = re.search(r"\b(?:from\s+somewhere\s+in|somewhere\s+in|in|from)\s+([a-z\s]+?),\s*(?:preferably|ideally|mostly)\s+([a-z\s]+?)(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", text)
        if m_pref:
            broad_raw = m_pref.group(1).strip()
            pref_raw = m_pref.group(2).strip()
            pref_code = cls._match_country(pref_raw) or DEMONYM_MAP.get(pref_raw)
            if pref_code:
                pref_name = CODE_TO_NAME.get(pref_code, pref_raw.title())
                results["preferred_location"] = {
                    "preferred_country_name": pref_name,
                    "preferred_country_code": pref_code,
                    "broad_region": broad_raw.title(),
                    "fallback_policy": f"Exact {pref_name} preferred, with explicit fallback to {broad_raw.title()}"
                }
                results["item_location"] = {
                    "country_name": pref_name,
                    "country_code": pref_code,
                    "location_type": "ITEM_LOCATION",
                    "fallback_policy": results["preferred_location"]["fallback_policy"]
                }

        # 1. Delivery location extraction: ships to X, shipping to X, deliver to X, delivery to X
        for country_name, code in sorted(COUNTRY_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(rf"\b(?:ship|ships|shipping|deliver|delivers|delivery)\s+(?:to|for)\s+(?:the\s+)?{re.escape(country_name)}\b", text):
                results["delivery_location"] = {
                    "country_name": country_name.title(),
                    "country_code": code,
                    "location_type": "DELIVERY_LOCATION"
                }
                break

        # 2. Item location extraction: Only if NOT manufacturing origin, NOT target audience, NOT technical plug spec, NOT multi-country, NOT excluded_country
        if not results["manufacturing_origin"] and not results["target_audience"] and not results["plug_compatibility"] and not results["is_multi_country"] and not results.get("excluded_country"):
            for country_name, code in sorted(COUNTRY_MAP.items(), key=lambda x: len(x[0]), reverse=True):
                # Guard against plug spec or language spec
                if re.search(rf"\b{re.escape(country_name)}\s+(?:power\s+)?(?:plugs?|adapters?|sockets?|voltage)\b", text):
                    continue
                if re.search(rf"\b{re.escape(country_name)}\s+language\b", text):
                    continue
                if re.search(rf"\b(?:from|located\s+in|based\s+in|item\s+location|in)\s+(?:the\s+)?{re.escape(country_name)}\b", text):
                    results["item_location"] = {
                        "country_name": country_name.title(),
                        "country_code": code,
                        "location_type": "ITEM_LOCATION"
                    }
                    break

            if not results["item_location"]:
                for reg, rcode in REGIONAL_CODES.items():
                    if re.search(rf"\b(?:from|located\s+in|based\s+in|item\s+location)\s+(?:the\s+)?{re.escape(reg)}\b", text):
                        results["region"] = rcode
                        break
                if not results["region"]:
                    for reg, group in REGIONAL_COUNTRY_GROUPS.items():
                        if re.search(rf"\b(?:from|located\s+in|based\s+in|item\s+location)\s+(?:the\s+)?{re.escape(reg)}\b", text):
                            results["region"] = reg.upper()
                            break

        # Attach primary legacy-compatible 'location' field ONLY if actual physical location was requested
        primary = results["item_location"] or results["delivery_location"]
        if primary:
            results["location"] = primary

        return results

    @classmethod
    def _match_country(cls, candidate: str) -> Optional[str]:
        """Matches candidate string against country dictionary with exact phrase prioritization."""
        c_clean = candidate.strip().lower()
        if c_clean in COUNTRY_MAP:
            return COUNTRY_MAP[c_clean]
        for name, code in sorted(COUNTRY_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(rf"\b{re.escape(name)}\b", c_clean):
                return code
        return None

    @classmethod
    def compile_location_filter(cls, location: Optional[Dict[str, Any]]) -> Optional[str]:
        """
        Stage 3: Compiles a single location object into an eBay Browse API filter string.
        Examples:
          {'country_code': 'PK', 'location_type': 'ITEM_LOCATION'} -> 'itemLocationCountry:PK'
          {'country_code': 'CA', 'location_type': 'DELIVERY_LOCATION'} -> 'deliveryCountry:CA'
        """
        if not location:
            return None
        country_code = location.get("country_code")
        location_type = location.get("location_type", "ITEM_LOCATION")
        if not country_code:
            return None
        if location_type == "ITEM_LOCATION":
            return f"itemLocationCountry:{country_code.upper()}"
        if location_type == "DELIVERY_LOCATION":
            return f"deliveryCountry:{country_code.upper()}"
        return None

    @classmethod
    def compile_location_filters(cls, constraints: Dict[str, Any]) -> List[str]:
        """
        Stage 3 & 4: Compiles all location constraints into eBay Browse API filter strings.
        Ensures itemLocationCountry and itemLocationRegion are NEVER combined (mutually exclusive).
        """
        filters: List[str] = []
        loc_data = constraints.get("location") or {}
        item_loc = constraints.get("item_location")
        deliv_loc = constraints.get("delivery_location")

        # 1. Delivery Country
        if isinstance(deliv_loc, dict) and deliv_loc.get("country_code"):
            filters.append(f"deliveryCountry:{deliv_loc['country_code'].upper()}")
        elif isinstance(deliv_loc, str) and cls.resolve_country_code(deliv_loc):
            filters.append(f"deliveryCountry:{cls.resolve_country_code(deliv_loc)}")

        # 2. Item Location Country vs Region
        applied_item_filter = False
        if isinstance(loc_data, dict) and loc_data.get("country_code"):
            c_code = loc_data['country_code'].upper()
            if loc_data.get("location_type") == "DELIVERY_LOCATION" and f"deliveryCountry:{c_code}" not in filters:
                filters.append(f"deliveryCountry:{c_code}")
            elif loc_data.get("location_type") == "ITEM_LOCATION":
                formatted_code = f"{{{c_code}}}" if "|" in c_code else c_code
                filters.append(f"itemLocationCountry:{formatted_code}")
                applied_item_filter = True

        if not applied_item_filter and item_loc:
            if isinstance(item_loc, dict) and item_loc.get("country_code"):
                c_code = item_loc['country_code'].upper()
                formatted_code = f"{{{c_code}}}" if "|" in c_code else c_code
                filters.append(f"itemLocationCountry:{formatted_code}")
                applied_item_filter = True
            elif isinstance(item_loc, str):
                c_clean = item_loc.strip().lower()
                # Check regional
                if c_clean in REGIONAL_CODES:
                    filters.append(f"itemLocationRegion:{REGIONAL_CODES[c_clean]}")
                    applied_item_filter = True
                elif c_clean in REGIONAL_COUNTRY_GROUPS:
                    filters.append(f"itemLocationCountry:{REGIONAL_COUNTRY_GROUPS[c_clean]}")
                    applied_item_filter = True
                else:
                    code = cls.resolve_country_code(c_clean)
                    if code:
                        filters.append(f"itemLocationCountry:{code}")
                        applied_item_filter = True

        # Region fallback if requested explicitly
        if not applied_item_filter and constraints.get("region"):
            region = str(constraints["region"]).strip().upper()
            if region in REGIONAL_CODES.values():
                filters.append(f"itemLocationRegion:{region}")
            elif region.lower() in REGIONAL_COUNTRY_GROUPS:
                filters.append(f"itemLocationCountry:{REGIONAL_COUNTRY_GROUPS[region.lower()]}")

        return filters

    @classmethod
    def clean_location_clauses(cls, text: str) -> str:
        """
        Strips location-related phrases so they never leak into the search keyword query.
        """
        if not text:
            return ""
        q = text

        # Strip action lead phrases
        q = re.sub(r"^(?:i\s+want\s+to\s+buy\s+|i\s+want\s+to\s+purchase\s+|i\s+need\s+to\s+buy\s+|buy\s+me\s+|buy\s+an?\s+|buy\s+)", "", q, flags=re.I)

        # Strip Negative Exclusion phrases FIRST: e.g. 'not from China', 'except Pakistan', 'from any country except Pakistan'
        q = re.sub(r"\b(?:from\s+any\s+country\s+)?(?:not\s+from|except\s+for|except|excluding|outside\s+(?:of\s+)?|other\s+than)\s+(?:the\s+)?[a-z\s]+?(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", " ", q, flags=re.I)

        # Strip delivery phrases: e.g. 'shipping to Pakistan', 'ships to Canada'
        q = re.sub(r"\b(?:ship|ships|shipping|deliver|delivers|delivery)\s+(?:to|for)\s+[a-z\s\.\-]{2,30}?(?=\s+(?:from|with|under|in|and|$)|$)", " ", q, flags=re.I)

        # Strip item location phrases: e.g. 'from Pakistan', 'located in Germany'
        q = re.sub(r"\b(?:from|located\s+in|based\s+in|item\s+location)\s+(?:the\s+)?[a-z\s\.\-]{2,30}?(?=\s+(?:shipping|ships|deliver|with|under|to|and|$)|$)", " ", q, flags=re.I)

        # Strip Target Audience: e.g. 'for Pakistani customers', 'for Japanese users'
        q = re.sub(r"\bfor\s+(?:the\s+)?[a-z\s]+?\s*(?:customers|users|buyers|audience|market|students|people|professionals)\b", " ", q, flags=re.I)

        # Strip Preferred Location phrases: e.g. 'from somewhere in Europe, preferably Germany'
        q = re.sub(r"\b(?:from\s+somewhere\s+in|somewhere\s+in|in|from)\s+[a-z\s]+?,\s*(?:preferably|ideally|mostly)\s+[a-z\s]+?\b", " ", q, flags=re.I)

        # Strip Negative Exclusion phrases: e.g. 'not from China', 'except Pakistan', 'from any country except Pakistan'
        q = re.sub(r"\b(?:from\s+any\s+country\s+)?(?:not\s+from|except\s+for|except|excluding|outside\s+(?:of\s+)?|other\s+than)\s+(?:the\s+)?[a-z\s]+?\b", " ", q, flags=re.I)

        # Strip Multi-country disjunctions: e.g. 'from the US or Japan'
        q = re.sub(r"\b(?:from|located\s+in)\s+(?:the\s+)?[a-z\s]+?\s+or\s+(?:the\s+)?[a-z\s]+?\b", " ", q, flags=re.I)

        # NOTE: Country of Origin (e.g. 'Japanese-made', 'Pakistan-made') is intentionally PRESERVED in search keywords
        # so eBay search matches listings with 'Made in Japan' / 'Made in Pakistan' in listing title,
        # while NOT restricting the physical warehouse itemLocationCountry.

        # Strip country names preceded by 'from', 'in', 'located in', etc.
        for c_name in sorted(COUNTRY_MAP.keys(), key=len, reverse=True):
            # Guard: If country name is modifying plug spec or language spec, preserve it!
            if re.search(rf"\b{re.escape(c_name)}\s+(?:power\s+)?(?:plugs?|adapters?|sockets?|voltage)\b", q, flags=re.I):
                continue
            if re.search(rf"\b{re.escape(c_name)}\s+language\b", q, flags=re.I):
                continue
            q = re.sub(rf"\b(?:from|located\s+in|based\s+in|item\s+location|in)\s+(?:the\s+)?{re.escape(c_name)}\b", " ", q, flags=re.I)

        # Strip standalone regions
        q = re.sub(r"\b(?:located\s+in|from|in)?\s*(?:worldwide|global|north\s+america|asia|europe|domestic)\b", " ", q, flags=re.I)

        return re.sub(r"\s+", " ", q).strip()

    @classmethod
    def validate_item_location(cls, items: List[Dict[str, Any]], requested_country: str) -> Dict[str, Any]:
        """
        Stage 5: Deterministic Local Validator.
        Verifies each item's actual country against requested_country.
        If country is missing or does not match, listing is rejected / UNVERIFIED.
        """
        verified = []
        rejected = []
        req_raw = requested_country.upper()
        if "|" in req_raw:
            allowed = {cls.resolve_country_code(c) or c for c in req_raw.split("|")}
        else:
            allowed = {cls.resolve_country_code(req_raw) or req_raw}

        for item in items:
            actual_country = str(item.get("itemLocation", {}).get("country", "")).strip().upper()
            if actual_country and actual_country in allowed:
                verified.append(item)
            else:
                rejected.append(item)

        return {
            "verified_items": verified,
            "rejected_items": rejected,
            "verified_count": len(verified),
            "rejected_count": len(rejected),
            "requested_country": "|".join(sorted(allowed)),
        }

