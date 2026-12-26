import time
from copy import deepcopy
from typing import Any, Dict, List, Optional
from artemis.core.config import settings
from artemis.core.logger import get_logger
from artemis.ebay.auth import ebay_auth
from artemis.ebay.aspect_compiler import AspectCompiler
from artemis.ebay.validator import ItemValidator
from artemis.ebay.ranker import ItemRanker
from backend.filters.search_resolver import SearchResolver

logger = get_logger("ebay_client")


def is_soft_field(field_name: str) -> bool:
    f = str(field_name or "").lower().replace("-", "_").replace(" ", "_")
    SOFT_KEYS = {
        "suitable_for", "room", "department", "use_case", "style", "theme",
        "pattern", "occasion", "features", "feature", "comfort", "comfortable",
        "closure", "season", "fit", "activity", "intended_use", "purpose",
        "usage", "audience", "target_audience", "genre", "application",
        "preparation", "flavor", "flavour", "taste", "scent", "fragrance",
        "aroma", "roast", "food_specifications", "organic", "dietary", "cut",
        "material", "finish", "form", "item_type", "type", "character", "shade", "tone",
        "seating_capacity", "seating", "tabletop_material", "tabletop", "assembly_required", "assembly", "shape"
    }
    if f in SOFT_KEYS:
        return True
    return any(k in f for k in ("use", "purpose", "occasion", "style", "theme", "feature", "audience", "setting", "comfort",
                                "flavor", "flavour", "taste", "scent", "fragrance", "aroma", "preparation", "roast"))


def validation_requirements(constraints):
    """Carry legacy request predicates into listing validation without losing operators."""
    from backend.domain.contracts import Requirement
    from pydantic import ValidationError

    predicates = deepcopy(constraints.get("requirements") or [])
    seen_req_keys = {
        (str(p.get("field", "")).strip().lower(), str(p.get("value", "")).strip().lower())
        for p in predicates if isinstance(p, dict)
    }
    unresolved = ["unparsed"] * len((constraints.get("requested_intent") or {}).get("unparsed_fragments") or [])
    for index, draft in enumerate((constraints.get("requested_intent") or {}).get("requirements") or []):
        try:
            f_name = str(draft.get("field", "")).strip().lower()
            val_str = str(draft.get("value", "")).strip().lower()
            if (f_name, val_str) in seen_req_keys:
                continue
            seen_req_keys.add((f_name, val_str))
            strength_val = "soft" if is_soft_field(f_name) else draft.get("strength", "hard")
            predicate = Requirement.model_validate({
                "requirement_id": "legacy-" + str(index) + "-" + str(draft.get("id", index)),
                "strength": strength_val,
                "source_text": str(draft.get("source_text") or draft.get("value") or ""),
                **{key: draft[key] for key in ("field", "operator", "value", "unit", "system", "qualifier", "origin", "source_span") if key in draft},
            })
        except (ValidationError, TypeError, AttributeError):
            unresolved.append(str(draft.get("field", "unknown")) if isinstance(draft, dict) else "unknown")
            continue
        predicates.append(predicate.model_dump(mode="json"))
    return predicates, unresolved


