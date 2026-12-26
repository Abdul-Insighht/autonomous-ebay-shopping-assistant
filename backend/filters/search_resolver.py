"""Resolve search candidates against live metadata, independently of native UI."""
import inspect
import re
from copy import deepcopy

from backend.ebay.live_discovery import LiveDiscovery


def normalized(value):
    return re.sub(r"[\s_\-]+", "", str(value).casefold())


def concept(field):
    key = normalized(field)
    return {"ramsize": "ram", "totalram": "ram", "ssdcapacity": "storage", "ssd": "storage",
            "storagecapacity": "storage", "harddrivecapacity": "storage", "hdd": "storage",
            "conditions": "condition", "itemlocation": "location", "colour": "color",
            "usshoesize": "size", "shoesize": "size", "shoe_size": "size",
            "eursize": "size", "eurshoesize": "size", "eushoesize": "size", "eusize": "size",
            "eurosize": "size", "euroshoesize": "size", "ukshoesize": "size", "uksize": "size", "aushoesize": "size", "ausize": "size",
            "apparelsize": "size", "clothingsize": "size", "dresssize": "size", "shirtsize": "size",
            "ringsize": "size", "framesize": "size", "wheelsize": "size", "bedsize": "size",
            "helmetsize": "size", "itemsize": "size", "size": "size",
            "bottomssizemens": "waist", "waistsize": "waist", "waist_size": "waist", "waist": "waist",
            "pantsize": "waist", "screensize": "screensize", "screen_size": "screensize", "displaysize": "screensize",
            "resolution": "resolution", "maximumresolution": "resolution", "maxresolution": "resolution",
            "screenresolution": "resolution", "returns": "returns", "returnsaccepted": "returns",
            "operatingsystem": "os", "carrier": "network",
            "wattage": "power", "power": "power", "maximumpower": "power", "maximumwattage": "power",
            "efficiencyrating": "efficiency", "80plus": "efficiency", "80pluscertification": "efficiency",
            "scale": "scale", "itemscale": "scale",
            "piececount": "piececount", "pieces": "piececount", "numberofpieces": "piececount",
            "itemdiameter": "diameter", "diameter": "diameter",
            "setincludes": "setincludes", "steamer": "setincludes",
            "timeperiodmanufactured": "timeperiod", "timeperiod": "timeperiod",
            "year": "year", "yearofmanufacture": "year", "yearmanufactured": "year",
            "refreshrate": "refreshrate", "displaytechnology": "displaytechnology",
            "paneltype": "panel", "displaytype": "panel",
            "graphicsprocessingtype": "gpu", "graphicscard": "gpu", "graphics": "gpu",
            "processor": "cpu", "processortype": "cpu",
            "placementonvehicle": "position",
            "contrastratio": "contrastratio", "energystar": "energystar",
            "drivetype": "drivetype", "channels": "channels", "numberofchannels": "channels", "woofersize": "driversize", "driversize": "driversize", "speakersize": "driversize", "woofer": "driversize", "numberofkeys": "numberofkeys", "keys": "numberofkeys", "keyaction": "action", "action": "action",
            "fragrancename": "scent", "scent": "scent", "aroma": "scent", "perfumename": "scent",
            "volume": "volume", "fluidounces": "volume", "floz": "volume", "bottlesize": "volume", "netweight": "volume",
            "numberinpack": "pack", "packsize": "pack", "count": "pack", "numberofitems": "pack", "quantity": "pack",
            "formulation": "form", "itemform": "form", "form": "form",
            "flavor": "flavor", "flavour": "flavor", "taste": "flavor",
            "wirelesstechnology": "connectivity", "connectivity": "connectivity"}.get(key, key)


