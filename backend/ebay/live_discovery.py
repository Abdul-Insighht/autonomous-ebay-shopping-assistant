"""Production-only category metadata. Never reads offline example caches."""
import asyncio
import time
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone

import httpx

from artemis.core.config import settings


def _valid_aspects(value):
    if not isinstance(value, list):
        return False
    for aspect in value:
        if not isinstance(aspect, dict) or not isinstance(aspect.get("localizedAspectName"), str):
            return False
        if "aspectConstraint" in aspect and not isinstance(aspect["aspectConstraint"], dict):
            return False
        values = aspect.get("aspectValues", [])
        if not isinstance(values, list):
            return False
        for entry in values:
            if not isinstance(entry, dict) or not isinstance(entry.get("localizedValue"), str):
                return False
            dependencies = entry.get("valueConstraints", [])
            if not isinstance(dependencies, list) or any(
                not isinstance(dep, dict) or not isinstance(dep.get("applicableForLocalizedAspectName"), str)
                or not isinstance(dep.get("applicableForLocalizedAspectValues"), list)
                or not all(isinstance(v, str) for v in dep["applicableForLocalizedAspectValues"])
                for dep in dependencies
            ):
                return False
    return True


def _valid_refinements(value):
    if not isinstance(value, dict):
        return False
    for key in ("aspectDistributions", "conditionDistributions"):
        groups = value.get(key, [])
        if not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups):
            return False
        for group in groups:
            subkey = "aspectValueDistributions" if key == "aspectDistributions" else "conditionDescriptors"
            entries = group.get(subkey, [])
            if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
                return False
            if key == "aspectDistributions" and (
                not isinstance(group.get("localizedAspectName"), str) or
                any(not isinstance(entry.get("localizedAspectValue"), str) for entry in entries)
            ):
                return False
            if key == "conditionDistributions":
                for condition in [group, *entries]:
                    count = condition.get("matchCount")
                    if count is not None:
                        try:
                            int(count)
                        except (TypeError, ValueError, OverflowError):
                            return False
    return True


def _suggestion_record(suggestion):
    """Keep each category suggestion attached to its own reported ancestors."""
    category = suggestion.get("category") or {}
    ancestors = suggestion.get("categoryTreeNodeAncestors") or []
    if not isinstance(ancestors, list):
        ancestors = []
    ancestors = [a for a in ancestors if isinstance(a, dict)]
    def level(ancestor):
        try:
            return int(ancestor.get("categoryTreeNodeLevel"))
        except (ValueError, TypeError):
            return -1
    ordered = sorted(ancestors, key=level)
    path = [a["categoryName"] for a in ordered if a.get("categoryName")]
    if category.get("categoryName"):
        path.append(category["categoryName"])
    return {**category, "path": path, "ancestors": deepcopy(ordered)}


