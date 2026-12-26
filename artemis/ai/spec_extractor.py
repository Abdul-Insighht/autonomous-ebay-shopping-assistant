import re
from typing import Any, Dict, List, Optional


class ProductSpecExtractor:
    """
    Universal, category-agnostic specification extractor driven by eBay item
    metadata (`aspects` / `localizedAspects`), live Taxonomy/Browse aspect
    refinements (`discovery_report` / `search_evidence`), and universal
    quantitative unit tokens. Contains zero category-specific branches.
    """

    _IGNORED_ASPECT_KEYS = {
        "brand",
        "model",
        "series",
        "mpn",
        "upc",
        "ean",
        "isbn",
        "gtin",
        "epid",
        "manufacturer part number",
        "country/region of manufacture",
        "california prop 65 warning",
        "custom bundle",
    }

    _IGNORED_ASPECT_VALUES = {
        "does not apply",
        "n/a",
        "na",
        "none",
        "unknown",
        "unbranded",
        "not applicable",
        "see description",
    }

    # Universal quantitative measurement/specification token pattern (works across all domains)
    _UNIVERSAL_UNIT_PATTERN = re.compile(
        r"\b("
        r"\d{1,4}(?:\.\d+)?\s*(?:GB|TB|MB)\s*(?:RAM|Memory|DDR\d|SSD|NVMe|HDD|Storage)?"
        r"|\d{1,4}(?:\.\d+)?\s*(?:fl\.?\s*oz|oz|ml|l|liter|lb|lbs|kg|g|mg|ct|carat)"
        r"|\d{1,4}(?:\.\d+)?\s*(?:Hz|kHz|MHz|GHz|W|Watt|Watts|V|Volt|mAh|Ah|Wh|MP|Megapixels?|lm|Lumens?|BTU|dB|PSI|RPM|CFM)"
        r"|\d{1,3}(?:\.\d+)?\s*(?:\"|-inch|inch|in\.?|ft|feet|mm|cm|m)\b"
        r"|\d{1,3}\s*(?:-|\s)?(?:Pack|Pc|Pcs|Piece|Pieces|Slice|Cup|Speed|Port|Channel|Set|Pair|Count)\b"
        r"|(?:4K\s*UHD|1440p\s*QHD|1080p(?:\s*Full\s*HD)?|8K)"
        r")\b",
        re.IGNORECASE,
    )

    @classmethod
    def _merge_item_aspects(cls, item: Dict[str, Any], external_aspects: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
        merged: Dict[str, str] = {}
        sources = []
        if isinstance(external_aspects, dict):
            sources.append(external_aspects)
        if isinstance(item.get("aspects"), dict):
            sources.append(item["aspects"])

        for src in sources:
            for k, v in src.items():
                if not k or v is None:
                    continue
                val_str = str(v[0]).strip() if isinstance(v, list) and v else str(v).strip()
                if val_str and val_str.lower() not in cls._IGNORED_ASPECT_VALUES:
                    merged[str(k).strip()] = val_str

        localized = item.get("localizedAspects") or []
        if isinstance(localized, list):
            for entry in localized:
                if isinstance(entry, dict) and entry.get("name") and entry.get("value") is not None:
                    k = str(entry["name"]).strip()
                    v = entry["value"]
                    val_str = str(v[0]).strip() if isinstance(v, list) and v else str(v).strip()
                    if k and val_str and val_str.lower() not in cls._IGNORED_ASPECT_VALUES:
                        merged.setdefault(k, val_str)

        return merged

    @classmethod
    def _normalize_compact(cls, text: str) -> str:
        return re.sub(r"[\s\-_]+", "", (text or "").lower())

    @classmethod
    def _match_live_category_aspects_in_title(
        cls,
        title: str,
        discovery_report: Optional[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]],
    ) -> Dict[str, str]:
        """
        Matches option values from live eBay Taxonomy/Browse aspect distributions
        against the listing title when structured item aspects are not populated.
        """
        matched: Dict[str, str] = {}
        if not title:
            return matched

        title_lower = title.lower()
        title_compact = cls._normalize_compact(title)

        # Collect candidate aspect -> option values from live discovery & refinements
        candidate_options: Dict[str, List[str]] = {}
        if isinstance(discovery_report, dict):
            for asp_name, opts in (discovery_report.get("aspect_options") or {}).items():
                if str(asp_name).strip().lower() not in cls._IGNORED_ASPECT_KEYS and isinstance(opts, list):
                    candidate_options.setdefault(str(asp_name), []).extend(str(o) for o in opts if o)

        if isinstance(constraints, dict):
            evidence_dists = ((constraints.get("search_evidence") or {}).get("aspect_distributions") or {})
            if isinstance(evidence_dists, dict):
                for asp_name, val_counts in evidence_dists.items():
                    if str(asp_name).strip().lower() not in cls._IGNORED_ASPECT_KEYS and isinstance(val_counts, dict):
                        candidate_options.setdefault(str(asp_name), []).extend(str(o) for o in val_counts.keys() if o)

            for asp_name, vals in (constraints.get("aspect_filters") or {}).items():
                if str(asp_name).strip().lower() not in cls._IGNORED_ASPECT_KEYS:
                    v_list = vals if isinstance(vals, list) else [vals]
                    candidate_options.setdefault(str(asp_name), []).extend(str(o) for o in v_list if o)

        def _is_valid_context(asp_name: str, match_obj, full_title: str) -> bool:
            asp_low = asp_name.lower()
            end = match_obj.end()
            trailing = full_title[end : end + 15].lower()
            if any(w in asp_low for w in ("storage", "ssd", "hard drive", "hdd", "drive")):
                # Storage cannot be followed by RAM/Memory in title
                if re.match(r"^\s*(?:ram|memory|ddr\d?)\b", trailing):
                    return False
            if any(w in asp_low for w in ("ram", "memory")):
                # RAM cannot be followed by SSD/HDD/Storage in title
                if re.match(r"^\s*(?:ssd|hdd|storage|nvme|emmc)\b", trailing):
                    return False
            return True

        for asp_name, options in candidate_options.items():
            for opt in options:
                opt_clean = opt.strip()
                if len(opt_clean) < 2 or opt_clean.lower() in cls._IGNORED_ASPECT_VALUES:
                    continue
                # For numeric/unit options (e.g. 12 GB, 16 GB, 14 in), NEVER match as a substring of a larger number!
                opt_words = opt_clean.split()
                if len(opt_words) > 1 and re.match(r"^\d", opt_words[0]):
                    # Must have negative lookbehind for digit before the first numeric word
                    pattern = rf"(?<!\d)\b{re.escape(opt_words[0])}\s*{re.escape(' '.join(opt_words[1:]))}\b"
                elif re.match(r"^\d", opt_clean):
                    pattern = rf"(?<!\d)\b{re.escape(opt_clean)}\b"
                else:
                    pattern = rf"\b{re.escape(opt_clean)}\b"

                m = re.search(pattern, title, re.IGNORECASE)
                if not m and "in" in opt_clean.lower() and re.match(r"^\d+(?:\.\d+)?\s*in", opt_clean, re.I):
                    # Check for quote mark notation in title (e.g. 14 in vs 14")
                    num_match = re.match(r"^(\d+(?:\.\d+)?)", opt_clean)
                    if num_match:
                        inch_num = num_match.group(1)
                        m = re.search(rf"(?<!\d)\b{re.escape(inch_num)}\s*[\"|\-inch|inch]\b", title, re.IGNORECASE)

                if m and _is_valid_context(asp_name, m, title):
                    matched[asp_name] = opt_clean
                    break
            if len(matched) >= 3:
                break

        return matched

    @classmethod
    def _extract_universal_title_tokens(cls, title: str) -> Dict[str, str]:
        """
        Universal fallback extractor that pulls quantitative/unit tokens directly
        from the listing title without any category assumptions.
        """
        specs: Dict[str, str] = {}
        if not title:
            return specs

        seen_norm = set()
        for m in cls._UNIVERSAL_UNIT_PATTERN.finditer(title):
            token = re.sub(r"\s+", " ", m.group(1)).strip()
            # Normalize quote mark to -inch for clean speech
            if token.endswith('"'):
                token = token[:-1].strip() + "-inch"
            # Attach trailing context noun if unit is bare GB/TB and next word in title clarifies it
            end_pos = m.end()
            rem = title[end_pos : end_pos + 12]
            if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:GB|TB)", token, re.I):
                ctx_m = re.match(r"^\s*(RAM|Memory|SSD|NVMe|HDD|Storage)\b", rem, re.I)
                if ctx_m:
                    qual = ctx_m.group(1).upper() if ctx_m.group(1).upper() in {"RAM", "SSD", "HDD"} else ctx_m.group(1).title()
                    token = f"{token.upper().replace(' ', '')} {qual}"
                else:
                    token = token.upper().replace(" ", "")
            norm = cls._normalize_compact(token)
            if norm not in seen_norm:
                seen_norm.add(norm)
                specs[f"spec_{len(specs) + 1}"] = token
            if len(specs) >= 3:
                break

        return specs

    @classmethod
    def extract_universal_specs(
        cls,
        item: Optional[Dict[str, Any]],
        category_query: str = "",
        discovery_report: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Extracts key product specifications for ANY eBay category using:
        1. Structured item aspects (`aspects` / `localizedAspects`), prioritized by
           user-requested `aspect_filters` and live Taxonomy `available_aspect_names`.
        2. Live category aspect option matching against the item title.
        3. Universal quantitative/measurement token extraction from the title.
        Also reports whether specifications or condition require verification.
        """
        if not item or not isinstance(item, dict):
            return {
                "specs": {},
                "speech_text": "",
                "needs_verification": True,
                "missing_dimensions": ["specifications", "condition"],
            }

        title = str(item.get("title") or "")
        merged_aspects = cls._merge_item_aspects(item)

        ordered_specs: Dict[str, str] = {}
        priority_keys: List[str] = []

        req_filters = (constraints or {}).get("aspect_filters") or {}
        for k in req_filters.keys():
            if str(k).strip().lower() not in cls._IGNORED_ASPECT_KEYS:
                priority_keys.append(str(k).strip())

        for k in ((discovery_report or {}).get("available_aspect_names") or []):
            k_str = str(k).strip()
            if k_str.lower() not in cls._IGNORED_ASPECT_KEYS and k_str not in priority_keys:
                priority_keys.append(k_str)

        for k in merged_aspects.keys():
            if k.lower() not in cls._IGNORED_ASPECT_KEYS and k not in priority_keys:
                priority_keys.append(k)

        def _dim_concept(k: str) -> str:
            k_low = str(k).strip().lower()
            if any(w in k_low for w in ("ram", "memory")):
                return "ram"
            if any(w in k_low for w in ("storage", "ssd", "hard drive", "hdd", "drive capacity")):
                return "storage"
            if any(w in k_low for w in ("screen", "display")):
                return "screen"
            if any(w in k_low for w in ("processor", "cpu")):
                return "cpu"
            return k_low

        seen_dims = set()

        for key in priority_keys:
            dim = _dim_concept(key)
            if dim in seen_dims:
                continue
            val = merged_aspects.get(key)
            if not val:
                for mk, mv in merged_aspects.items():
                    if mk.lower() == key.lower():
                        val = mv
                        break
            if val:
                v_str = str(val).strip()
                # Skip bare numbers without units or descriptive context (e.g. Size: "15")
                if re.fullmatch(r"\d+(?:\.\d+)?", v_str):
                    continue
                ordered_specs[key] = v_str
                seen_dims.add(dim)
            if len(ordered_specs) >= 3:
                break

        # Supplement with live category aspect option matches in title
        if len(ordered_specs) < 3:
            title_aspect_matches = cls._match_live_category_aspects_in_title(title, discovery_report, constraints)
            for k, v in title_aspect_matches.items():
                dim = _dim_concept(k)
                if dim in seen_dims:
                    continue
                if k not in ordered_specs and cls._normalize_compact(v) not in {
                    cls._normalize_compact(ev) for ev in ordered_specs.values()
                }:
                    ordered_specs[k] = v
                    seen_dims.add(dim)
                if len(ordered_specs) >= 3:
                    break

        # Supplement with universal quantitative/unit tokens from title
        if len(ordered_specs) < 3:
            unit_tokens = cls._extract_universal_title_tokens(title)
            existing_norms = {cls._normalize_compact(ev) for ev in ordered_specs.values()}
            for k, v in unit_tokens.items():
                dim = _dim_concept(v)
                if dim in seen_dims:
                    continue
                v_norm = cls._normalize_compact(v)
                if not any(v_norm in en or en in v_norm for en in existing_norms):
                    ordered_specs[k] = v
                    seen_dims.add(dim)
                    existing_norms.add(v_norm)
                if len(ordered_specs) >= 3:
                    break

        speech_text = cls.format_specs_for_speech(category_query, ordered_specs)

        # Determine if specifications or condition need verification
        condition = item.get("condition")
        missing: List[str] = []

        # If only a single dimensional token (like screen size "15-inch") or zero specs were found,
        # or if user-requested non-brand aspects could not be confirmed from summary data, flag specifications.
        non_size_specs = [
            v for v in ordered_specs.values()
            if not re.fullmatch(r"\d{1,2}(?:\.\d+)?(?:-inch|\s*in\.?)", v.strip(), re.I)
        ]
        if not non_size_specs and not merged_aspects:
            missing.append("specifications")
        elif req_filters:
            for req_k, req_vals in req_filters.items():
                if str(req_k).strip().lower() in cls._IGNORED_ASPECT_KEYS:
                    continue
                v_list = req_vals if isinstance(req_vals, list) else [req_vals]
                confirmed = False
                for rv in v_list:
                    rv_norm = cls._normalize_compact(str(rv))
                    if rv_norm and (
                        rv_norm in cls._normalize_compact(title)
                        or any(rv_norm in cls._normalize_compact(av) for av in merged_aspects.values())
                    ):
                        confirmed = True
                        break
                if not confirmed and "specifications" not in missing:
                    missing.append("specifications")

        if not condition or str(condition).strip().lower() in {"unknown", "none", "verified", "null", "n/a", ""}:
            missing.append("condition")

        return {
            "specs": ordered_specs,
            "speech_text": speech_text,
            "needs_verification": len(missing) > 0,
            "missing_dimensions": missing,
        }

    @classmethod
    def format_specs_for_speech(cls, category: str, specs: Dict[str, str]) -> str:
        """
        Formats extracted specifications into natural spoken English without
        category-specific branches.
        """
        if not specs:
            return ""

        unit_clean_re = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:in\.?|inch(?:es)?)\b", re.I)

        def _fmt_dim_val(raw_val: str) -> str:
            return unit_clean_re.sub(r"\1-inch", raw_val)

        formatted_parts: List[str] = []
        seen_norms: set = set()
        for k, v in list(specs.items())[:3]:
            val = str(v).strip()
            if not val or re.fullmatch(r"\d+(?:\.\d+)?", val):
                continue
            key_clean = str(k).strip()
            key_low = key_clean.lower()
            val_fmt = _fmt_dim_val(val)
            if key_low in {"seat height", "seat-to-floor height"} and "seat height" not in val_fmt.lower():
                part = f"{val_fmt} seat height"
            elif key_low in {"back height", "backrest height"} and "back" not in val_fmt.lower():
                part = f"{val_fmt} back height"
            elif key_low in {"item width", "width", "overall width"} and "width" not in val_fmt.lower():
                part = f"{val_fmt} width"
            elif key_low in {"item height", "height", "overall height"} and "height" not in val_fmt.lower():
                part = f"{val_fmt} height"
            elif key_low in {"item length", "length"} and "length" not in val_fmt.lower():
                part = f"{val_fmt} length"
            elif key_low in {"item depth", "seat depth", "depth"} and "depth" not in val_fmt.lower():
                part = f"{val_fmt} depth"
            elif key_low in {"finish", "wood finish", "wood tone"} and "finish" not in val_fmt.lower():
                part = f"{val_fmt} finish"
            elif key_clean.startswith("spec_") or any(
                u in val_fmt.lower()
                for u in ("ram", "ssd", "hdd", "storage", "gb", "tb", "oz", "ml", "lb", "kg", "hz", "inch", "mp", "pack", "uhd", "qhd", "fhd", "1080p", "4k")
            ):
                if key_low in {"ram", "ram size", "memory", "total ram"} and "ram" not in val_fmt.lower():
                    part = f"{val_fmt} RAM"
                elif key_low in {"ssd capacity"} and "ssd" not in val_fmt.lower():
                    part = f"{val_fmt} SSD"
                elif key_low in {"hard drive capacity", "hdd capacity"} and "hdd" not in val_fmt.lower():
                    part = f"{val_fmt} HDD"
                elif key_low in {"storage capacity", "storage"} and not any(
                    s in val_fmt.lower() for s in ("storage", "rom", "ssd", "hdd")
                ):
                    part = f"{val_fmt} storage"
                else:
                    part = val_fmt
            else:
                part = val_fmt

            part_norm = cls._normalize_compact(part)
            if part_norm and part_norm not in seen_norms:
                seen_norms.add(part_norm)
                formatted_parts.append(part)

        if not formatted_parts:
            return ""
        return f", featuring {', '.join(formatted_parts)}"