def name_matches(requirement, name):
    field = concept(requirement["field"])
    target = normalized(name)
    if field == "storage":
        qualifier = requirement.get("qualifier") or ("ssd" if "ssd" in normalized(requirement["field"]) else
                                                     "hdd" if normalized(requirement["field"]) in {"hdd", "harddrivecapacity"} else None)
        if qualifier == "ssd":
            return target in {"ssdcapacity", "solidstatedrivecapacity"}
        if qualifier == "hdd":
            return target in {"harddrivecapacity", "hddcapacity"}
        if qualifier:
            # A generic SSD field does not establish a specific interface.
            return target == normalized(requirement["field"])
        return target in {"storagecapacity", "ssdcapacity", "harddrivecapacity"}
    if field == "ram":
        return target in {"ram", "ramsize", "totalram"}
    if field == "size":
        if target == normalized(requirement["field"]):
            return True
        req_norm = normalized(requirement["field"])
        if req_norm in {"size", "itemsize"} and "size" in target:
            return True
        return False
    if field == "power":
        return target in {"maximumpower", "maximumwattage", "power", "wattage"}
    if field == "efficiency":
        return target in {"efficiencyrating", "80pluscertification", "80plus", "efficiency"}
    if field == "scale":
        return target in {"scale", "itemscale"}
    if field == "piececount":
        return target in {"piececount", "numberofpieces", "pieces"}
    if field == "diameter":
        return target in {"itemdiameter", "diameter"}
    if field == "setincludes":
        return target in {"setincludes", "includes", "features"}
    if field == "timeperiod":
        return target in {"timeperiodmanufactured", "timeperiod", "yearmanufactured", "year"}
    if field == "year":
        return target in {"yearofmanufacture", "yearmanufactured", "year"}
    if field == "driversize":
        return target == normalized(requirement["field"])
    if field == "numberofkeys":
        return target in {"numberofkeys", "keys"}
    if field == "action":
        return target in {"action", "keyaction"}
    if field == "scent":
        return target in {"scent", "fragrancename", "fragrance", "perfumename", "aroma"}
    if field == "volume":
        return target in {"volume", "fluidounces", "floz", "bottlesize", "capacity", "size"}
    if field == "pack":
        return target in {"numberinpack", "packsize", "count", "numberofitems", "quantity", "pieces", "piececount"}
    if field == "form":
        return target in {"formulation", "itemform", "form", "type"}
    if field == "flavor":
        return target in {"flavor", "flavour", "taste"}
    if field == "connectivity":
        return target in {"connectivity", "wirelesstechnology", "wireless"}
    if concept(name) == field:
        return True
    try:
        from backend.ebay.aspect_discovery import AspectDiscovery
        cat_id = str(requirement.get("category_id") or "").strip()
        if cat_id:
            canon = AspectDiscovery.resolve_canonical_aspect_name_sync(cat_id, requirement.get("field", ""))
            if canon and normalized(canon) == target:
                return True
    except Exception:
        pass
    return False


def _requirements(constraints, taxonomy_aspects=None):
    intent = constraints.get("requested_intent")
    requirements = deepcopy((intent or {}).get("requirements") or [])
    typed = deepcopy(constraints.get("requirements") or [])
    for requirement in typed:
        if "members" not in requirement:
            requirement["id"] = requirement.get("requirement_id")
            requirements.append(requirement)
    def represented(field, values):
        # Suppress only a genuine legacy projection of a hard equality. A
        # range, exclusion, soft preference, or different value is separate.
        def value_key(value):
            return re.sub(r"\s+", "", str(value)).casefold()

        wanted = {value_key(value) for value in values}
        for requirement in requirements:
            if (normalized(requirement.get("field", "")) != normalized(field) or
                    requirement.get("strength", "hard") != "hard" or
                    requirement.get("operator", "eq") not in {"eq", "in"} or
                    requirement.get("qualifier") or requirement.get("system")):
                continue
            value = requirement.get("value")
            operands = value if isinstance(value, list) else [value]
            unit = requirement.get("unit")
            projected = {value_key(f"{v} {unit}" if unit else v) for v in operands}
            if projected == wanted:
                return True
        return False
    candidates = constraints.get("parser_candidates") or {}
    # A follow-up contract covers only its own utterance; retain inherited
    # candidate aspects for validation, rather than pretending it is the full request.
    inherited = bool(intent) and constraints.get("aspect_filters", {}) != candidates.get("aspect_filters", {})
    ignored = []
    from backend.conversation.normalization import is_non_aspect_constraint_key
    active_cat_id = constraints.get("explicit_category_id") or constraints.get("category_id")
    tax_aspects = taxonomy_aspects if taxonomy_aspects is not None else (
        (constraints.get("category_taxonomy") or {}).get("aspects")
        if isinstance(constraints.get("category_taxonomy"), dict)
        else None
    )
    for name, values in (constraints.get("aspect_filters") or {}).items():
        if is_non_aspect_constraint_key(
            name,
            origin="explicit",
            strength="hard",
            category_id=active_cat_id,
            taxonomy_aspects=tax_aspects,
        ):
            continue
        values = values if isinstance(values, list) else [values]
        if not values:
            continue
        if represented(name, values):
            continue
        requirements.append({"id": "candidate-"+name, "field": name, "operator": "in" if len(values)>1 else "eq",
                             "value": values if len(values)>1 else values[0], "source": "LEGACY_CANDIDATE"})
    conditions = constraints.get("conditions") or []
    conditions = conditions if isinstance(conditions, list) else [conditions]
    if conditions and not represented("condition", conditions):
        requirements.append({"id": "candidate-condition", "field": "condition", "operator": "in",
                             "value": conditions, "source": "LEGACY_CANDIDATE"})
    return requirements, ignored, inherited


