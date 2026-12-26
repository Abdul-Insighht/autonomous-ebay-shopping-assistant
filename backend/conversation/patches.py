"""Preserve unmentioned fields while migrating legacy extraction to typed patches."""
from copy import deepcopy
import re

from backend.conversation.normalization import (
    CONTEXTUAL_ROLE_FIELDS,
    INTERNAL_SYSTEM_FIELDS,
    PRICE_ALL_FIELDS,
    PRICE_MAX_FIELDS,
    PRICE_MIN_FIELDS,
    is_non_aspect_constraint_key,
    normalize_field_key,
    parse_numeric_bound,
    resolve_taxonomy_aspect_name,
)
from backend.domain.contracts import RequirementPatch
from backend.storage.shopping_state import StateConflict, SEARCH_FIELDS


def _clear_unresolved_for_field(result, field_norm: str) -> None:
    unresolved = result.get("explicit_unresolved_constraints")
    if not isinstance(unresolved, list) or not unresolved:
        return
    kept = [u for u in unresolved if normalize_field_key(u.get("field", "")) != field_norm]
    if kept:
        result["explicit_unresolved_constraints"] = kept
    else:
        result.pop("explicit_unresolved_constraints", None)


def _sync_filter_ast_bound(result, bound_key: str, val: float, source_text: str | None = None) -> None:
    """Update a single price bound in filter_ast without disturbing the opposite bound."""
    if not isinstance(result.get("filter_ast"), dict):
        return
    from backend.filters.filter_ast import (
        ComparisonOperator,
        FilterAST,
        LogicalOperator,
        _simplify_group,
        ast_from_dict,
        ast_to_dict,
        condition,
        remove_attribute_from_ast,
    )

    base_ast = ast_from_dict(result["filter_ast"])
    pruned = remove_attribute_from_ast(base_ast, bound_key)
    op = ComparisonOperator.GTE if bound_key == "price_min" else ComparisonOperator.LTE
    new_node = condition(
        "price",
        op,
        val,
        unit=result.get("currency"),
        strength="hard",
        origin="explicit",
        source_text=source_text,
    )
    if pruned is None or pruned.root is None:
        new_root = new_node
    else:
        new_root = _simplify_group(LogicalOperator.AND, [pruned.root, new_node]) or new_node
    if new_root == base_ast.root:
        return
    updated = FilterAST(root=new_root, description=base_ast.description)
    result["filter_ast"] = ast_to_dict(updated)


def _sync_filter_ast_aspect(result, attr_name: str, values, is_in: bool = False, source_text: str | None = None) -> None:
    """Update an aspect equality/alternative condition in filter_ast when present."""
    if not isinstance(result.get("filter_ast"), dict):
        return
    from backend.filters.filter_ast import (
        ComparisonOperator,
        FilterAST,
        LogicalOperator,
        _simplify_group,
        ast_from_dict,
        ast_to_dict,
        condition,
        remove_attribute_from_ast,
    )

    base_ast = ast_from_dict(result["filter_ast"])
    pruned = remove_attribute_from_ast(base_ast, attr_name)
    if is_in and isinstance(values, list) and len(values) > 1:
        new_node = condition(
            attr_name, ComparisonOperator.IN, list(values),
            strength="hard", origin="explicit", source_text=source_text,
        )
    else:
        scalar_val = values[0] if isinstance(values, list) and len(values) == 1 else values
        new_node = condition(
            attr_name, ComparisonOperator.EQ, scalar_val,
            strength="hard", origin="explicit", source_text=source_text,
        )
    if pruned is None or pruned.root is None:
        new_root = new_node
    else:
        new_root = _simplify_group(LogicalOperator.AND, [pruned.root, new_node]) or new_node
    if new_root == base_ast.root:
        return
    updated = FilterAST(root=new_root, description=base_ast.description)
    result["filter_ast"] = ast_to_dict(updated)