class EbayBrowseClient:
    """Live Browse search with strict metadata discovery and candidate auditing."""
    
    @classmethod
    async def search(cls, constraints: Dict[str, Any]) -> Dict[str, Any]:
        start_time = time.time()
        token = await ebay_auth.get_application_token()
        marketplace = constraints.get("marketplace") or settings.EBAY_MARKETPLACE_ID
        api_constraints, resolved, discovery = await SearchResolver.resolve(
            constraints, token, marketplace,
            locale=constraints.get("locale"))
        query = api_constraints.get("search_query") or ""
        params = AspectCompiler.compile(api_constraints)
        # Always request full Browse API refinements so every category's aspects, conditions,
        # buying options, and subcategory clusters are discovered dynamically in one call.
        if not params.get("fieldgroups"):
            params["fieldgroups"] = (
                "MATCHING_ITEMS,ASPECT_REFINEMENTS,BUYING_OPTION_REFINEMENTS,"
                "CATEGORY_REFINEMENTS,CONDITION_REFINEMENTS"
            )
        # Preserve original user intent/candidates. Mobile requirements remain
        # pending for the later native planner; API discovery is not a UI pass.
        constraints["resolved_filters"] = resolved
        constraints["discovery_report"] = discovery
        constraints["search_query"] = query
        constraints["marketplace"] = marketplace
        constraints["_strict_discovery"] = True
        constraints["category_id"] = api_constraints.get("category_id")
        constraints["category_name"] = api_constraints.get("category_name")
        items: List[Dict[str, Any]] = []
        is_live = False
        api_error = None
        warnings = []
        api_status = None
        
        from backend.ebay.transport import BrowseContext, BrowseTransport, search_result
        from backend.ebay.browse_client import BrowseClient
        browse_ctx = BrowseContext.configured(constraints)
        outcome = await BrowseTransport.request("GET", "/item_summary/search",
                                               context=browse_ctx, params=params, token=token)
        retrieval = search_result(outcome, params, 0, BrowseClient.parse_refinements(outcome.data) if outcome.succeeded else {})
        items = list(retrieval["items"])
        is_live = retrieval["is_live_api"]
        api_error, api_status, warnings = retrieval["api_error"], retrieval["api_status"], retrieval["warnings"]
        pages_fetched = 1 if is_live else 0

        # Stage 5: Local Deterministic Integrity Verification & On-Demand Detail Lookup
        validation_constraints = deepcopy(constraints)
        validation_constraints["requirements"], validation_constraints["_invalid_requirements"] = validation_requirements(constraints)
        validation_constraints["conditions"] = resolved["condition_ids"]
        validation_constraints["_unresolved_condition"] = any(
            str(record.get("field", "")).casefold() in {"condition", "conditions"}
            and record.get("status") != "RESOLVED_METADATA"
            for record in discovery.get("requirements", [])
        )

        verified_items, unconfirmed_items = await ItemValidator.verify_candidates_with_detail_lookup(
            items, validation_constraints
        )

        # Controlled Pagination Fallback: when page 1 succeeds but yields 0 verified items
        # and the catalog indicates additional pages, inspect the next page (max 1 extra page
        # here to prevent runaway API sweeps) while preserving original AST & local audits.
        has_more_pages = bool(is_live and not api_error and (
            retrieval.get("next")
            or (int(retrieval.get("total") or 0) > len(items) and len(items) > 0)
        ))
        if has_more_pages and not verified_items:
            try:
                page2_params = dict(params)
                limit_val = int(page2_params.get("limit") or len(items) or 50)
                page2_params["offset"] = int(retrieval.get("offset") or 0) + limit_val
                outcome2 = await BrowseTransport.request(
                    "GET", "/item_summary/search", context=browse_ctx, params=page2_params, token=token
                )
                retrieval2 = search_result(outcome2, page2_params, 0, {})
                if retrieval2.get("is_live_api") and retrieval2.get("items"):
                    pages_fetched += 1
                    seen_ids = {str(it.get("itemId")) for it in items if it.get("itemId")}
                    extra = [it for it in retrieval2["items"] if not it.get("itemId") or str(it.get("itemId")) not in seen_ids]
                    if extra:
                        items.extend(extra)
                        verified_extra, unconfirmed_extra = await ItemValidator.verify_candidates_with_detail_lookup(
                            extra, validation_constraints
                        )
                        verified_items.extend(verified_extra)
                        unconfirmed_items.extend(unconfirmed_extra)
                        retrieval["next"] = retrieval2.get("next")
                        retrieval["offset"] = retrieval2.get("offset")
                        warnings = list(dict.fromkeys([*warnings, *(retrieval2.get("warnings") or [])]))
                elif not retrieval2.get("is_live_api"):
                    warnings = list(dict.fromkeys([*warnings, "Pagination check failed; search may be incomplete"]))
            except Exception as _pag_err:
                logger.warning(f"Pagination continuation check note: {_pag_err}")

        t_fetch = (time.time() - start_time) * 1000.0

        # Multi-Criteria Ranking over verified items (and rank unconfirmed separately so both tiers preserve ordering)
        ranked_items = ItemRanker.rank_items(verified_items, constraints)
        ranked_unconfirmed = ItemRanker.rank_items(unconfirmed_items, constraints) if unconfirmed_items else []

        total_time_ms = round((time.time() - start_time) * 1000.0, 1)

        # Distinguish exact search diagnosis instead of flattening into generic empty results
        rejected_records = [
            {"item_id": it.get("itemId"), "title": it.get("title"), "reasons": it.get("validation", {}).get("reasons", [])}
            for it in items
            if it.get("validation") and not it["validation"].get("passed")
        ]
        unsupported_filters = list(resolved.get("unsupported_filters") or [])
        for rec in discovery.get("requirements", []):
            if rec.get("status") not in {"RESOLVED_METADATA", "LOCAL_ONLY"} and rec.get("field"):
                unsupported_filters.append(str(rec["field"]))

        if api_error or not is_live or retrieval.get("retrieval_status") == "ERROR":
            search_diagnosis = "api_failure"
        elif ranked_items:
            search_diagnosis = "results_verified"
        elif unsupported_filters and not items:
            search_diagnosis = "unsupported_filter"
        elif ranked_unconfirmed:
            search_diagnosis = "insufficient_evidence"
        elif retrieval.get("next") or warnings or int(retrieval.get("total") or 0) > len(items):
            search_diagnosis = "search_incomplete"
        else:
            search_diagnosis = "no_matching_listings"

        mismatch_reasons: Dict[str, int] = {}
        for rec in rejected_records:
            for r in rec.get("reasons") or []:
                mismatch_reasons[r] = mismatch_reasons.get(r, 0) + 1
        top_blockers = [k for k, _ in sorted(mismatch_reasons.items(), key=lambda kv: -kv[1])[:4]]

        return {
            "total": retrieval["total"],
            "next": retrieval["next"],
            "offset": retrieval["offset"],
            "pages_fetched": pages_fetched,
            "retrieval_status": retrieval["retrieval_status"],
            "search_diagnosis": search_diagnosis,
            "top_mismatch_reasons": top_blockers,
            "unsupported_filters": list(dict.fromkeys(unsupported_filters)),
            "hydration_stats": validation_constraints.get("_hydration_stats", {}),
            "query": query,
            "params": params,
            "resolved_filters": resolved,
            "discovery_report": discovery,
            "is_live_api": is_live,
            "api_error": api_error,
            "api_status": api_status,
            "warnings": warnings,
            "filter_acceptance": "INCONCLUSIVE" if warnings or not is_live else "ACCEPTED",
            "rejected_items": [{"item_id": r["item_id"], "reasons": r["reasons"]} for r in rejected_records],
            "unconfirmed_items": ranked_unconfirmed,
            "latency_ms": total_time_ms,
            "fetch_latency_ms": round(t_fetch, 1),
            "raw_count": len(items),
            "verified_count": len(ranked_items),
            "refinements": retrieval.get("refinements", {}),
            "items": ranked_items,
        }

    @classmethod
    async def fetch_next_page(cls, constraints: Dict[str, Any]) -> Dict[str, Any]:
        """Continue the saved Browse request without rediscovering or changing it."""
        from backend.ebay.transport import BrowseContext, BrowseTransport, search_result

        saved = constraints.get("browse_params")
        if not isinstance(saved, dict) or not saved:
            return {"retrieval_status": "UNAVAILABLE", "api_error": "No saved Browse request", "items": []}
        try:
            limit = int(saved.get("limit", 50))
            offset = int(constraints.get("browse_next_offset"))
        except (TypeError, ValueError):
            return {"retrieval_status": "UNAVAILABLE", "api_error": "No valid next-page cursor", "items": []}
        if limit < 1 or limit > 200 or offset < 0 or offset >= 10000 or offset % limit:
            return {"retrieval_status": "UNAVAILABLE", "api_error": "Next-page cursor is out of range", "items": []}
        params = {str(key): str(value) for key, value in saved.items() if value is not None}
        params["offset"] = str(offset)
        token = await ebay_auth.get_access_token()
        outcome = await BrowseTransport.request("GET", "/item_summary/search",
                                               context=BrowseContext.configured(constraints), params=params, token=token)
        retrieval = search_result(outcome, params, 0, {})
        if not outcome.succeeded:
            return {"retrieval_status": outcome.status.value, "api_error": outcome.error,
                    "api_status": outcome.http_status, "items": []}
        from artemis.ebay.validator import ItemValidator
        seen = set(str(identifier) for identifier in constraints.get("browse_seen_ids") or [])
        fresh = []
        for item in retrieval["items"]:
            identifier = item.get("itemId")
            if identifier is None or str(identifier) in seen:
                continue
            seen.add(str(identifier))
            fresh.append(item)
        validation_constraints = deepcopy(constraints)
        validation_constraints["requirements"], validation_constraints["_invalid_requirements"] = validation_requirements(constraints)
        resolved = constraints.get("resolved_filters") or {}
        validation_constraints["conditions"] = resolved.get("condition_ids") or []
        validation_constraints["_unresolved_condition"] = any(
            str(record.get("field", "")).casefold() in {"condition", "conditions"}
            and record.get("status") != "RESOLVED_METADATA"
            for record in (constraints.get("discovery_report") or {}).get("requirements", [])
        )
        verified, unconfirmed = await ItemValidator.verify_candidates_with_detail_lookup(fresh, validation_constraints)
        ranked = ItemRanker.rank_items(verified, constraints)
        has_next = bool(retrieval["next"])
        if not has_next:
            try:
                has_next = offset + limit < int(retrieval["total"])
            except (TypeError, ValueError):
                has_next = False
        return {"retrieval_status": retrieval["retrieval_status"], "api_error": None,
                "api_status": retrieval["api_status"], "warnings": retrieval["warnings"],
                "items": ranked, "unconfirmed_items": unconfirmed, "raw_count": len(fresh),
                "browse_seen_ids": sorted(seen),
                "browse_next_offset": offset + limit if has_next and offset + limit < 10000 else None,
                "params": params, "total": retrieval["total"]}

    @classmethod
    async def get_item(cls, item_id, *, context=None, refresh=False):
        from backend.ebay.browse_client import BrowseClient
        if str(item_id or "").strip().isdigit():
            return await BrowseClient.get_item_by_legacy_id(str(item_id).strip(), context=context)
        return await BrowseClient.get_item(item_id, context=context, refresh=refresh)

    @classmethod
    async def get_item_by_legacy_id(cls, legacy_item_id, *, context=None):
        from backend.ebay.browse_client import BrowseClient
        return await BrowseClient.get_item_by_legacy_id(str(legacy_item_id).strip(), context=context)

    @classmethod
    async def get_item_group(cls, item_group_id, *, context=None, refresh=False):
        from backend.ebay.browse_client import BrowseClient
        return await BrowseClient.get_items_by_item_group(item_group_id, context=context, refresh=refresh)


ebay_client = EbayBrowseClient()