class LiveDiscovery:
    _cache = OrderedDict()
    CACHE_TTL = 900
    CACHE_LIMIT = 256

    @classmethod
    async def _get(cls, client, base, path, params, headers, context=()):
        key = (base, headers["X-EBAY-C-MARKETPLACE-ID"], headers.get("Accept-Language"),
               path, tuple(sorted(params.items())), context)
        now = time.monotonic()
        cached = cls._cache.get(key)
        if cached and cached[0] > now:
            cls._cache.move_to_end(key)
            result = deepcopy(cached[1])
            result["cached"] = True
            return result
        cls._cache.pop(key, None)
        try:
            response = await client.get(base + path, params=params, headers=headers)
            if response.status_code != 200:
                return {"ok": False, "source": path, "http_status": response.status_code,
                        "reason": "Live metadata request rejected"}
            data = response.json()
            if not isinstance(data, dict) or data.get("errors"):
                return {"ok": False, "source": path, "reason": "Invalid live metadata response"}
            # Warning-bearing responses are retained for diagnostics, never cached
            # or used as authoritative discovery evidence.
            if data.get("warnings"):
                return {"ok": False, "source": path, "reason": "Live metadata returned warnings",
                        "warnings": data["warnings"]}
            result = {"ok": True, "source": path, "data": data, "cached": False,
                      "elapsed_ms": round((time.monotonic()-now)*1000),
                      "fetched_at": datetime.now(timezone.utc).isoformat(), "ttl_seconds": cls.CACHE_TTL}
            cls._cache[key] = (time.monotonic()+cls.CACHE_TTL, deepcopy(result))
            while len(cls._cache) > cls.CACHE_LIMIT:
                cls._cache.popitem(last=False)
            return result
        except (httpx.HTTPError, ValueError):
            # Do not stringify requests/credentials or disguise transport failure
            # as an empty category or an unavailable aspect.
            return {"ok": False, "source": path, "reason": "Live metadata transport or JSON failure"}

    @classmethod
    async def discover(cls, query, token, marketplace, locale=None, explicit_category=None, intent_context=None):
        base = ("https://api.sandbox.ebay.com" if settings.EBAY_ENVIRONMENT == "sandbox"
                else "https://api.ebay.com")
        report = {"status": "UNAVAILABLE", "source": "LIVE_EBAY", "marketplace": marketplace,
                  "environment": settings.EBAY_ENVIRONMENT, "locale": locale,
                  "query": query, "category": None, "category_candidates": [],
                  "ambiguous_category_candidates": [], "clarification_needed": False,
                  "aspects": [], "refinements": {}, "requests": []}
        if not token or not query:
            report["reason"] = "Live token or product query unavailable"
            return report
        if explicit_category is not None and (
            str(explicit_category).startswith("cat:") or not str(explicit_category).isdigit()
        ):
            report["reason"] = "Provisional or non-numeric category ID is not an official eBay category"
            return report
        headers = {"Authorization": "Bearer " + token, "X-EBAY-C-MARKETPLACE-ID": marketplace}
        if locale:
            headers["Accept-Language"] = locale
        async with httpx.AsyncClient(timeout=8.0) as client:
            async def fetch(path, params, context=()):
                result = await cls._get(client, base, path, params, headers, context)
                report["requests"].append({k: v for k, v in result.items() if k != "data"})
                return result

            tree = await fetch("/commerce/taxonomy/v1/get_default_category_tree_id", {"marketplace_id": marketplace})
            if not tree["ok"] or not tree["data"].get("categoryTreeId"):
                report["reason"] = "Marketplace category tree could not be verified"
                return report
            tree_id = str(tree["data"]["categoryTreeId"])
            version = str(tree["data"].get("categoryTreeVersion", ""))
            report.update({"category_tree_id": tree_id, "category_tree_version": version})
            context = (tree_id, version)
            prefix = "/commerce/taxonomy/v1/category_tree/" + tree_id
            selection_status = "VALIDATED"
            if explicit_category:
                node = await fetch(prefix + "/get_category_subtree", {"category_id": str(explicit_category)}, context)
                root = node.get("data", {}).get("categorySubtreeNode")
                root = root if isinstance(root, dict) else {}
                root_category = root.get("category")
                root_category = root_category if isinstance(root_category, dict) else {}
                if (not node["ok"] or root.get("leafCategoryTreeNode") is not True or
                        str(root_category.get("categoryId", "")) != str(explicit_category)):
                    report["reason"] = "Explicit category is not a verified leaf category"
                    return report
                category = root_category
                category_source = "EXPLICIT_CATEGORY_VALIDATED"
            else:
                suggestions = await fetch(prefix + "/get_category_suggestions", {"q": query}, context)
                raw_choices = suggestions.get("data", {}).get("categorySuggestions")
                if not isinstance(raw_choices, list):
                    raw_choices = []
                choices = [_suggestion_record(s) for s in raw_choices
                           if isinstance(s, dict) and isinstance(s.get("category"), dict)
                           and s["category"].get("categoryId")]
                report["category_candidates"] = choices
                if not suggestions["ok"] or not choices:
                    report["reason"] = "Live category suggestions unavailable; parser category was not substituted"
                    return report
                from backend.ebay.category_resolver import CategoryResolver
                ic = intent_context if isinstance(intent_context, dict) else {}
                eval_res = CategoryResolver.evaluate_category_candidates(
                    choices,
                    query=ic.get("query") or query,
                    intended_use=ic.get("intended_use") or "",
                    subtype=ic.get("subtype") or "",
                    product_identity=ic.get("product_identity") or "",
                    requirements=ic.get("requirements"),
                )
                if eval_res.get("scored_candidates"):
                    report["category_candidates"] = eval_res["scored_candidates"]
                category = eval_res.get("selected") or choices[0]
                selection_status = eval_res.get("selection_status") or "SUGGESTED"
                report["clarification_needed"] = bool(eval_res.get("clarification_needed"))
                report["ambiguous_category_candidates"] = list(eval_res.get("ambiguous_candidates") or [])
                category_source = (
                    "INTENT_EVALUATED_SUGGESTION"
                    if selection_status == "INTENT_MATCHED"
                    else ("AMBIGUOUS_SUGGESTIONS" if selection_status == "AMBIGUOUS" else "TOP_LIVE_SUGGESTION")
                )
            cat_id = str(category.get("categoryId", ""))
            if not cat_id.isdigit():
                report["reason"] = "Invalid live category ID"
                return report
            report["category"] = {
                "id": cat_id,
                "name": category.get("categoryName"),
                "path": category.get("path", [category.get("categoryName")]),
                "ancestors": category.get("ancestors", []),
                "path_complete": bool(category.get("ancestors")),
                "marketplace": marketplace,
                "category_tree_id": tree_id,
                "category_tree_version": version,
                "source": category_source,
                "selection_status": selection_status,
            }
            if selection_status == "AMBIGUOUS":
                report["status"] = "AMBIGUOUS"
                report["aspects_available"] = False
                report["refinements_available"] = False
                report["reason"] = "Multiple plausible leaf categories match the query; clarification needed before locking category"
                return report
            aspects, refinements = await asyncio.gather(
                fetch(prefix + "/get_item_aspects_for_category", {"category_id": cat_id}, context),
                fetch("/buy/browse/v1/item_summary/search",
                      {"q": query, "category_ids": cat_id,
                       "fieldgroups": "ASPECT_REFINEMENTS,CONDITION_REFINEMENTS,BUYING_OPTION_REFINEMENTS", "limit": "1"}, context))
            aspect_data = aspects.get("data", {}).get("aspects")
            refinement_data = refinements.get("data", {}).get("refinement")
            report["aspects_available"] = bool(aspects["ok"] and _valid_aspects(aspect_data))
            report["refinements_available"] = bool(refinements["ok"] and _valid_refinements(refinement_data))
            report["aspects"] = aspect_data if report["aspects_available"] else []
            report["refinements"] = refinement_data if report["refinements_available"] else {}
            report["status"] = "AVAILABLE" if report["aspects_available"] and report["refinements_available"] else "PARTIAL"
            return report