def sanitize_product_query(text: str) -> str:
    """Canonical query sanitizer driven by Universal Declarative Filter Engine."""
    if not text:
        return ""
    from backend.filters.declarative_engine import DeclarativeFilterEngine
    return DeclarativeFilterEngine.clean_product_query(str(text))


class SearchResolver:
    @classmethod
    async def resolve(cls, constraints, token, marketplace, locale=None):
        raw_query = constraints.get("search_query") or constraints.get("query", "")
        canonical = constraints.get("canonical_product_text")
        query = str(canonical).strip() if canonical else sanitize_product_query(raw_query)
        intent = constraints.get("requested_intent") or {}
        candidates = constraints.get("parser_candidates") or {}
        raw_identity = (intent.get("product_identity") or {}).get("text")
        identity = sanitize_product_query(raw_identity) if raw_identity else None
        attribute_only = any(normalized(identity) == normalized(value) for r in intent.get("requirements", [])
                             if concept(r["field"]) not in {"model", "brand"}
                             for value in (r["value"] if isinstance(r["value"], list) else [r["value"]])) if identity else False
        if not query and identity and not attribute_only:
            query = identity
        query = query if canonical else sanitize_product_query(query)
        # Only a user/application-authorized selection is explicit for
        # discovery. A parser, active_state, or provisional cat:* ID must not
        # be treated as an official explicit eBay category.
        raw_explicit_cat = constraints.get("explicit_category_id")
        explicit_cat = (
            str(raw_explicit_cat).strip()
            if raw_explicit_cat is not None and str(raw_explicit_cat).strip().isdigit()
            else None
        )
        intent = constraints.get("requested_intent") or {}
        requirements = constraints.get("requirements") or intent.get("requirements") or []
        raw_user_msg = constraints.get("original_user_message") or constraints.get("query") or raw_query
        intent_context = {
            "query": raw_user_msg,
            "product_identity": (intent.get("product_identity") or {}).get("text") or raw_identity,
            "subtype": constraints.get("product_subtype") or constraints.get("subtype"),
            "intended_use": constraints.get("intended_use") or constraints.get("purpose") or constraints.get("use_case"),
            "requirements": requirements,
        }
        discover_sig = inspect.signature(LiveDiscovery.discover)
        if "intent_context" in discover_sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in discover_sig.parameters.values()
        ):
            metadata = await LiveDiscovery.discover(
                query, token, marketplace, locale, explicit_category=explicit_cat, intent_context=intent_context
            )
        else:
            metadata = await LiveDiscovery.discover(query, token, marketplace, locale, explicit_category=explicit_cat)
        suggested_category = metadata.get("category")
        # Suggested or ambiguous categories are useful context but not proof that
        # every matching listing belongs there. Do not restrict Browse to them.
        category = (
            suggested_category
            if suggested_category
            and suggested_category.get("selection_status") not in {"SUGGESTED", "AMBIGUOUS"}
            and str(suggested_category.get("id") or "").isdigit()
            else None
        )
        definitions = {a["localizedAspectName"]: a for a in metadata.get("aspects", []) if a.get("localizedAspectName")}
        candidate_search_query = query
        fn_req = next((r for r in requirements if isinstance(r, dict) and (r.get("semantic_role") == "functional" or r.get("field") == "functional_requirement")), None)
        if fn_req:
            fn_val = str(fn_req.get("value") or "").strip()
            if fn_val and fn_val.lower() not in candidate_search_query.lower():
                candidate_search_query = f"{candidate_search_query} {fn_val}".strip()
        api = deepcopy(constraints)
        api.update({"search_query": candidate_search_query, "category_id": category["id"] if category else None,
                    "category_name": category.get("name") if category else None,
                    "aspect_filters": {}, "conditions": [], "condition": None, "_strict_discovery": True})
        distributions = metadata.get("refinements", {}).get("aspectDistributions", [])
        for dist in distributions:
            name = dist.get("localizedAspectName")
            if not name:
                continue
            definition = definitions.setdefault(name, {"localizedAspectName": name, "aspectValues": []})
            definition.setdefault("browse_values", []).extend(v.get("localizedAspectValue") for v in
                dist.get("aspectValueDistributions", []) if v.get("localizedAspectValue") is not None)
        requirements, records, inherited = _requirements(constraints, taxonomy_aspects=definitions)
        ast_pushdown = None
        if isinstance(constraints.get("filter_ast"), dict):
            from backend.filters.filter_ast import (
                ast_from_dict,
                canonical_attribute_name,
                compile_browse_pushdown,
            )

            ast_obj = ast_from_dict(constraints["filter_ast"])
            ast_pushdown = compile_browse_pushdown(ast_obj)
            if ast_pushdown.get("api_price_max") is not None and api.get("price_max") is None:
                api["price_max"] = ast_pushdown["api_price_max"]
            if ast_pushdown.get("api_price_min") is not None and api.get("price_min") is None:
                api["price_min"] = ast_pushdown["api_price_min"]

            local_only_map = dict(ast_pushdown.get("local_only_attributes") or {})
            local_only_canonical = {canonical_attribute_name(k) for k in local_only_map.keys()}
            pushed_aspect_canons = {
                canonical_attribute_name(k)
                for k, vals in (ast_pushdown.get("api_aspects") or {}).items()
                if vals
            }
            filtered_reqs = []
            for req in requirements:
                req_canon = canonical_attribute_name(req.get("field", ""))
                if req_canon in local_only_canonical:
                    records.append({
                        "requirement_id": req.get("id"),
                        "field": req.get("field"),
                        "requested": req.get("value"),
                        "status": "LOCAL_AST_REQUIRED",
                        "native_verified": False,
                        "reason": local_only_map.get(req_canon, "Held for local FilterAST evaluation"),
                    })
                    continue
                if req_canon in pushed_aspect_canons:
                    # Supersede legacy flattened fragments on AST-pushed attributes (e.g. OR branches
                    # that attach_request_contract flattened into conflicting separate EQ clauses).
                    continue
                filtered_reqs.append(req)
            requirements = filtered_reqs

            existing_canon_fields = {canonical_attribute_name(r.get("field", "")) for r in requirements}
            for push_attr, push_vals in (ast_pushdown.get("api_aspects") or {}).items():
                p_canon = canonical_attribute_name(push_attr)
                if push_vals and p_canon not in existing_canon_fields and p_canon not in local_only_canonical:
                    requirements.append({
                        "id": f"ast-{p_canon}",
                        "field": p_canon,
                        "operator": "in" if len(push_vals) > 1 else "eq",
                        "value": list(push_vals) if len(push_vals) > 1 else push_vals[0],
                        "source": "FILTER_AST_PUSHDOWN",
                    })
            if (
                ast_pushdown.get("api_conditions")
                and "condition" not in existing_canon_fields
                and "condition" not in local_only_canonical
            ):
                requirements.append({
                    "id": "ast-condition",
                    "field": "condition",
                    "operator": "in" if len(ast_pushdown["api_conditions"]) > 1 else "eq",
                    "value": list(ast_pushdown["api_conditions"]),
                    "source": "FILTER_AST_PUSHDOWN",
                })

            recorded_local = {
                canonical_attribute_name(r.get("field", ""))
                for r in records
                if r.get("status") == "LOCAL_AST_REQUIRED"
            }
            for local_attr, reason in local_only_map.items():
                l_canon = canonical_attribute_name(local_attr)
                if l_canon not in recorded_local:
                    records.append({
                        "field": l_canon,
                        "requested": ast_pushdown.get("residual_ast"),
                        "status": "LOCAL_AST_REQUIRED",
                        "native_verified": False,
                        "reason": reason,
                    })

        for group in (constraints.get("requirements") or []):
            if "members" in group:
                records.append({"field": "predicate_group", "requested": deepcopy(group),
                                "status": "LOCAL_EVIDENCE_REQUIRED", "native_verified": False,
                                "reason": "Boolean groups require listing-level evaluation"})
        matched_values = {}
        condition_sets = []
        for requirement in requirements:
            field = concept(requirement["field"])
            record = {"requirement_id": requirement.get("id"), "field": requirement["field"],
                      "requested": requirement.get("value"), "operator": requirement.get("operator", "eq"),
                      "boolean_operator": requirement.get("boolean_operator"),
                      "logical_op": requirement.get("logical_op"),
                      "disjunction": requirement.get("disjunction"),
                      "status": "UNRESOLVED", "native_verified": False}
            records.append(record)
            if requirement.get("strength") == "soft":
                record.update(status="PREFERENCE_ONLY", reason="Soft preferences do not constrain retrieval")
                continue
            if requirement.get("system") or requirement.get("qualifier"):
                record.update(status="LOCAL_EVIDENCE_REQUIRED", reason="Qualified requirement needs attributed listing evidence")
                continue
            if field in {"price", "location", "sort", "buyingoption", "buyingformat", "delivery", "freeshipping", "freereturns", "functional_requirement"} or requirement.get("semantic_role") == "functional":
                record.update(
                    status="LOCAL_FUNCTIONAL_EVIDENCE_REQUIRED" if (field == "functional_requirement" or requirement.get("semantic_role") == "functional") else "STANDARD_FIELD_PENDING_VERIFICATION",
                    reason="Functional requirement must be verified locally from listing evidence, not pushed as an eBay aspect" if (field == "functional_requirement" or requirement.get("semantic_role") == "functional") else "Standard field compilation is separate from category aspect discovery"
                )
                continue
            if field == "condition":
                resolved_conditions = set()
                cls._resolve_condition(requirement, metadata, record, resolved_conditions)
                if resolved_conditions:
                    condition_sets.append((record, resolved_conditions))
                continue
            if not category:
                record["reason"] = ("Suggested category is not validated for restricting results" if suggested_category
                                    else "Live category discovery unavailable")
                continue
            matches = [name for name in definitions if name_matches(requirement, name)]
            if len(matches) != 1:
                record.update(status="AMBIGUOUS_FIELD" if matches else "UNRESOLVED_FIELD",
                              candidates=matches, reason="No unique live category aspect matches this requirement")
                continue
            name = matches[0]
            definition = definitions[name]
            available = {str(v["localizedValue"]): v for v in definition.get("aspectValues", []) if v.get("localizedValue") is not None}
            for value in definition.get("browse_values", []):
                available.setdefault(str(value), {"localizedValue": str(value)})
            values = requirement["value"] if isinstance(requirement["value"], list) else [requirement["value"]]
            op = requirement.get("operator", "eq")
            selected = []
            record["match_method"] = "EXACT_NORMALIZED_VALUE"
            if op in {"eq", "in"}:
                constraint = definition.get("aspectConstraint") or {}
                data_type = str(constraint.get("aspectDataType") or "").upper()
                for value in values:
                    text = str(value) + (" " + requirement["unit"] if requirement.get("unit") else "")
                    # Punctuation is semantic for scales/model identifiers. Do not
                    # turn 1:64 into 164, or match a numeric substring in a range.
                    value_key = lambda v: re.sub(r"\s+", "", str(v)).casefold()
                    choices = [v for v in available if value_key(v) == value_key(text)]
                    if not choices and data_type == "NUMBER" and not requirement.get("unit"):
                        try:
                            target_num = float(str(value).strip())
                            choices = [
                                v for v in available
                                if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", str(v).strip())
                                and float(str(v).strip()) == target_num
                            ]
                            if choices:
                                record["match_method"] = "NUMERIC_EQUIVALENCE"
                        except (TypeError, ValueError):
                            pass
                    if not choices and requirement.get("unit"):
                        from backend.filters.predicates import compare
                        choices = [v for v in available if compare(v, value, "eq", requirement["unit"], None) is True]
                        if choices:
                            record["match_method"] = "DIMENSIONED_UNIT_EQUIVALENCE"

                    if len(choices) != 1:
                        record["status"] = "AMBIGUOUS_VALUE" if choices else "UNRESOLVED_VALUE"
                        break
                    selected.extend(choices)
                else:
                    record["status"] = "RESOLVED_METADATA"
            elif op in {"lt", "lte", "gt", "gte", "between"}:
                # Metadata and refinements do not establish an exhaustive value
                # domain. Enumerating a range would exclude valid listings.
                record.update(status="LOCAL_EVIDENCE_REQUIRED",
                              reason="Range requires listing-level evaluation; discovered values may be incomplete")
                continue
            if record["status"] != "RESOLVED_METADATA":
                record.update(reason="Requested value/operator was not verified against live aspect values",
                              candidates=list(dict.fromkeys(definition.get("browse_values", []) + list(available)))[:20])
                continue
            if any(re.search(r"[{}|]", value) for value in selected) or re.search(r"[{},:|]", name):
                record.update(status="UNRESOLVED_ENCODING", reason="Aspect requires an unsupported reserved-character encoding")
                continue
            record.update(aspect_name=name, values=list(dict.fromkeys(selected)),
                          source="LIVE_TAXONOMY_OR_BROWSE", reason="Live name and value match; not native application proof")
            taxonomy_values = {str(v.get("localizedValue")) for v in definition.get("aspectValues", [])
                               if v.get("localizedValue") is not None}
            browse_values = {str(v) for v in definition.get("browse_values", [])}
            record["value_sources"] = {
                value: (["TAXONOMY"] if value in taxonomy_values else []) +
                       (["BROWSE_REFINEMENT"] if value in browse_values else [])
                for value in record["values"]
            }
            api["aspect_filters"].setdefault(name, []).extend(record["values"])
            matched_values.setdefault(name, {}).update({value: available[value] for value in selected})

        # Requirements on the same field combine by intersection, e.g. >=16 GB
        # AND <=32 GB. Union would silently weaken the user's range.
        # Semantic correctness (P1): Requirements marked with boolean_operator "OR" / disjunction
        # represent valid alternatives on SINGLE aspects, not CONFLICTING_REQUIREMENTS.
        for name in list(api["aspect_filters"]):
            group = [r for r in records if r.get("aspect_name") == name and r["status"] == "RESOLVED_METADATA"]
            value_sets = [set(r["values"]) for r in group]
            constraint = definitions[name].get("aspectConstraint") or {}
            # Official Taxonomy field is itemToAspectCardinality (fallback only for legacy fixtures)
            cardinality = constraint.get("itemToAspectCardinality") or constraint.get("aspectCardinality")
            is_disjunctive_group = any(
                r.get("boolean_operator") == "OR"
                or r.get("logical_op") == "OR"
                or r.get("disjunction") is True
                or r.get("operator") in {"in", "or"}
                for r in group
            )
            if constraint.get("aspectEnabledForVariations"):
                for record in group:
                    record["variation_aspect"] = True
            if len(group) > 1 and cardinality != "SINGLE" and any(values != value_sets[0] for values in value_sets[1:]):
                api["aspect_filters"].pop(name)
                for record in group:
                    record.update(status="LOCAL_EVIDENCE_REQUIRED",
                                  reason="Listing-level evaluation is required for multiple values or unknown cardinality")
                continue
            common = set.intersection(*value_sets)
            if not common:
                api["aspect_filters"].pop(name)
                for record in group:
                    if cardinality == "SINGLE" and not is_disjunctive_group:
                        record.update(status="CONFLICTING_REQUIREMENTS",
                                      reason="Distinct values cannot satisfy all requirements on a single-valued aspect")
                    elif is_disjunctive_group:
                        record.update(status="LOCAL_EVIDENCE_REQUIRED",
                                      reason="Disjunctive alternatives on single-valued aspect require listing-level matching")
                    else:
                        record.update(status="LOCAL_EVIDENCE_REQUIRED",
                                      reason="Listing-level evaluation is required for multiple values or unknown cardinality")
            else:
                api["aspect_filters"][name] = sorted(common)
        # Re-evaluate dependencies when removing a parent invalidates another
        # aspect. Alternatives for the same parent are OR; distinct parents are AND.
        for _ in range(len(api["aspect_filters"])+1):
            removed = set()
            for name, values in api["aspect_filters"].items():
                for value in values:
                    dependencies = matched_values[name][value].get("valueConstraints", [])
                    by_parent = {}
                    for dependency in dependencies:
                        parent = dependency.get("applicableForLocalizedAspectName")
                        if parent:
                            by_parent.setdefault(parent, set()).update(normalized(v) for v in
                                dependency.get("applicableForLocalizedAspectValues", []))
                    if any(not (selected_parents := {normalized(v) for v in api["aspect_filters"].get(parent, [])})
                           or not selected_parents.issubset(accepted)
                           for parent, accepted in by_parent.items()):
                        removed.add(name)
                        for record in records:
                            if record.get("aspect_name") == name:
                                record.update(status="UNRESOLVED_DEPENDENCY", dependencies=dependencies,
                                              reason="Required aspect-value dependency not established")
            if not removed:
                break
            for name in removed:
                api["aspect_filters"].pop(name, None)
        condition_ids = set.intersection(*(values for _, values in condition_sets)) if condition_sets else set()
        if condition_sets and not condition_ids:
            for record, _ in condition_sets:
                record.update(status="CONFLICTING_REQUIREMENTS",
                              reason="No observed condition satisfies all condition requirements")
        api["conditions"] = sorted(condition_ids)
        for fragment in intent.get("unparsed_fragments", []):
            records.append({"field": "unparsed", "requested": fragment["source_text"],
                            "status": "UNPARSED_REQUIREMENT", "native_verified": False})
        resolved = {"category": category, "suggested_category": suggested_category if not category else None,
                    "category_candidates": list(metadata.get("category_candidates") or []),
                    "ambiguous_category_candidates": list(metadata.get("ambiguous_category_candidates") or []),
                    "clarification_needed": bool(metadata.get("clarification_needed")),
                    "category_tree_id": metadata.get("category_tree_id"),
                    "category_tree_version": metadata.get("category_tree_version"),
                    "marketplace": marketplace,
                    "aspect_filters": deepcopy(api["aspect_filters"]),
                    "condition_ids": api["conditions"], "source": "LIVE_EBAY" if category else None, "native_verified": False,
                    "status": ("AMBIGUOUS" if metadata.get("clarification_needed") else ("RESOLVED_METADATA" if category else "UNAVAILABLE"))}
        aspect_options = {}
        aspect_metadata = {}
        variation_aspects = []
        from backend.ebay.aspect_discovery import AspectDiscovery
        for name, defn in definitions.items():
            constraint = defn.get("aspectConstraint") or {}
            cardinality = constraint.get("itemToAspectCardinality") or constraint.get("aspectCardinality")
            val_constraints = [
                {"value": av.get("localizedValue"), "valueConstraints": av.get("valueConstraints")}
                for av in (defn.get("aspectValues") or [])
                if isinstance(av, dict) and av.get("valueConstraints")
            ]
            aspect_metadata[name] = {
                "aspectDataType": constraint.get("aspectDataType"),
                "aspectAdvancedDataType": constraint.get("aspectAdvancedDataType"),
                "itemToAspectCardinality": cardinality,
                "aspectMode": constraint.get("aspectMode"),
                "aspectRequired": constraint.get("aspectRequired"),
                "aspectUsage": constraint.get("aspectUsage"),
                "aspectEnabledForVariations": bool(constraint.get("aspectEnabledForVariations", False)),
                "has_value_constraints": bool(val_constraints),
                "value_constraints": val_constraints,
            }
            if constraint.get("aspectEnabledForVariations"):
                variation_aspects.append(name)
            vals = []
            for bv in defn.get("browse_values", []):
                if bv and str(bv) not in vals:
                    vals.append(str(bv))
            for av in defn.get("aspectValues", []):
                lv = av.get("localizedValue")
                if lv and str(lv) not in vals:
                    vals.append(str(lv))
            if name.lower() == "brand":
                cat_id = category.get("category_id") or category.get("id") if isinstance(category, dict) else None
                vals = AspectDiscovery.filter_valid_brands(vals, f"{raw_query} {query}", category_id=cat_id)
            if vals:
                aspect_options[name] = vals[:15]
        resolved["aspect_metadata"] = aspect_metadata
        resolved["variation_aspects"] = variation_aspects
        cond_dists = []
        for group in metadata.get("refinements", {}).get("conditionDistributions", []):
            for cond in [group] + group.get("conditionDescriptors", []):
                if cond.get("condition") and cond.get("conditionId"):
                    cond_dists.append({
                        "condition": str(cond["condition"]),
                        "conditionId": str(cond["conditionId"]),
                        "matchCount": int(cond.get("matchCount", 0) or 0),
                    })
        report = {k: v for k, v in metadata.items() if k not in {"aspects", "refinements"}}
        metadata_complete = (metadata.get("aspects_available", True) and
                             metadata.get("refinements_available", True))
        if ast_pushdown is not None:
            api["ast_pushdown"] = {
                "pushed_attributes": list(ast_pushdown.get("pushed_attributes") or []),
                "local_only_reasons": list(ast_pushdown.get("local_only_reasons") or []),
                "local_only_attributes": dict(ast_pushdown.get("local_only_attributes") or {}),
                "residual_ast": ast_pushdown.get("residual_ast"),
            }
            api["filter_ast"] = deepcopy(constraints["filter_ast"])
        report.update({"available_aspect_names": list(definitions),
                       "aspect_options": aspect_options,
                       "aspect_metadata": aspect_metadata,
                       "variation_aspects": variation_aspects,
                       "clarification_needed": bool(metadata.get("clarification_needed")),
                       "ambiguous_category_candidates": list(metadata.get("ambiguous_category_candidates") or []),
                       "condition_distributions": cond_dists,
                       "requirements": records,
                       "ast_pushdown": api.get("ast_pushdown"),
                       "inherited_legacy_candidates": inherited, "native_verified": False,
                       "product_identity_verification": "PENDING",
                       "category_aspect_resolution_complete": bool(category) and metadata_complete and all(r["status"] in {
                           "RESOLVED_METADATA", "IGNORED_UNREQUESTED_CANDIDATE", "STANDARD_FIELD_PENDING_VERIFICATION"} for r in records),
                       "resolution_complete": bool(category) and metadata_complete and all(r["status"] in {
                           "RESOLVED_METADATA", "IGNORED_UNREQUESTED_CANDIDATE"} for r in records)})
        resolved["status"] = (
            "AMBIGUOUS"
            if metadata.get("clarification_needed")
            else (("RESOLVED_METADATA" if report["resolution_complete"] else "PARTIAL") if category else "UNAVAILABLE")
        )
        api["resolved_filters"] = deepcopy(resolved)
        return api, resolved, report

    @staticmethod
    def _resolve_condition(requirement, metadata, record, output_ids):
        distributions = metadata.get("refinements", {}).get("conditionDistributions", [])
        choices = {}
        for group in distributions:
            for condition in [group] + group.get("conditionDescriptors", []):
                if condition.get("conditionId") and condition.get("condition"):
                    choices[str(condition["conditionId"])] = condition["condition"]
        values = requirement["value"] if isinstance(requirement["value"], list) else [requirement["value"]]
        if requirement.get("operator", "eq") not in {"eq", "in"}:
            record["reason"] = "Condition exclusions require separate evidence; IDs were not guessed"
            return
        selected = []
        selected_labels = []
        for value in values:
            value = str(value)
            norm_val = normalized(value)
            matches = [key for key, label in choices.items() if normalized(label) == norm_val]
            if not matches:
                # Handle umbrella condition groups (Refurbished, Used, New) across granular marketplace grades
                if norm_val in {"refurbished", "refurb"}:
                    matches = [key for key, label in choices.items() if "refurb" in normalized(label)]
                elif norm_val in {"used", "pre-owned", "preowned"}:
                    matches = [key for key, label in choices.items() if "used" in normalized(label) or "pre-owned" in normalized(label)]
                elif norm_val in {"new", "brand new"}:
                    matches = [key for key, label in choices.items() if normalized(label) in {"new", "brand new"}]
                else:
                    # Substring/partial match for single-grade variants like 'Certified Refurbished' vs 'Certified - Refurbished'
                    partial_matches = [key for key, label in choices.items() if norm_val in normalized(label) or normalized(label) in norm_val]
                    if len(partial_matches) == 1:
                        matches = partial_matches
            if matches:
                selected.extend(matches)
                selected_labels.extend(choices[key] for key in matches if key in choices)

        if not selected:
            record.update(status="UNRESOLVED_VALUE",
                          reason="No verified condition value match; refurbishment/certification was not inferred",
                          candidates=list(choices.values()))
            return
        output_ids.update(selected)
        record.update(status="RESOLVED_METADATA", condition_ids=selected,
                      values=selected_labels, source="LIVE_BROWSE_CONDITION_REFINEMENTS")
