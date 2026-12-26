"""Ground semantic output in the utterance before it reaches policy or parsing."""
from decimal import Decimal, InvalidOperation
import math
import re
from typing import Any
from backend.domain.contracts import Operation, TurnInterpretation

PRICE_MAX_FIELDS = frozenset({"budget", "budget_max", "price_max", "max_price"})
PRICE_MIN_FIELDS = frozenset({"budget_min", "price_min", "min_price"})
PRICE_ALL_FIELDS = PRICE_MAX_FIELDS | PRICE_MIN_FIELDS | frozenset({"price"})
INTERNAL_SYSTEM_FIELDS = frozenset({
    "preference_states",
    "product",
    "product_category",
    "product_subtype",
    "canonical_product_text",
    "search_query",
    "query",
})
CONTEXTUAL_ROLE_FIELDS = frozenset({
    "use_case",
    "usage_context",
    "intended_use",
    "purpose",
    "placement",
    "portability",
})


def normalize_field_key(field: str) -> str:
    """Canonical snake_case representation for requirement/constraint field names."""
    return re.sub(r"[\s_-]+", "_", str(field or "").strip().casefold())


def parse_numeric_bound(raw: Any) -> float:
    """Parse and validate a single non-negative finite numeric bound."""
    val = raw
    if isinstance(val, (list, tuple)):
        if len(val) != 1:
            raise ValueError(f"Expected single numeric bound, got {raw!r}")
        val = val[0]
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Invalid numeric bound: {raw!r}")
    if isinstance(val, str):
        s = val.strip()
        if not s:
            raise ValueError("Empty numeric bound")
        val = s
    num = float(val)
    if not math.isfinite(num) or num < 0:
        raise ValueError(f"Numeric bound out of range: {raw!r}")
    return num


def resolve_taxonomy_aspect_name(
    field: str,
    *,
    category_id: str | None = None,
    taxonomy_aspects: Any = None,
) -> str | None:
    """Return authoritative taxonomy aspect name if ``field`` matches an active category attribute."""
    compact = re.sub(r"[\s_-]+", "", str(field or "").casefold())
    if not compact:
        return None
    names: list[str] = []
    if taxonomy_aspects is not None:
        if isinstance(taxonomy_aspects, dict):
            names = [str(k) for k in taxonomy_aspects.keys() if k]
        else:
            for item in taxonomy_aspects:
                if isinstance(item, dict) and item.get("localizedAspectName"):
                    names.append(str(item["localizedAspectName"]))
                elif isinstance(item, str) and item.strip():
                    names.append(item.strip())
    elif category_id and str(category_id).strip():
        try:
            from backend.ebay.aspect_discovery import AspectDiscovery
            names = AspectDiscovery.get_aspect_names_sync(str(category_id).strip())
        except Exception:
            names = []
    if not names:
        return None
    for name in names:
        if re.sub(r"[\s_-]+", "", name.casefold()) == compact:
            return name
    field_tokens = {t for t in normalize_field_key(field).split("_") if t}
    if field_tokens:
        for name in names:
            aspect_tokens = set(re.findall(r"[a-z0-9]+", name.casefold()))
            if field_tokens <= aspect_tokens:
                return name
    return None


def is_non_aspect_constraint_key(
    field: str,
    *,
    origin: str = "explicit",
    strength: str = "hard",
    category_id: str | None = None,
    taxonomy_aspects: Any = None,
) -> bool:
    """Distinguish internal/price/unverified-context keys from marketplace taxonomy attributes.

    A valid user-requested attribute whose name resembles a contextual field (e.g.
    ``Placement``) is NOT suppressed when authoritative taxonomy evidence confirms it
    is an official category aspect and provenance is explicit/hard.
    """
    fn = normalize_field_key(field)
    if fn in PRICE_ALL_FIELDS or fn in INTERNAL_SYSTEM_FIELDS:
        return True
    if fn in CONTEXTUAL_ROLE_FIELDS:
        if (
            origin == "explicit"
            and strength == "hard"
            and resolve_taxonomy_aspect_name(
                field, category_id=category_id, taxonomy_aspects=taxonomy_aspects
            )
            is not None
        ):
            return False
        return True
    return False