def remove_field(state, field):
    """Remove a filter from both legacy projections and typed predicates."""
    result = deepcopy(state)
    fn = normalize_field_key(field)
    key = re.sub(r"[\s_-]", "", field.casefold())
    is_min_removal = fn in PRICE_MIN_FIELDS
    is_max_removal = fn in PRICE_MAX_FIELDS
    ast_attr = field
    if fn in {"price", "budget"}:
        for name in ("price_min", "price_max", "price_preference"):
            result.pop(name, None)
        keys = {"price", "budget", "pricemin", "pricemax", "budgetmin", "budgetmax", "minprice", "maxprice"}
        ast_attr = "price"
    elif is_min_removal:
        result.pop("price_min", None)
        keys = {"price", "budget", "pricemin", "budgetmin", "minprice"}
        ast_attr = "price_min"
    elif is_max_removal:
        result.pop("price_max", None)
        keys = {"price", "budget", "pricemax", "budgetmax", "maxprice"}
        ast_attr = "price_max"
    elif key in {"condition", "conditions"}:
        result.pop("conditions", None)
        keys = {"condition", "conditions"}
    else:
        keys = {key}
        if fn in CONTEXTUAL_ROLE_FIELDS:
            result.pop(fn, None)
            if fn == "use_case":
                result.pop("intended_use", None)
            elif fn == "intended_use":
                result.pop("use_case", None)
        # A short user-facing name may refer to a longer discovered aspect
        # (for example RAM -> RAM Size). Resolve only a unique word prefix;
        # ambiguous names must not silently remove an unrelated constraint.
        observed = {re.sub(r"[\s_-]", "", name.casefold()): name
                    for name in (list((result.get("aspect_filters") or {}).keys()) +
                                 [r.get("field", "") for r in result.get("requirements", [])]) if name}
        candidates = {normalized for normalized, name in observed.items()
                      if name.casefold().split()[0] == field.casefold()}
        if len(candidates - {key}) == 1:
            keys.update(candidates)
    for name in ("aspect_filters", "raw_aspects"):
        aspects = result.get(name)
        if isinstance(aspects, dict):
            result[name] = {k: v for k, v in aspects.items()
                            if re.sub(r"[\s_-]", "", k.casefold()) not in keys}
    updated_reqs = []
    for r in result.get("requirements", []):
        predicate_key = re.sub(r"[\s_-]", "", r.get("field", "").casefold())
        if predicate_key not in keys:
            updated_reqs.append(r)
            continue
        op = r.get("operator")
        if is_min_removal:
            if op in {"gt", "gte", "eq"}:
                continue
            if op == "between" and isinstance(r.get("value"), (list, tuple)) and len(r["value"]) == 2:
                rewritten = deepcopy(r)
                rewritten["operator"] = "lte"
                rewritten["value"] = r["value"][1]
                updated_reqs.append(rewritten)
                continue
            updated_reqs.append(r)
            continue
        if is_max_removal:
            if op in {"lt", "lte", "eq"}:
                continue
            if op == "between" and isinstance(r.get("value"), (list, tuple)) and len(r["value"]) == 2:
                rewritten = deepcopy(r)
                rewritten["operator"] = "gte"
                rewritten["value"] = r["value"][0]
                updated_reqs.append(rewritten)
                continue
            updated_reqs.append(r)
            continue
    result["requirements"] = updated_reqs
    _clear_unresolved_for_field(result, fn)
    if isinstance(result.get("filter_ast"), dict):
        from backend.filters.filter_ast import ast_from_dict, ast_to_dict, remove_attribute_from_ast

        updated_ast = remove_attribute_from_ast(ast_from_dict(result["filter_ast"]), ast_attr)
        if updated_ast is not None:
            result["filter_ast"] = ast_to_dict(updated_ast)
        else:
            result.pop("filter_ast", None)
    return result


def clear_filters(state):
    """Clear discovery constraints while retaining the product and conversation."""
    result = deepcopy(state)
    retained = {"search_query", "query", "canonical_product_text", "product_category",
                "category_id", "explicit_category_id", "marketplace", "locale", "currency", "destination"}
    for field in SEARCH_FIELDS:
        if field not in retained:
            result.pop(field, None)
    result.pop("raw_aspects", None)
    result.pop("filter_ast", None)
    result["aspect_filters"] = {}
    result["requirements"] = []
    return result


def _extract_invalid_raw(raw):
    if isinstance(raw, list) and len(raw) == 1:
        return raw[0]
    return raw


def _append_unresolved(result, entry: dict) -> None:
    unresolved = result.setdefault("explicit_unresolved_constraints", [])
    unresolved.append(entry)


