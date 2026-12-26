from typing import Any, Dict, List, Optional
from backend.intent.constraint_normalizer import CanonicalIntent
from backend.filters.field_filter_compiler import FieldFilterCompiler
from backend.filters.aspect_filter_compiler import AspectFilterCompiler
from backend.filters.sort_compiler import SortCompiler
from backend.filters.compatibility_validator import CompatibilityValidator
from backend.filters.result_verifier import ResultVerifier
from backend.ebay.browse_client import BrowseClient
from backend.ebay.category_resolver import CategoryResolver
from artemis.ebay.validator import ItemValidator
from artemis.ebay.ranker import ItemRanker

class ApiExecutor:
    """Executes read & search operations via eBay Browse and Taxonomy APIs."""

    @classmethod
    async def execute_search(cls, intent: CanonicalIntent) -> Dict[str, Any]:
        # 1. Category Resolution
        cat_id = intent.category_id
        if not cat_id:
            cat_id, cat_name = await CategoryResolver.resolve(intent.query, intent.marketplace)
            intent.category_id = cat_id
            intent.category_name = cat_name

        # 2. Compatibility Validation
        validation_res = await CompatibilityValidator.validate(intent, cat_id)

        # 3. Compilations
        params: Dict[str, str] = {"q": intent.query}
        if cat_id:
            params["category_ids"] = str(cat_id)

        field_filter_str = FieldFilterCompiler.compile(intent)
        if field_filter_str:
            params["filter"] = field_filter_str

        aspect_filter_str = AspectFilterCompiler.compile(validation_res)
        if aspect_filter_str:
            params["aspect_filter"] = aspect_filter_str

        sort_str = SortCompiler.compile(intent)
        if sort_str:
            params["sort"] = sort_str

        params["limit"] = "50"

        # 4. API Search Execution
        legacy_dict = intent.to_legacy_dict()
        search_res = await BrowseClient.search(params, fallback_query=intent.query, constraints=legacy_dict)
        raw_items = search_res.get("items", [])

        # 5. Local Python Filtering & Ranking
        verified_items = ItemValidator.filter_and_audit(raw_items, legacy_dict)
        ranked_items = ItemRanker.rank_items(verified_items, legacy_dict)

        # 6. Authoritative Scorecard Generation
        constraint_report = ResultVerifier.verify_and_audit(intent, validation_res, ranked_items, params)

        return {
            "query": intent.query,
            "category_id": cat_id,
            "params": params,
            "items": ranked_items,
            "raw_count": len(raw_items),
            "verified_count": len(ranked_items),
            "constraint_report": constraint_report,
            "is_live_api": search_res.get("is_live_api", False),
            "latency_ms": search_res.get("latency_ms", 0.0),
        }