def normalize_interpretation(query, interpretation, state):
    """Reject invented source spans and stale patches, preserving uncertainty."""
    def grounded(text, span=None):
        if not text or text not in query:
            return False
        return span is None or (span.end <= len(query) and query[span.start:span.end] == text)

    valid = all(grounded(a.source_text) for a in interpretation.requested_actions)
    valid = valid and all(c.operation == "UNCHANGED" or grounded(c.source_text)
                          for c in interpretation.patch.changes)
    def operand_grounded(source_text, value, source_span=None):
        if not grounded(source_text, source_span):
            return False
        numbers = {Decimal(n.replace(",", "")) for n in re.findall(r"(?<!\w)\d[\d,]*(?:\.\d+)?", source_text)}
        values = value if isinstance(value, (list, tuple)) else [value]
        for value in values:
            if isinstance(value, bool):
                continue
            try:
                number = Decimal(str(value))
            except InvalidOperation:
                # Model-proposed categorical values must be present in the
                # cited words. Semantic equivalence needs an evidence-backed
                # adapter; it cannot be assumed at this trust boundary.
                val_clean = value.strip()
                val_pat = r"\s*".join(re.escape(w) for w in val_clean.split())
                val_pat = re.sub(r"(?<=\d)(?=[a-zA-Z])|(?<=[a-zA-Z])(?=\d)", r"\\s*", val_pat)
                if not isinstance(value, str) or not val_clean or not re.search(
                    r"(?<!\w)" + val_pat + r"(?!\w)",
                    source_text, re.IGNORECASE,
                ):
                    return False
                continue
            if not number.is_finite() or number not in numbers:
                return False
        return True

    valid = valid and all(operand_grounded(r.source_text, r.value, r.source_span)
                          for r in interpretation.requirements)
    valid = valid and all(
        c.operation not in {"SET", "ADD_ALTERNATIVE"} or
        operand_grounded(c.source_text, c.value)
        for c in interpretation.patch.changes
    )
    product = interpretation.product
    if product:
        valid = valid and grounded(product.text, product.source_span)
    elif interpretation.source == "semantic" and interpretation.product_text:
        # The model may refer to the existing identity, but cannot introduce a
        # new identity through the legacy product_text field without grounding.
        known = (state.get("product_category"), state.get("search_query"))
        valid = valid and (grounded(interpretation.product_text) or
                           interpretation.product_text in known or
                           any(w in query.lower() for w in interpretation.product_text.lower().split() if len(w) > 2))
    if interpretation.patch.changes and interpretation.topic_relation != "new" and interpretation.operation != Operation.ANSWER_SLOT:
        valid = valid and interpretation.patch.expected_state_version in (state.get("state_version", 1), 1)
    if not valid:
        return TurnInterpretation(operation=Operation.CLARIFY, source="unavailable",
                                  clarification="Please restate the product or requirement you want to change.")
    updates = {}
    if product:
        # Canonical identity replaces keyword stripping and category regexes.
        updates["product_text"] = product.text
    return interpretation.model_copy(update=updates)