def merge_extracted(base, extracted):
    result = deepcopy(base)
    contract = extracted.get("requested_intent")
    mentioned = {re.sub(r"[\s_-]", "", str(r.get("field", "")).casefold())
                 for r in (contract or {}).get("requirements", [])}
    active_cat_id = extracted.get("category_id") or result.get("category_id")
    explicit_top_pmax = extracted.get("price_max")
    explicit_top_pmin = extracted.get("price_min")
    incoming_has_reqs = bool(extracted.get("requirements"))
    incoming_has_ast = isinstance(extracted.get("filter_ast"), dict)

    for field, value in extracted.items():
        if field in {"search_query", "query", "source", "parser_candidates", "resolved_filters", "requested_intent"}:
            continue
        if value is None:
            continue
        if field == "explicit_unresolved_constraints":
            for item in (value or []):
                _append_unresolved(result, deepcopy(item))
            continue
        if field in {"price_max", "price_min"}:
            try:
                num_val = parse_numeric_bound(value)
                result[field] = value if isinstance(value, (int, float)) and not isinstance(value, bool) else num_val
                _clear_unresolved_for_field(result, field)
            except ValueError as exc:
                result[field] = deepcopy(value)
                _append_unresolved(result, {
                    "field": field,
                    "value": deepcopy(value),
                    "strength": "hard",
                    "origin": "explicit",
                    "reason": str(exc),
                })
            continue
        if field == "requirements":
            # A new predicate replaces only the same dimension and strength.
            # A storage change must not erase RAM, or a qualified size.
            def dimension(r):
                return (re.sub(r"[\s_-]", "", r["field"].casefold()),
                        r.get("qualifier"), r.get("system"), r.get("strength", "hard"))
            changed = {dimension(r) for r in value}
            result[field] = [r for r in result.get(field, []) if dimension(r) not in changed] + deepcopy(value)
            continue
        key = re.sub(r"[\s_-]", "", field.casefold())
        explicit = contract is None or key in mentioned
        original = (contract or {}).get("original_query", "")
        field_in_source = key in re.sub(r"[^\w]", "", original.casefold()) if original else False
        if isinstance(value, bool) and not explicit and not (value is True and field_in_source):
            continue
        if value in ([], {}) and (not explicit or result.get(field)):
            continue
        if field in {"aspect_filters", "raw_aspects"}:
            merged_asp = result.setdefault(field, {})
            clean_aspect_dict = {}
            for ak, av in (value or {}).items():
                ak_norm = normalize_field_key(ak)
                if ak_norm in PRICE_ALL_FIELDS:
                    is_min = ak_norm in PRICE_MIN_FIELDS
                    bound_key = "price_min" if is_min else "price_max"
                    explicit_top = explicit_top_pmin if is_min else explicit_top_pmax
                    try:
                        parsed_bound = parse_numeric_bound(av)
                    except ValueError as exc:
                        raw_bad = _extract_invalid_raw(av)
                        result[bound_key] = deepcopy(raw_bad)
                        result.setdefault("requirements", []).append({
                            "field": "price",
                            "operator": "gte" if is_min else "lte",
                            "value": deepcopy(raw_bad),
                            "strength": "hard",
                            "origin": "explicit",
                            "source_text": str(ak),
                        })
                        _append_unresolved(result, {
                            "field": ak,
                            "value": deepcopy(av),
                            "strength": "hard",
                            "origin": "explicit",
                            "reason": str(exc),
                        })
                        continue
                    if explicit_top is not None:
                        try:
                            top_parsed = parse_numeric_bound(explicit_top)
                            if top_parsed != parsed_bound:
                                _append_unresolved(result, {
                                    "field": bound_key,
                                    "value": [top_parsed, parsed_bound],
                                    "strength": "hard",
                                    "origin": "explicit",
                                    "reason": f"Conflicting bounds for {bound_key}: {top_parsed} vs {parsed_bound}",
                                })
                                continue
                        except ValueError:
                            continue
                    if not incoming_has_reqs and result.get("requirements"):
                        # Keep inherited typed price bound synchronized when legacy dict updates a bound.
                        op_targets = {"gt", "gte", "eq"} if is_min else {"lt", "lte", "eq"}
                        kept_reqs = []
                        for req_item in result["requirements"]:
                            r_key = normalize_field_key(req_item.get("field", ""))
                            if r_key in PRICE_ALL_FIELDS and req_item.get("operator") in op_targets:
                                continue
                            kept_reqs.append(req_item)
                        result["requirements"] = kept_reqs
                    result[bound_key] = parsed_bound
                    _clear_unresolved_for_field(result, bound_key)
                    if not incoming_has_ast and isinstance(result.get("filter_ast"), dict):
                        _sync_filter_ast_bound(result, bound_key, parsed_bound)
                    continue
                if is_non_aspect_constraint_key(
                    ak, origin="explicit", strength="hard", category_id=active_cat_id
                ):
                    if ak_norm in CONTEXTUAL_ROLE_FIELDS and extracted.get(ak_norm) is None:
                        result[ak_norm] = deepcopy(av[0] if isinstance(av, list) and len(av) == 1 else av)
                    continue
                tax_name = resolve_taxonomy_aspect_name(ak, category_id=active_cat_id)
                clean_aspect_dict[tax_name or ak] = av
            # Prevent RAM replies (e.g. "16 GB RAM") from polluting Storage/SSD aspects, and vice versa
            orig_low = original.lower() if original else ""
            if orig_low:
                mentions_ram = bool(re.search(r"\b(?:ram|memory)\b", orig_low))
                mentions_storage = bool(re.search(r"\b(?:ssd|hdd|hard\s+drive|storage|nvme)\b", orig_low))
                if mentions_ram and not mentions_storage and "RAM Size" in clean_aspect_dict:
                    for st_key in ("Storage Capacity", "SSD Capacity", "Hard Drive Capacity"):
                        clean_aspect_dict.pop(st_key, None)
                elif mentions_storage and not mentions_ram:
                    clean_aspect_dict.pop("RAM Size", None)
            new_brand = clean_aspect_dict.get("Brand")
            old_brand = merged_asp.get("Brand")
            merged_asp.update(deepcopy(clean_aspect_dict))
            if new_brand:
                result["brand"] = deepcopy(new_brand[0] if isinstance(new_brand, list) and len(new_brand) == 1 else new_brand)
                new_b_str = new_brand[0] if isinstance(new_brand, list) else str(new_brand)
                old_b_str = (old_brand[0] if isinstance(old_brand, list) else str(old_brand)) if old_brand else ""
                if old_b_str and old_b_str.lower() != new_b_str.lower():
                    for q_field in ("search_query", "product_category", "canonical_product_text"):
                        if result.get(q_field) and re.search(r"\b" + re.escape(old_b_str) + r"\b", str(result[q_field]), re.I):
                            result[q_field] = re.sub(r"\b" + re.escape(old_b_str) + r"\b", new_b_str, str(result[q_field]), flags=re.I)
        elif field == "category_id" and result.get("category_id") and "categoryid" not in mentioned:
            continue
        elif field == "filter_ast":
            if isinstance(value, dict) and isinstance(result.get("filter_ast"), dict):
                from backend.filters.filter_ast import ast_from_dict, ast_to_dict, merge_filter_asts

                merged_ast = merge_filter_asts(
                    ast_from_dict(result["filter_ast"]),
                    ast_from_dict(value),
                )
                result["filter_ast"] = ast_to_dict(merged_ast) if merged_ast is not None else None
            else:
                result["filter_ast"] = deepcopy(value)
        else:
            result[field] = deepcopy(value)
    if isinstance(result.get("price_min"), (int, float)) and isinstance(result.get("price_max"), (int, float)):
        if float(result["price_min"]) > float(result["price_max"]):
            _append_unresolved(result, {
                "field": "price",
                "value": [result["price_min"], result["price_max"]],
                "strength": "hard",
                "origin": "explicit",
                "reason": f"Conflicting mandatory price bounds: {result['price_min']} > {result['price_max']}",
            })
    if not result.get("search_query"):
        result["search_query"] = extracted.get("search_query", "")
    if result.get("search_query"):
        from backend.filters.declarative_engine import DeclarativeFilterEngine
        cleaned_sq = DeclarativeFilterEngine.clean_product_query(result["search_query"])
        if cleaned_sq:
            result["search_query"] = cleaned_sq
    if contract is not None and result.get("aspect_filters") and result.get("category_id"):
        from backend.filters.runtime_policy import canonical_aspects
        result["aspect_filters"] = canonical_aspects(result["aspect_filters"], result.get("category_id"))
    # Preserve inherited predicates instead of retaining a contract describing
    # only the last utterance and presenting it as the complete search request.
    result.pop("requested_intent", None)
    result.pop("parser_candidates", None)
    result["raw_aspects"] = deepcopy(result.get("aspect_filters") or {})
    return result


