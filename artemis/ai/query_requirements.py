"""User-language requirements, separate from unvalidated eBay parser suggestions.

This module extracts intent only. It performs no category discovery, API calls,
native control mapping, or filter resolution.
"""
import json
import re
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class RequirementDraft(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    id: str | None = None
    requirement_id: str | None = None
    field: str = Field(min_length=1)
    operator: Literal["eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "between"] = "eq"
    value: str | int | float | bool | list[str | int | float]
    unit: str | None = None
    source_text: str = Field(min_length=1)
    semantic_role: str | None = None
    origin: str | None = None
    strength: str | None = None


_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
_OPERATORS = {"under": "lt", "below": "lt", "less than": "lt", "over": "gt", "above": "gt",
              "more than": "gt", "at most": "lte", "maximum": "lte", "max": "lte",
              "up to": "lte", "at least": "gte", "minimum": "gte", "min": "gte"}
_FIELDS = {"ram size": "ram", "ram_size": "ram", "total ram": "ram",
           "ssd capacity": "storage", "storage capacity": "storage", "ssd": "storage",
           "hdd": "storage", "hard drive capacity": "storage", "conditions": "condition",
           "item location": "location", "item_location": "location", "colour": "color",
           "us shoe size": "size", "shoe size": "size", "shoe_size": "size",
           "eu shoe size": "size", "eur size": "size", "eur shoe size": "size",
           "eu size": "size", "euro size": "size", "euro shoe size": "size",
           "uk shoe size": "size", "uk size": "size",
           "au shoe size": "size", "au size": "size"}


def _literal(value, source):
    """Find user text, allowing spacing differences in units, never fuzzy substitution."""
    parts = re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+|[^\w\s]", str(value), re.UNICODE)
    if not parts:
        return None
    pattern = r"\s*".join(re.escape(part) for part in parts)
    return re.search(r"(?<!\w)" + pattern + r"(?!\w)", source, flags=re.I)


def attach_request_contract(parsed: dict, original_query: str, drafts=None) -> dict:
    """Attach source-grounded intent while preserving the existing legacy interface.

    Legacy fields remain compatibility suggestions for the existing pipeline.
    Neither those fields nor the new candidates are marked catalog-validated.
    """
    result = dict(parsed)
    result.pop("requested_requirements", None)
    requirements = []
    issues = []
    seen = set()
    primitive_fields = set()

    def add(field, operator, value, match, unit=None, qualifier=None, source="deterministic",
            requirement_id=None, semantic_role=None, origin="explicit", strength="hard"):
        field = _FIELDS.get(field.casefold(), field.casefold().replace(" ", "_"))
        key = (field, operator, json.dumps(value, sort_keys=True), unit, qualifier)
        if key in seen:
            return
        seen.add(key)
        req_id = requirement_id or ("requirement-" + str(len(requirements) + 1))
        role = semantic_role or ("functional" if field == "functional_requirement" else "attribute")
        requirements.append({
            "id": req_id,
            "requirement_id": req_id,
            "field": field,
            "operator": operator,
            "value": value,
            "unit": unit,
            "qualifier": qualifier,
            "semantic_role": role,
            "origin": origin,
            "strength": strength,
            "source_text": original_query[match.start():match.end()],
            "source_span": {"start": match.start(), "end": match.end()},
            "extraction_source": source,
            "resolution_status": "PENDING",
        })

    # Quantities are independent of category IDs and allowed eBay values.
    quantity_ranges = []
    range_pattern = re.compile(r"\b(?:between|from)\s*(" + _NUMBER + r")\s*(GB|TB|MB)?\s*"
                               r"(?:and|to|-)\s*(" + _NUMBER + r")\s*(GB|TB|MB)\s*"
                               r"(RAM|SSD|HDD|storage|ROM|memory|NVMe)\b", re.I)
    for match in range_pattern.finditer(original_query):
        quantity_ranges.append((match.start(), match.end()))
        kind = match[5].casefold()
        field = kind if kind in {"ram", "memory"} else "storage"
        primitive_fields.add(field)
        if match[2] and match[2].upper() != match[4].upper():
            issues.append({"field": field, "reason": "Mixed-unit range retained in unparsed_fragments"})
            continue
        add(field, "between", [float(match[1].replace(",", "")), float(match[3].replace(",", ""))],
            match, match[4].upper(), kind if kind in {"ssd", "hdd", "nvme", "rom"} else None)
    quantity = re.compile(r"\b(?:(at least|at most|minimum|maximum|up to|under|over|exclude|without|not|no)\s+)?"
                          r"(" + _NUMBER + r")\s*(GB|TB|MB)\s*(RAM|SSD|HDD|storage|ROM|memory|NVMe)\b", re.I)
    for match in quantity.finditer(original_query):
        if any(start <= match.start() < end for start, end in quantity_ranges):
            continue
        kind = match[4].casefold()
        field = kind if kind in {"ram", "memory"} else "storage"
        qualifier = kind if kind in {"ssd", "hdd", "nvme", "rom"} else None
        amount = float(match[2].replace(",", ""))
        prefix = (match[1] or "").lower()
        operator = "neq" if prefix in {"exclude", "without", "not", "no"} else _OPERATORS.get(prefix, "eq")
        add(field, operator,
            int(amount) if amount.is_integer() else amount, match, match[3].upper(), qualifier)
        primitive_fields.add(field)

    # Key-value label-first quantities (e.g. {SSD:24GB, RAM:16} or RAM: 16GB)
    kv_quantity = re.compile(r"\b(RAM|SSD|HDD|storage|ROM|memory|NVMe)\s*[:=]\s*(" + _NUMBER + r")\s*(GB|TB|MB)?\b", re.I)
    for match in kv_quantity.finditer(original_query):
        if any(start <= match.start() < end for start, end in quantity_ranges):
            continue
        kind = match[1].casefold()
        field = kind if kind in {"ram", "memory"} else "storage"
        if field in primitive_fields:
            continue
        qualifier = kind if kind in {"ssd", "hdd", "nvme", "rom"} else None
        amount = float(match[2].replace(",", ""))
        unit = (match[3] or "GB").upper()
        add(field, "eq", int(amount) if amount.is_integer() else amount, match, unit, qualifier)
        primitive_fields.add(field)

    # Screen size minimums ("more than 17 inch", "at least 15.6 inch") must stay
    # inequalities in the typed requirement stream instead of being projected to an
    # exact equality filter. Bare sizes ("14 inch") keep the legacy equality path.
    screen_min_q = re.finditer(
        r"\b(?:(at least|minimum|min|over|above|more\s+than|greater\s+than|no\s+less\s+than|or\s+more)\s+)?"
        r"(" + _NUMBER + r")\s*(?:inch|inches|\"|in)\b",
        original_query, re.I,
    )
    for match in screen_min_q:
        prefix = (match[1] or "").strip().lower()
        operator = _OPERATORS.get(prefix, "eq") if prefix else None
        if operator not in {"gt", "gte"}:
            continue
        add("Screen Size", operator, float(match[2].replace(",", "")), match, "inch")

    def _infer_currency(sym_str: Optional[str]) -> str:
        s = str(sym_str or "").strip().lower()
        if "€" in s or "eur" in s:
            return "EUR"
        if "£" in s or "gbp" in s:
            return "GBP"
        if "cad" in s or "ca$" in s:
            return "CAD"
        if "aud" in s or "a$" in s:
            return "AUD"
        return str((parsed or {}).get("currency") or "USD").upper()

    price_range = re.search(r"\b(?:between|from)\s*(\$|€|£|(?:USD|EUR|GBP|CAD|AUD)\s*)?(" + _NUMBER + r")\s*"
                            r"(?:and|to)\s*(\$|€|£|(?:USD|EUR|GBP|CAD|AUD)\s*)?(" + _NUMBER + r")\s*(dollars?|bucks?|euros?|pounds?|\$|€|£|usd|eur|gbp|cad|aud)?(?![\d.,])(?!\s*(?:GB|TB|MB|stars?|rating)\b)",
                            original_query, re.I)
    if price_range and (price_range[1] or price_range[3] or price_range[5]):
        curr = _infer_currency(price_range[1] or price_range[3] or price_range[5])
        add("price", "between", [float(price_range[2].replace(",", "")),
                                 float(price_range[4].replace(",", ""))], price_range, curr)
        primitive_fields.add("price")
    else:
        price_pattern = re.compile(r"\b(" + "|".join(_OPERATORS) + r")\s*"
                                   r"(\$|€|£|(?:USD|EUR|GBP|CAD|AUD)\s*)?(" + _NUMBER + r")\s*(dollars?|bucks?|euros?|pounds?|\$|€|£|usd|eur|gbp|cad|aud)?(?![\d.,])"
                                   r"(?!\s*(?:GB|TB|MB|MP|mm|cm|in|inch|inches|ft|kg|g|lb|lbs|oz|w|v|a|hz|ghz|stars?|rating|reviews?|years?)\b)", re.I)
        for match in price_pattern.finditer(original_query):
            curr = _infer_currency(match[2] or match[4])
            add("price", _OPERATORS[match[1].casefold()], float(match[3].replace(",", "")), match, curr)
            primitive_fields.add("price")

    # Preserve condition wording. "Excellent condition" is not automatically a
    # refurbishment grade; category-aware mapping belongs to the next stage.
    condition_pattern = re.compile(
        r"\b(?:(exclude|without|no|not|non)[\s-]+)?"
        r"(certified[\s-]+refurbished|seller[\s-]+refurbished|"
        r"(?:excellent|very good|good)(?:\s*-\s*|\s+)(?:refurbished|condition)|"
        r"refurbished|refurb|like[\s-]+new|open[\s-]+box|pre[\s-]+owned|for parts(?: or not working)?|"
        r"\d+(?:\.\d+)?\s*(?:by|/|out\s+of)\s*10(?:\s+condition)?|"
        r"(?:brand\s+)?new(?:\s+condition)?|used(?:\s+condition)?)\b", re.I)
    allowed, excluded = [], []
    condition_matches = []
    for match in condition_pattern.finditer(original_query):
        # A product/brand name is not a condition requirement.
        brand_values = (parsed.get("aspect_filters") or {}).get("Brand", [])
        brand_values = [brand_values] if isinstance(brand_values, str) else brand_values
        if any((bm := _literal(brand, original_query)) and bm.start() <= match.start() and
               bm.end() >= match.end() for brand in brand_values):
            continue
        if re.match(r"\s+(?:for|to)\b", original_query[match.end():], re.I) and match[2].lower() == "used":
            continue
        negative = bool(match[1])
        if not negative and condition_matches:
            previous, previous_negative = condition_matches[-1]
            connector = original_query[previous.end():match.start()]
            negative = previous_negative and bool(re.fullmatch(r"\s*(?:,\s*)?(?:and|or)?\s*", connector, re.I))
        value = re.sub(r"\s+condition$", "", match[2], flags=re.I).casefold()
        (excluded if negative else allowed).append(value)
        condition_matches.append((match, negative))
    for values, operator in ((allowed, "in"), (excluded, "not_in")):
        if values:
            relevant = [m for m, negative in condition_matches if negative == (operator == "not_in")]
            span = re.compile(re.escape(original_query[relevant[0].start():relevant[-1].end()])).search(
                original_query, relevant[0].start())
            add("condition", operator, list(dict.fromkeys(values)), span)
            primitive_fields.add("condition")

    # New categories may introduce arbitrary requirements. Accept model extraction
    # only with a verbatim user quote and a value actually supported by that quote.
    if drafts is not None and not isinstance(drafts, list):
        issues.append({"reason": "requested_requirements must be a list"})
        drafts = []
    for draft in drafts or []:
        try:
            item = RequirementDraft.model_validate(draft)
        except ValidationError:
            issues.append({"reason": "Invalid requirement schema"})
            continue
        match = re.search(re.escape(item.source_text), original_query, re.I)
        field = _FIELDS.get(item.field.casefold(), item.field.casefold().replace(" ", "_"))
        if field in primitive_fields:
            continue  # User-grounded deterministic quantities/conditions take priority.
        values = item.value if isinstance(item.value, list) else [item.value]
        grounded = bool(match)
        for value in values:
            if isinstance(value, bool):
                negative = bool(re.search(r"\b(?:no|not|without|exclude|disable|off)\b", item.source_text, re.I))
                grounded = grounded and bool(_literal(item.field.replace("_", " "), item.source_text)) and value != negative
            else:
                literal = str(value) + (" " + item.unit if item.unit else "")
                grounded = grounded and bool(_literal(literal, item.source_text) or
                                             (item.unit and _literal(f"{item.unit} {value}", item.source_text)) or
                                             _literal(str(value), item.source_text))
        negated = bool(re.match(r"\s*(?:no|not|without|exclude)\b", item.source_text, re.I))
        if negated and item.operator not in {"neq", "not_in"} and not isinstance(item.value, bool):
            grounded = False
        if not grounded:
            issues.append({"field": field, "reason": "Requirement not supported by quoted user text"})
            continue
        add(
            field, item.operator, item.value, match, item.unit,
            source="model_grounded",
            requirement_id=item.requirement_id or item.id,
            semantic_role=item.semantic_role or ("functional" if field == "functional_requirement" else "attribute"),
            origin=item.origin or "explicit",
            strength=item.strength or "hard"
        )

    # Relative clause extraction: "that are <requirement> [in/for <context>]"
    rel_match = re.search(r"\b(?:that|which)\s+(?:are|is)\s+([a-zA-Z0-9\s\-]{3,40}?)(?=(?:\s+(?:under|below|above|over|between|budget|price|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?))\b|[,.;!?]|$))", original_query, re.I)
    if rel_match:
        rel_body = rel_match.group(1).strip()
        span_start = rel_match.start()
        span_end = rel_match.end()
        if not any(r.get("source_span", {}).get("start", -1) <= span_start and r.get("source_span", {}).get("end", -1) >= span_end for r in requirements):
            m_env_r = re.search(r"\b(?:in|during|for)\s+(?:the\s+)?(winter|summer|spring|fall|autumn|(?:extreme(?:ly)?\s+)?(?:cold|hot|warm|freezing|wet|dry|rainy|snowy)(?:\s+weather|\s+conditions)?|rain|snow|cold|heat)\b", rel_body, re.I)
            if m_env_r:
                env_val = m_env_r.group(1).strip().lower()
                func_val = (rel_body[:m_env_r.start()] + " " + rel_body[m_env_r.end():]).strip()
                if func_val and not any(r.get("field") == "functional_requirement" for r in requirements):
                    add("functional_requirement", "eq", func_val, rel_match, source="deterministic", semantic_role="functional", strength="hard")
                if not any(r.get("field") == "environmental_context" for r in requirements):
                    add("environmental_context", "eq", env_val, rel_match, source="deterministic", semantic_role="environmental", strength="hard")
            else:
                if not any(r.get("field") == "functional_requirement" for r in requirements):
                    add("functional_requirement", "eq", rel_body, rel_match, source="deterministic", semantic_role="functional", strength="hard")

    # Environmental context extraction: "in/during <season/weather/climate>"
    env_in_match = re.search(r"\b(?:in|during)\s+(?:the\s+)?(winter|summer|spring|fall|autumn|(?:extreme(?:ly)?\s+)?(?:cold|hot|warm|freezing|wet|dry|rainy|snowy)(?:\s+weather|\s+conditions)?|rain|snow|cold|heat)\b", original_query, re.I)
    if env_in_match:
        span_start = env_in_match.start()
        span_end = env_in_match.end()
        if not any(r.get("source_span", {}).get("start", -1) <= span_start and r.get("source_span", {}).get("end", -1) >= span_end for r in requirements):
            add("environmental_context", "eq", env_in_match.group(1).strip().lower(), env_in_match, source="deterministic", semantic_role="environmental", strength="hard")

    # Comfort & suitability extraction
    comf_match = re.search(r"\b(comfortable|comfy)\b", original_query, re.I)
    if comf_match and not any(r.get("field") == "functional_requirement" and "comfort" in str(r.get("value", "")).lower() for r in requirements):
        span_start = comf_match.start()
        span_end = comf_match.end()
        if not any(r.get("source_span", {}).get("start", -1) <= span_start and r.get("source_span", {}).get("end", -1) >= span_end for r in requirements):
            add("functional_requirement", "eq", comf_match.group(1).strip().lower(), comf_match, source="deterministic", semantic_role="functional", strength="hard")

    # Deterministic functional requirement / use-case extraction:
    # Capture buyer-stated essential functional protective purpose (e.g. "for Sun Safe", "for welding", "for diving")
    # vs general intended use-case context (e.g. "for office", "for running", "for college", "for travel")
    NON_FUNCTIONAL_FOR_TERMS = {
        "men", "mens", "women", "womens", "kids", "boys", "girls", "toddlers", "babies", "adults", "children",
        "him", "her", "me", "us", "them", "sale", "parts", "repair", "free", "gift", "christmas",
        "holidays", "birthday", "dollar", "dollars", "bucks", "usd"
    }
    PROTECTIVE_OR_SAFETY_INDICATORS = {
        "sun", "safety", "safe", "protect", "protection", "uv", "waterproof", "water resistant",
        "diving", "welding", "fireproof", "flame", "ballistic", "sterile", "protective"
    }
    for_match = re.search(r"\bfor\s+([a-zA-Z0-9\s\-]{3,40}?)(?=(?:\s+(?:under|below|above|over|between|with|in|from)\b|[,.;!?]|$))", original_query, re.I)
    if for_match:
        fn_clause = for_match.group(1).strip()
        fn_words = [w.lower() for w in fn_clause.split() if w]
        if fn_words and not any(w in NON_FUNCTIONAL_FOR_TERMS for w in fn_words):
            span_start = for_match.start()
            span_end = for_match.end()
            if not any(r.get("source_span", {}).get("start", -1) <= span_start and
                       r.get("source_span", {}).get("end", -1) >= span_end for r in requirements):
                is_hard_safety = any(ind in fn_clause.lower() for ind in PROTECTIVE_OR_SAFETY_INDICATORS)
                if is_hard_safety:
                    if not any(r.get("field") == "functional_requirement" for r in requirements):
                        add(
                            "functional_requirement", "eq", fn_clause, for_match,
                            source="deterministic",
                            requirement_id=f"requirement-{len(requirements) + 1}",
                            semantic_role="functional",
                            origin="explicit",
                            strength="hard"
                        )
                else:
                    if not any(r.get("field") == "use_case" for r in requirements):
                        add(
                            "use_case", "eq", fn_clause, for_match,
                            source="deterministic",
                            requirement_id=f"requirement-{len(requirements) + 1}",
                            semantic_role="use_case",
                            origin="explicit",
                            strength="soft"
                        )
                        result["use_case"] = fn_clause

    # Existing parser outputs can supply other grounded attributes without claiming
    # their inferred eBay labels exist. Inferred brands absent from the query stay candidates.
    for field, values in (parsed.get("aspect_filters") or {}).items():
        semantic = _FIELDS.get(field.casefold(), field.casefold().replace(" ", "_"))
        if semantic in primitive_fields or any(r["field"] == semantic for r in requirements):
            continue
        for value in values if isinstance(values, list) else [values]:
            match = _literal(value, original_query)
            covered = match and any(r["source_span"]["start"] <= match.start() and
                                    r["source_span"]["end"] >= match.end() for r in requirements)
            if match and not covered:
                negative = re.search(r"\b(?:not|no|exclude|without)\s*$", original_query[:match.start()], re.I)
                evidence = re.compile(re.escape(original_query[negative.start():match.end()])).search(
                    original_query, negative.start()) if negative else match
                add(semantic, "neq" if negative else "eq", value, evidence, source="legacy_grounded")
    # Item Location & Delivery Location intent grounding
    item_loc = parsed.get("item_location") or parsed.get("location")
    if item_loc:
        loc_val = item_loc.get("country_name", "") if isinstance(item_loc, dict) else str(item_loc)
        match = _literal(loc_val, original_query) if loc_val else None
        if not match and loc_val:
            match = re.search(r"\b" + re.escape(loc_val) + r"\b", original_query, re.I)
        if match and not any(r["source_span"]["start"] <= match.start() and r["source_span"]["end"] >= match.end() for r in requirements):
            add("item_location", "eq", loc_val, match, source="legacy_grounded")

    deliv_loc = parsed.get("delivery_location")
    if deliv_loc:
        deliv_val = deliv_loc.get("country_name", "") if isinstance(deliv_loc, dict) else str(deliv_loc)
        match = _literal(deliv_val, original_query) if deliv_val else None
        if not match and deliv_val:
            match = re.search(r"\b" + re.escape(deliv_val) + r"\b", original_query, re.I)
        if match and not any(r["source_span"]["start"] <= match.start() and r["source_span"]["end"] >= match.end() for r in requirements):
            add("delivery_location", "eq", deliv_val, match, source="legacy_grounded")

    identity = parsed.get("search_query") or ""
    identity_match = _literal(identity, original_query)
    if not identity_match:
        models = (parsed.get("aspect_filters") or {}).get("Model", [])
        models = [models] if isinstance(models, str) else models
        model_matches = [match for model in models if (match := _literal(model, original_query))]
        identity_match = max(model_matches, key=lambda m: m.end()-m.start(), default=None)
    if not identity_match:
        # Retain the leading user-written product phrase when legacy keyword
        # cleanup made its suggestion non-contiguous with the original request.
        prefix = re.match(r"\s*(?:(?:please|find|show|me|search|for|get|want|a|an|the)\b\s*)*", original_query, re.I)
        start = prefix.end()
        boundary = re.search(
            r"\b(?:that\s+(?:are|is|have|has|include|includes|offer|offers)?|which\s+(?:are|is|have|has)?|"
            r"where|with|without|including|excluding|eligible\s+for|available\s+(?:with|on|in)?|"
            r"under|below|above|over|between|in|from|featuring|having|offering|sold|completed|charity|benefits?\s+of\s+charity)\b",
            original_query[start:],
            re.I
        )
        end = start + boundary.start() if boundary else len(original_query)
        phrase = original_query[start:end].strip()
        if phrase:
            identity_match = re.compile(re.escape(phrase)).search(original_query, start)
    if identity_match:
        # Preserve a user-written brand lost by legacy keyword cleanup (e.g. a
        # brand beginning with "New"). Do not add brands absent from the request.
        brands = (parsed.get("aspect_filters") or {}).get("Brand", [])
        for brand in [brands] if isinstance(brands, str) else brands:
            brand_match = _literal(brand, original_query)
            if brand_match and brand_match.start() < identity_match.start() <= brand_match.end()+1:
                segment = original_query[brand_match.start():max(brand_match.end(), identity_match.end())]
                identity_match = re.compile(re.escape(segment)).search(original_query, brand_match.start())
    if identity_match:
        # In particular, legacy "cameras between" must not make "between" part
        # of the identity when it belongs to a source-grounded price range.
        cutoff = min((r["source_span"]["start"] for r in requirements
                      if r["field"] == "price" and identity_match.start() < r["source_span"]["start"] < identity_match.end()),
                     default=identity_match.end())
        phrase = original_query[identity_match.start():cutoff].strip()
        identity_match = re.compile(re.escape(phrase)).search(original_query, identity_match.start()) if phrase else None
    if identity_match:
        rel_cutoff = re.search(
            r"\b(?:that\s+(?:are|is|have|has|include|includes|offer|offers)?|which\s+(?:are|is|have|has)?|"
            r"where|with|without|including|excluding|eligible\s+for|available\s+(?:with|on|in)?|"
            r"under|below|above|over|between|featuring|having|offering|sold|completed|charity|benefits?\s+of\s+charity)\b",
            original_query[identity_match.start():identity_match.end()],
            re.I
        )
        if rel_cutoff and rel_cutoff.start() > 0:
            rel_phrase = original_query[identity_match.start():identity_match.start() + rel_cutoff.start()].strip()
            if rel_phrase:
                identity_match = re.compile(re.escape(rel_phrase)).search(original_query, identity_match.start())

    # Retain unsupported language explicitly rather than silently dropping an
    # unfamiliar category's requirement when the model is unavailable.
    covered = [r["source_span"] for r in requirements]
    if identity_match:
        covered.append({"start": identity_match.start(), "end": identity_match.end()})
    remaining = list(original_query)
    # Possessive suffixes left after a grounded brand are grammar, not an
    # additional filter (Levi's / men's).
    for possessive in re.finditer(r"(?<=[\w])[\u2019']s\b", original_query, re.I):
        if any(span["start"] < possessive.start() <= span["end"] for span in covered):
            remaining[possessive.start():possessive.end()] = "\0" * (possessive.end()-possessive.start())
    for span in covered:
        remaining[span["start"]:span["end"]] = "\0" * (span["end"]-span["start"])
    noise = {"please", "find", "show", "me", "search", "get", "want", "buy", "purchase", "need", "a", "an", "the", "with",
             "and", "or", "in", "for", "from", "to", "shipping", "deliver", "delivery", "condition"}
    unparsed = []
    for gap in re.finditer(r"[^\0]+", "".join(remaining)):
        tokens = [t for t in re.finditer(r"\b\w+\b", gap[0]) if t[0].casefold() not in noise]
        if tokens:
            start, end = gap.start()+tokens[0].start(), gap.start()+tokens[-1].end()
            unparsed.append({"source_text": original_query[start:end], "source_span": {"start": start, "end": end},
                             "reason": "Requirement language not structurally extracted", "resolution_status": "PENDING"})
    has_hard_func = any(
        (r.get("semantic_role") == "functional" or r.get("field") == "functional_requirement")
        and r.get("strength", "hard") == "hard"
        for r in requirements
    )
    result["requirements"] = requirements
    result["requested_intent"] = {
        "schema_version": 1, "scope": "current_utterance", "original_query": original_query,
        "product_identity": {"text": identity_match[0], "source_span": {"start": identity_match.start(),
                             "end": identity_match.end()}} if identity_match else None,
        "requirements": requirements, "extraction_issues": issues,
        "unparsed_fragments": unparsed,
        "explicit_functional_purpose": has_hard_func,
        "extraction_coverage": "NOT_VERIFIED", "resolution_status": "PENDING",
        "legacy_output_role": "UNVALIDATED_COMPATIBILITY_PROJECTION",
    }
    result["explicit_functional_purpose"] = has_hard_func
    result["parser_candidates"] = {
        "category_id": parsed.get("category_id"), "category_name": parsed.get("category_name"),
        "product_query": identity, "aspect_filters": deepcopy(parsed.get("aspect_filters") or {}),
        "conditions": deepcopy(parsed.get("conditions") or []), "item_location": parsed.get("item_location"),
        "standard_filters": deepcopy({k: v for k, v in parsed.items() if k not in {
            "search_query", "category_id", "category_name", "aspect_filters", "conditions", "item_location",
            "source", "requested_intent", "parser_candidates", "resolved_filters", "requested_requirements"}}),
        "source": parsed.get("source"), "validation_status": "UNVALIDATED",
    }
    brands_raw = (parsed.get("aspect_filters") or {}).get("Brand") or parsed.get("brand")
    brand_val = (brands_raw[0] if isinstance(brands_raw, list) and brands_raw else brands_raw) if brands_raw else None
    models_raw = (parsed.get("aspect_filters") or {}).get("Model") or parsed.get("model")
    model_val = (models_raw[0] if isinstance(models_raw, list) and models_raw else models_raw) if models_raw else None
    conds_raw = parsed.get("conditions")
    cond_val = (conds_raw[0] if isinstance(conds_raw, list) and conds_raw else conds_raw) if conds_raw else None
    use_case_val = parsed.get("use_case") or parsed.get("usage_context")
    if not use_case_val:
        for r in requirements:
            if r.get("semantic_role") == "functional" or r.get("field") == "functional_requirement":
                use_case_val = str(r.get("value") or "").strip()
                result["use_case"] = use_case_val
                break
    if not use_case_val:
        uc_m = re.search(
            r"\bfor\s+(programming(?:\s+and\s+machine\s+learning)?|machine\s+learning|office(?:\s+work)?|"
            r"gaming|daily\s+running(?:\s+and\s+walking)?|running|walking|hiking|camping|everyday(?:\s+use|\s+tasks)?|"
            r"college|university|video\s+editing|graphic\s+design)\b",
            original_query, re.I
        )
        if uc_m:
            use_case_val = uc_m.group(1).strip()
            result["use_case"] = use_case_val
    result["universal_schema"] = {
        "product_query": identity,
        "brand": brand_val,
        "model": model_val,
        "budget": {
            "min": parsed.get("price_min"),
            "max": parsed.get("price_max"),
            "currency": parsed.get("currency", "USD"),
        },
        "hard_constraints": [
            {
                "requirement": r["source_text"],
                "field": r["field"],
                "operator": r["operator"],
                "normalized_value": r["value"],
                "unit": r.get("unit"),
            }
            for r in requirements
            if r["field"] not in {"price", "condition"}
        ],
        "soft_preferences": (
            [{"preference": parsed["quality_preference"]}] if parsed.get("quality_preference") else []
        ),
        "use_case": use_case_val,
        "condition": cond_val,
        "unresolved_requirements": [u["source_text"] for u in unparsed],
    }
    result["resolved_filters"] = {}
    return result