def extracted_requirements(
    interpretation,
    *,
    category_id: str | None = None,
    taxonomy_aspects: Any = None,
):
    """Lossless typed predicates plus a conservative legacy equality projection.

    Unsupported operators stay in requirements; they never become an equality
    filter accidentally. The predicate evaluator owns their final verdict.
    """
    product = interpretation.product_text or ""
    if product:
        from backend.filters.declarative_engine import DeclarativeFilterEngine
        cleaned = DeclarativeFilterEngine.clean_product_query(product, original_query=product)
        if cleaned:
            product = cleaned
    effective_cat_id = category_id or getattr(getattr(interpretation, "product", None), "category_id", None)
    normalized_reqs = []
    for r in interpretation.requirements:
        dumped = r.model_dump(mode="json")
        fn = normalize_field_key(dumped.get("field", ""))
        op = dumped.get("operator")
        if fn in PRICE_MAX_FIELDS and op in {"lte", "lt", "eq"}:
            dumped["field"] = "price"
            if op == "eq":
                dumped["operator"] = "lte"
        elif fn in PRICE_MIN_FIELDS and op in {"gte", "gt", "eq"}:
            dumped["field"] = "price"
            if op == "eq":
                dumped["operator"] = "gte"
        normalized_reqs.append(dumped)

    result = {
        "search_query": product,
        "query": product,
        "canonical_product_text": product,
        "aspect_filters": {},
        "requirements": normalized_reqs,
    }
    unresolved: list[dict[str, Any]] = []

    def _record_unresolved(req, reason: str) -> None:
        unresolved.append({
            "requirement_id": req.requirement_id,
            "field": req.field,
            "operator": req.operator,
            "value": req.value,
            "unit": req.unit,
            "strength": req.strength,
            "origin": req.origin,
            "source_text": req.source_text,
            "reason": reason,
        })

    for requirement in interpretation.requirements:
        field, op, value = requirement.field, requirement.operator, requirement.value
        field_norm = normalize_field_key(field)

        if requirement.strength != "hard":
            if field_norm in CONTEXTUAL_ROLE_FIELDS and value is not None:
                result.setdefault(field_norm, value[0] if isinstance(value, list) and len(value) == 1 else value)
            continue

        if value is None or value == "":
            _record_unresolved(requirement, "Missing value for mandatory requirement")
            continue

        if field_norm in PRICE_ALL_FIELDS and not requirement.system and not requirement.qualifier:
            if field_norm == "price" and op in {"lte", "lt", "gte", "gt", "eq", "between"}:
                if op == "between":
                    if not isinstance(value, (list, tuple)) or len(value) != 2:
                        _record_unresolved(requirement, "Invalid numeric range for price")
                        continue
                    try:
                        lo = parse_numeric_bound(value[0])
                        hi = parse_numeric_bound(value[1])
                    except ValueError as exc:
                        _record_unresolved(requirement, str(exc))
                        result["price_min"], result["price_max"] = value[0], value[1]
                        continue
                    if lo > hi:
                        _record_unresolved(requirement, f"Inverted price range: {lo} > {hi}")
                    result["price_min"], result["price_max"] = lo, hi
                else:
                    try:
                        bound_val = parse_numeric_bound(value)
                    except ValueError as exc:
                        _record_unresolved(requirement, str(exc))
                        if op in {"lte", "lt", "eq"}:
                            result["price_max"] = value
                        if op in {"gte", "gt", "eq"}:
                            result["price_min"] = value
                        continue
                    if op in {"gte", "gt", "eq"}:
                        prev_min = result.get("price_min")
                        result["price_min"] = max(prev_min, bound_val) if isinstance(prev_min, (int, float)) else bound_val
                    if op in {"lte", "lt", "eq"}:
                        prev_max = result.get("price_max")
                        result["price_max"] = min(prev_max, bound_val) if isinstance(prev_max, (int, float)) else bound_val
                if requirement.unit:
                    result["currency"] = requirement.unit
            elif field_norm in PRICE_MAX_FIELDS and op in {"lte", "lt", "eq"}:
                try:
                    bound_val = parse_numeric_bound(value)
                except ValueError as exc:
                    _record_unresolved(requirement, str(exc))
                    result["price_max"] = value
                    continue
                prev_max = result.get("price_max")
                result["price_max"] = min(prev_max, bound_val) if isinstance(prev_max, (int, float)) else bound_val
                if requirement.unit:
                    result["currency"] = requirement.unit
            elif field_norm in PRICE_MIN_FIELDS and op in {"gte", "gt", "eq"}:
                try:
                    bound_val = parse_numeric_bound(value)
                except ValueError as exc:
                    _record_unresolved(requirement, str(exc))
                    result["price_min"] = value
                    continue
                prev_min = result.get("price_min")
                result["price_min"] = max(prev_min, bound_val) if isinstance(prev_min, (int, float)) else bound_val
                if requirement.unit:
                    result["currency"] = requirement.unit
            else:
                _record_unresolved(requirement, f"Unsupported operator '{op}' for price field '{field}'")
            continue

        if is_non_aspect_constraint_key(
            field,
            origin=requirement.origin,
            strength=requirement.strength,
            category_id=effective_cat_id,
            taxonomy_aspects=taxonomy_aspects,
        ):
            result[field_norm] = value[0] if isinstance(value, list) and len(value) == 1 else value
            continue

        if field_norm == "condition" and op in {"eq", "in"}:
            result["conditions"] = value if isinstance(value, list) else [value]
        elif op in {"eq", "in"} and not requirement.system and not requirement.qualifier:
            tax_name = resolve_taxonomy_aspect_name(
                field, category_id=effective_cat_id, taxonomy_aspects=taxonomy_aspects
            )
            aspect_key = tax_name or field
            values = value if isinstance(value, list) else [value]
            result["aspect_filters"][aspect_key] = [
                f"{v} {requirement.unit}" if requirement.unit else str(v) for v in values
            ]

    if isinstance(result.get("price_min"), (int, float)) and isinstance(result.get("price_max"), (int, float)):
        if result["price_min"] > result["price_max"]:
            unresolved.append({
                "field": "price",
                "operator": "between",
                "value": [result["price_min"], result["price_max"]],
                "strength": "hard",
                "origin": "explicit",
                "reason": f"Conflicting mandatory price bounds: {result['price_min']} > {result['price_max']}",
            })

    if unresolved:
        result["explicit_unresolved_constraints"] = unresolved
    return result