def apply_patch(state, patch: RequirementPatch):
    if patch.changes and patch.expected_state_version not in (state.get("state_version", 1), 1):
        raise StateConflict("Requirement patch refers to a stale state version")
    result = deepcopy(state)
    protected = {"intent_id", "session_id", "user_id", "device_id", "state_version", "query_version",
                 "items", "candidates", "screen_items", "display_batch_id", "selected_item_id"}
    for change in patch.changes:
        if change.operation == "UNCHANGED":
            continue
        if change.field in protected or change.field.startswith("_"):
            raise ValueError("A requirement patch cannot change identity or execution state")
        field_norm = normalize_field_key(change.field)
        active_cat_id = result.get("category_id")

        if change.operation == "REMOVE":
            if field_norm != "preference_states":
                result = remove_field(result, change.field)
            if change.field in SEARCH_FIELDS:
                result.pop(change.field, None)
            if field_norm in PRICE_MAX_FIELDS:
                result.pop("price_max", None)
            elif field_norm in PRICE_MIN_FIELDS:
                result.pop("price_min", None)
            elif field_norm in CONTEXTUAL_ROLE_FIELDS:
                result.pop(field_norm, None)
            if isinstance(result.get("aspect_filters"), dict):
                result["aspect_filters"].pop(change.field, None)
            continue

        if field_norm in PRICE_MIN_FIELDS:
            bound_key = "price_min"
            is_price_bound = True
        elif field_norm in PRICE_MAX_FIELDS or field_norm == "price":
            bound_key = "price_max"
            is_price_bound = True
        else:
            bound_key = None
            is_price_bound = False

        if change.operation == "SET" and field_norm != "preference_states":
            # The new value supersedes the old typed and projected constraint.
            prev_ast_dict = deepcopy(result.get("filter_ast")) if isinstance(result.get("filter_ast"), dict) else None
            rm_key = bound_key if is_price_bound else change.field
            result = remove_field(result, rm_key)
        else:
            prev_ast_dict = None

        def _restore_idempotent_expr_id() -> None:
            if (
                prev_ast_dict is not None
                and isinstance(result.get("filter_ast"), dict)
                and result["filter_ast"].get("root") == prev_ast_dict.get("root")
                and prev_ast_dict.get("expression_id")
            ):
                result["filter_ast"]["expression_id"] = prev_ast_dict["expression_id"]

        if is_price_bound and bound_key is not None:
            try:
                parsed_num = parse_numeric_bound(change.value)
            except ValueError as exc:
                result[bound_key] = deepcopy(change.value)
                result.setdefault("requirements", []).append({
                    "field": "price",
                    "operator": "gte" if bound_key == "price_min" else "lte",
                    "value": deepcopy(change.value),
                    "strength": "hard",
                    "origin": "explicit",
                    "source_text": change.source_text or str(change.field),
                })
                _append_unresolved(result, {
                    "field": change.field,
                    "value": deepcopy(change.value),
                    "strength": "hard",
                    "origin": "explicit",
                    "source_text": change.source_text,
                    "reason": str(exc),
                })
                continue
            preserved_val = (
                change.value
                if isinstance(change.value, (int, float)) and not isinstance(change.value, bool)
                else parsed_num
            )
            result[bound_key] = preserved_val
            _clear_unresolved_for_field(result, field_norm)
            _clear_unresolved_for_field(result, bound_key)
            _sync_filter_ast_bound(result, bound_key, parsed_num, source_text=change.source_text)
            _restore_idempotent_expr_id()
            continue

        tax_name = resolve_taxonomy_aspect_name(change.field, category_id=active_cat_id)
        non_aspect = is_non_aspect_constraint_key(
            change.field, origin="explicit", strength="hard", category_id=active_cat_id
        )
        if change.field in SEARCH_FIELDS or (non_aspect and tax_name is None):
            target = result
            target_key = change.field if change.field in SEARCH_FIELDS else field_norm
            is_aspect_target = False
        else:
            target = result.setdefault("aspect_filters", {})
            target_key = tax_name or change.field
            is_aspect_target = True

        if change.operation == "ADD_ALTERNATIVE":
            values = target.get(target_key, [])
            values = values if isinstance(values, list) else [values]
            alternatives = change.value if isinstance(change.value, list) else [change.value]
            updated_vals = values + [v for v in alternatives if v not in values]
            target[target_key] = updated_vals
            if is_aspect_target:
                _sync_filter_ast_aspect(result, target_key, updated_vals, is_in=True, source_text=change.source_text)
        else:
            target[target_key] = deepcopy(change.value)
            if is_aspect_target:
                _sync_filter_ast_aspect(result, target_key, target[target_key], is_in=False, source_text=change.source_text)
            _restore_idempotent_expr_id()
        _clear_unresolved_for_field(result, field_norm)

    if isinstance(result.get("price_min"), (int, float)) and isinstance(result.get("price_max"), (int, float)):
        if float(result["price_min"]) > float(result["price_max"]):
            _append_unresolved(result, {
                "field": "price",
                "value": [result["price_min"], result["price_max"]],
                "strength": "hard",
                "origin": "explicit",
                "reason": f"Conflicting mandatory price bounds: {result['price_min']} > {result['price_max']}",
            })
    return result
