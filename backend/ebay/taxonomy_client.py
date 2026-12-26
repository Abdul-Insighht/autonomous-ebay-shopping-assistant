import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple
import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger
from artemis.ebay.auth import ebay_auth

logger = get_logger("taxonomy_client")

# Category tree and aspect caches (L1 in-memory, backed by L2 Redis & L3 DB)


class TaxonomyClient:
    """
    Client for eBay Commerce Taxonomy API:
    - Resolves category tree and suggested leaf categories dynamically.
    - Discovers official eBay item aspects and allowed values per category.
    """

    DEFAULT_TREE_ID = "0"  # eBay documents tree 0 for EBAY_US.
    MARKETPLACE_TREE_MAP: Dict[str, str] = {
        "EBAY_US": "0",
        "EBAY_CA": "2",
        "EBAY_GB": "3",
        "EBAY_AU": "15",
        "EBAY_AT": "16",
        "EBAY_BE": "23",
        "EBAY_FR": "71",
        "EBAY_DE": "77",
        "EBAY_IT": "101",
        "EBAY_NL": "146",
        "EBAY_ES": "186",
        "EBAY_CH": "193",
        "EBAY_IE": "205",
        "EBAY_PL": "212",
        "EBAY_SG": "216",
        "EBAY_MY": "207",
        "EBAY_PH": "211",
        "EBAY_HK": "201",
    }
    _aspect_cache: Dict[str, List[Dict[str, Any]]] = {}
    _suggestion_cache: Dict[str, List[Dict[str, Any]]] = {}

    @classmethod
    def get_category_tree_id(cls, marketplace: str = "EBAY_US") -> str:
        """Return a discovered or official standard eBay category tree ID for the marketplace."""
        mp = str(marketplace or "EBAY_US").upper()
        cached = cls._tree_id_cache.get(mp)
        if cached:
            return cached[0]
        return cls.MARKETPLACE_TREE_MAP.get(mp, "0")

    @classmethod
    def _cached_suggestions(cls, marketplace: str, query: str) -> Optional[List[Dict[str, Any]]]:
        """Shared ephemeral layer: Redis (when available) -> BlueprintStore suggestions cache."""
        try:
            from backend.storage.redis_adapter import get_redis_cache

            adapter = get_redis_cache()
            digest = __import__("hashlib").sha256(str(query or "").strip().lower().encode("utf-8")).hexdigest()[:24]
            cached = adapter.get("taxonomy:suggestions", f"{marketplace}:{digest}")
            if cached is not None:
                return cached
        except Exception:
            pass
        try:
            from backend.memory.store import get_store

            cached = get_store().get_category_suggestions(marketplace, query)
            if cached is not None:
                return cached
        except Exception:
            pass
        return None

    @classmethod
    def _persist_suggestions(cls, marketplace: str, query: str, suggestions: List[Dict[str, Any]]) -> None:
        """Persist discovered suggestions to both Redis and the durable store."""
        try:
            from backend.storage.redis_adapter import get_redis_cache

            import hashlib as _hashlib

            digest = _hashlib.sha256(str(query or "").strip().lower().encode("utf-8")).hexdigest()[:24]
            get_redis_cache().set("taxonomy:suggestions", f"{marketplace}:{digest}", suggestions, ttl_seconds=1800)
        except Exception:
            pass
        try:
            from backend.memory.store import get_store

            get_store().put_category_suggestions(marketplace, query, suggestions)
        except Exception:
            pass

    @classmethod
    async def get_category_suggestions(cls, query: str, marketplace: str = "EBAY_US", include_offline_fallback: bool = True) -> List[Dict[str, Any]]:
        """
        Calls /commerce/taxonomy/v1/category_tree/{tree_id}/get_category_suggestions?q={query}
        Returns list of suggested categories with categoryId and categoryName.
        The compatibility argument is accepted, but category seeds are not used.
        """
        tree_id = cls.get_category_tree_id(marketplace)
        cached_suggestions = cls._cached_suggestions(marketplace, query)
        if cached_suggestions is not None:
            cache_key = f"{tree_id}:{query.lower().strip()}"
            cls._suggestion_cache[cache_key] = cached_suggestions
            return cached_suggestions
        cache_key = f"{tree_id}:{query.lower().strip()}"
        if cache_key in cls._suggestion_cache:
            return cls._suggestion_cache[cache_key]

        token = await ebay_auth.get_application_token()
        if token:
            url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{tree_id}/get_category_suggestions"
            headers = {
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": marketplace,
                "Content-Type": "application/json",
            }
            params = {"q": query}
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.get(url, headers=headers, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        suggestions = []
                        for item in data.get("categorySuggestions", []):
                            cat = item.get("category", {})
                            if cat.get("categoryId"):
                                raw_ancestors = item.get("categoryTreeNodeAncestors") or []
                                if not isinstance(raw_ancestors, list):
                                    raw_ancestors = []
                                ordered_ancestors = sorted(
                                    (a for a in raw_ancestors if isinstance(a, dict)),
                                    key=lambda a: int(a.get("categoryTreeNodeLevel"))
                                    if str(a.get("categoryTreeNodeLevel", "")).lstrip("-").isdigit()
                                    else -1,
                                )
                                path = [
                                    str(a.get("categoryName"))
                                    for a in ordered_ancestors
                                    if a.get("categoryName")
                                ]
                                if cat.get("categoryName"):
                                    path.append(str(cat["categoryName"]))
                                suggestions.append({
                                    "categoryId": str(cat["categoryId"]),
                                    "categoryName": str(cat.get("categoryName", "")),
                                    "categoryTreeNodeLevel": item.get("categoryTreeNodeLevel", 1),
                                    "categoryTreeNodeAncestors": ordered_ancestors,
                                    "ancestors": ordered_ancestors,
                                    "path": path,
                                    "categoryTreeId": str(tree_id),
                                    "marketplace": marketplace,
                                    "source": "live_ebay_api",
                                })
                        if suggestions:
                            cls._suggestion_cache[cache_key] = suggestions
                            cls._persist_suggestions(marketplace, query, suggestions)
                            return suggestions
            except Exception as e:
                logger.debug(f"Taxonomy API suggestion query failed: {e}")

        return []

    @classmethod
    def get_category_suggestions_sync(cls, query: str, marketplace: str = "EBAY_US", include_offline_fallback: bool = True) -> List[Dict[str, Any]]:
        """Synchronously retrieves live or previously verified taxonomy suggestions."""
        tree_id = cls.get_category_tree_id(marketplace)
        cache_key = f"{tree_id}:{query.lower().strip()}"
        if cache_key in cls._suggestion_cache:
            return cls._suggestion_cache[cache_key]
        cached = cls._cached_suggestions(marketplace, query)
        if cached is not None:
            cls._suggestion_cache[cache_key] = cached
            for c in cached:
                if "source" not in c:
                    c["source"] = "taxonomy_cache"
            return cached
        # Live eBay Taxonomy API sync fallback
        try:
            token = ebay_auth.get_application_token_sync()
            if token:
                base_url = "https://api.sandbox.ebay.com" if settings.EBAY_ENVIRONMENT == "sandbox" else "https://api.ebay.com"
                url = f"{base_url}/commerce/taxonomy/v1/category_tree/{tree_id}/get_category_suggestions"
                headers = {
                    "Authorization": f"Bearer {token}",
                    "X-EBAY-C-MARKETPLACE-ID": marketplace,
                    "Content-Type": "application/json",
                }
                params = {"q": query}
                with httpx.Client(timeout=4.0) as client:
                    resp = client.get(url, headers=headers, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        suggestions = []
                        for item in data.get("categorySuggestions", []):
                            cat = item.get("category", {})
                            if cat.get("categoryId"):
                                raw_ancestors = item.get("categoryTreeNodeAncestors") or []
                                if not isinstance(raw_ancestors, list):
                                    raw_ancestors = []
                                ordered_ancestors = sorted(
                                    (a for a in raw_ancestors if isinstance(a, dict)),
                                    key=lambda a: int(a.get("categoryTreeNodeLevel"))
                                    if str(a.get("categoryTreeNodeLevel", "")).lstrip("-").isdigit()
                                    else -1,
                                )
                                path = [
                                    str(a.get("categoryName"))
                                    for a in ordered_ancestors
                                    if a.get("categoryName")
                                ]
                                if cat.get("categoryName"):
                                    path.append(str(cat["categoryName"]))
                                suggestions.append({
                                    "categoryId": str(cat["categoryId"]),
                                    "categoryName": str(cat.get("categoryName", "")),
                                    "categoryTreeNodeLevel": item.get("categoryTreeNodeLevel", 1),
                                    "categoryTreeNodeAncestors": ordered_ancestors,
                                    "ancestors": ordered_ancestors,
                                    "path": path,
                                    "categoryTreeId": str(tree_id),
                                    "marketplace": marketplace,
                                    "source": "live_ebay_api",
                                })
                        if suggestions:
                            cls._suggestion_cache[cache_key] = suggestions
                            cls._persist_suggestions(marketplace, query, suggestions)
                            return suggestions
        except Exception as e:
            logger.debug(f"Taxonomy API suggestion query sync failed: {e}")

        if not include_offline_fallback:
            return []
        # Production safety: never silently fall back to offline simulated test fixtures in production.
        _env_vals = (
            os.getenv("APP_ENV"),
            os.getenv("ENVIRONMENT"),
            os.getenv("ARTEMIS_ENV"),
        )
        if any(str(v or "").strip().lower() in ("production", "prod") for v in _env_vals):
            logger.warning(
                "Live eBay Taxonomy API unavailable in production for query=%r; "
                "offline simulated fallback is disabled.",
                query,
            )
            return []
        try:
            from tests.simulated_taxonomy import OFFLINE_CATEGORY_SUGGESTIONS
        except ImportError:
            return []

        q_lower = query.lower()
        matched_results: List[Dict[str, Any]] = []
        for kw, cat in OFFLINE_CATEGORY_SUGGESTIONS.items():
            if re.search(rf"\b{re.escape(kw)}(?:s|es)?\b", q_lower):
                if kw in ("ram", "ssd", "hdd", "ddr4", "ddr5", "nvme") and any(
                    s in q_lower for s in (
                        "gb", "tb", "laptop", "pc", "computer", "notebook", "desktop",
                        "macbook", "chromebook", "workstation", "server", "rig", "all-in-one"
                    )
                ):
                    continue
                cat_dict = cat
                c_id = str(cat_dict.get("categoryId", "0"))
                c_name = str(cat_dict.get("categoryName", ""))
                c_path = list(cat_dict.get("path") or [c_name])
                item = {
                    "categoryId": c_id,
                    "categoryName": c_name,
                    "categoryTreeNodeLevel": cat_dict.get("categoryTreeNodeLevel", 2),
                    "path": c_path,
                    "source": "simulated_offline_fallback",
                }
                if not any(m["categoryId"] == c_id for m in matched_results):
                    matched_results.append(item)

        # For ambiguous functional intents like temperature, include distinct vertical choices
        if "temperature" in q_lower:
            if not any(m["categoryId"] == "20668" for m in matched_results):
                matched_results.append({
                    "categoryId": "20668",
                    "categoryName": "Cooking Thermometers",
                    "categoryTreeNodeLevel": 4,
                    "path": ["Home & Garden", "Kitchen, Dining & Bar", "Kitchen Tools & Gadgets", "Thermometers"],
                })
            if not any(m["categoryId"] == "185025" for m in matched_results):
                matched_results.append({
                    "categoryId": "185025",
                    "categoryName": "Medical & Clinical Thermometers",
                    "categoryTreeNodeLevel": 3,
                    "path": ["Health & Beauty", "Health Care", "Thermometers"],
                })

        if matched_results:
            cls._suggestion_cache[cache_key] = matched_results
            return matched_results
        return []

    @classmethod
    def get_aspects_sync(
        cls,
        category_id: str,
        marketplace: str = "EBAY_US",
        category_tree_id: Optional[str] = None,
        category_tree_version: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Synchronously retrieves category aspects adhering strictly to:
        L1 (in-memory) -> L2 (Redis) -> L3 (DB store)."""
        tree_id = category_tree_id or cls.get_category_tree_id(marketplace)
        version = category_tree_version or "v1.0"
        mkt = str(marketplace or "EBAY_US").upper()
        cache_key = f"{mkt}:{tree_id}:{version}:{category_id}"
        legacy_key = f"{tree_id}:{category_id}"

        # L1: In-memory cache
        if cache_key in cls._aspect_cache:
            return cls._aspect_cache[cache_key]
        if legacy_key in cls._aspect_cache:
            return cls._aspect_cache[legacy_key]

        # L2 & L3: Redis & Durable DB
        cached_aspects = cls._cached_aspects(marketplace, category_id, tree_id, version)
        if cached_aspects is not None:
            cls._aspect_cache[cache_key] = cached_aspects
            cls._aspect_cache[legacy_key] = cached_aspects
            return cached_aspects

        cid_str = str(category_id or "").strip()

        # L4: Live eBay Taxonomy API sync fallback
        if cid_str:
            try:
                token = ebay_auth.get_application_token_sync()
                if token:
                    url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{tree_id}/get_item_aspects_for_category"
                    headers = {
                        "Authorization": f"Bearer {token}",
                        "X-EBAY-C-MARKETPLACE-ID": marketplace,
                        "Content-Type": "application/json",
                    }
                    params = {"category_id": cid_str}
                    with httpx.Client(timeout=4.0) as client:
                        resp = client.get(url, headers=headers, params=params)
                        if resp.status_code == 200:
                            data = resp.json()
                            aspects = data.get("aspects", [])
                            if aspects:
                                cls._aspect_cache[cache_key] = aspects
                                cls._aspect_cache[legacy_key] = aspects
                                cls._persist_aspects(marketplace, cid_str, aspects, tree_id, version, source="live")
                                logger.info(f"Discovered {len(aspects)} official eBay aspects for Category {cid_str} from Taxonomy API (sync)")
                                return aspects
            except Exception as e:
                logger.debug(f"Taxonomy API get_item_aspects sync failed: {e}")

        # L5: Isolated test fixture fallback strictly for offline testing without credentials
        # Never used in production environments.
        _env_vals = (os.getenv("APP_ENV"), os.getenv("ENVIRONMENT"), os.getenv("ARTEMIS_ENV"))
        if any(str(v or "").strip().lower() in ("production", "prod") for v in _env_vals):
            return []
        try:
            from tests.simulated_taxonomy import OFFLINE_TAXONOMY_ASPECTS
            if cid_str in OFFLINE_TAXONOMY_ASPECTS:
                aspects = OFFLINE_TAXONOMY_ASPECTS[cid_str]
                cls._aspect_cache[cache_key] = aspects
                cls._aspect_cache[legacy_key] = aspects
                return aspects
        except ImportError:
            pass

        return []

    @classmethod
    def _cached_aspects(
        cls,
        marketplace: str,
        category_id: str,
        category_tree_id: Optional[str] = None,
        category_tree_version: Optional[str] = None,
    ) -> Optional[List[Dict[str, Any]]]:
        """Shared ephemeral layer: L2 (Redis when available) -> L3 (BlueprintStore taxonomy cache)."""
        tree_id = category_tree_id or cls.get_category_tree_id(marketplace)
        version = category_tree_version or "v1.0"
        try:
            from backend.storage.redis_adapter import get_redis_cache

            adapter = get_redis_cache()
            cached = adapter.get("taxonomy:aspects", f"{marketplace}:{tree_id}:{version}:{category_id or 'tree'}")
            if cached is not None:
                return cached
            cached_legacy = adapter.get("taxonomy:aspects", f"{marketplace}:{category_id or 'tree'}")
            if cached_legacy is not None:
                return cached_legacy
        except Exception:
            pass
        try:
            from backend.memory.store import get_store

            cached = get_store().get_taxonomy(marketplace, category_id, tree_id, version)
            if cached is not None:
                return cached
        except Exception:
            pass
        return None

    @classmethod
    def _persist_aspects(
        cls,
        marketplace: str,
        category_id: str,
        aspects: List[Dict[str, Any]],
        category_tree_id: Optional[str] = None,
        category_tree_version: Optional[str] = None,
        category_name: Optional[str] = None,
        source: str = "live",
    ) -> None:
        """Persist discovered aspects to both Redis (L2) and the durable taxonomy store (L3)."""
        tree_id = category_tree_id or cls.get_category_tree_id(marketplace)
        version = category_tree_version or "v1.0"
        try:
            from backend.storage.redis_adapter import get_redis_cache

            get_redis_cache().set("taxonomy:aspects", f"{marketplace}:{tree_id}:{version}:{category_id or 'tree'}", aspects, ttl_seconds=1800)
            get_redis_cache().set("taxonomy:aspects", f"{marketplace}:{category_id or 'tree'}", aspects, ttl_seconds=1800)
        except Exception:
            pass
        try:
            from backend.memory.store import get_store

            get_store().put_taxonomy(
                marketplace_id=marketplace,
                category_id=category_id,
                payload=aspects,
                category_tree_id=tree_id,
                category_tree_version=version,
                category_name=category_name,
                source=source,
            )
        except Exception:
            pass

    @classmethod
    async def get_item_aspects_for_category(
        cls,
        category_id: str,
        marketplace: str = "EBAY_US",
        category_tree_id: Optional[str] = None,
        category_tree_version: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Retrieves category aspects following strict L1 -> L2 -> L3 -> L4 -> L5 hierarchy:
        L1: In-memory dictionary cache
        L2: Redis distributed cache
        L3: PostgreSQL/SQLite persistent cache
        L4: Live eBay Taxonomy API
        """
        tree_id = category_tree_id or cls.get_category_tree_id(marketplace)
        version = category_tree_version or "v1.0"
        mkt = str(marketplace or "EBAY_US").upper()
        cache_key = f"{mkt}:{tree_id}:{version}:{category_id}"
        legacy_key = f"{tree_id}:{category_id}"

        # L1: In-memory cache
        if cache_key in cls._aspect_cache:
            return cls._aspect_cache[cache_key]
        if legacy_key in cls._aspect_cache:
            return cls._aspect_cache[legacy_key]

        # L2 & L3: Redis -> Persistent DB
        cached_aspects = cls._cached_aspects(marketplace, category_id, tree_id, version)
        if cached_aspects is not None:
            cls._aspect_cache[cache_key] = cached_aspects
            cls._aspect_cache[legacy_key] = cached_aspects
            return cached_aspects

        # L4: Live eBay Taxonomy API
        token = await ebay_auth.get_application_token()
        if token:
            url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{tree_id}/get_item_aspects_for_category"
            headers = {
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": marketplace,
                "Content-Type": "application/json",
            }
            params = {"category_id": category_id}
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.get(url, headers=headers, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        aspects = data.get("aspects", [])
                        if aspects:
                            cls._aspect_cache[cache_key] = aspects
                            cls._aspect_cache[legacy_key] = aspects
                            cls._persist_aspects(marketplace, category_id, aspects, tree_id, version, source="live")
                            logger.info(f"Discovered {len(aspects)} official eBay aspects for Category {category_id} from Taxonomy API")
                            return aspects
            except Exception as e:
                logger.debug(f"Taxonomy API get_item_aspects failed: {e}")

        return []

        return []

    _tree_id_cache: Dict[str, Tuple[str, str]] = {}  # Populated only from live eBay responses.

    @classmethod
    async def get_default_category_tree_id(cls, marketplace_id: str = "EBAY_US") -> str:
        """Return the tree identifier; version is available through metadata."""
        tree_id, _ = await cls.get_default_category_tree_metadata(marketplace_id)
        return tree_id

    @classmethod
    async def get_default_category_tree_metadata(cls, marketplace_id: str = "EBAY_US") -> Tuple[str, str]:
        """
        Calls /commerce/taxonomy/v1/get_default_category_tree_id?marketplace_id={marketplace_id}
        Returns (categoryTreeId, categoryTreeVersion).
        """
        if marketplace_id in cls._tree_id_cache:
            return cls._tree_id_cache[marketplace_id]

        token = await ebay_auth.get_application_token()
        if token:
            url = "https://api.ebay.com/commerce/taxonomy/v1/get_default_category_tree_id"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            params = {"marketplace_id": marketplace_id}
            try:
                async with httpx.AsyncClient(timeout=3.0) as client:
                    resp = await client.get(url, headers=headers, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        tree_id = str(data.get("categoryTreeId", cls.get_category_tree_id(marketplace_id)))
                        tree_version = str(data.get("categoryTreeVersion", "v1.0"))
                        res = (tree_id, tree_version)
                        cls._tree_id_cache[marketplace_id] = res
                        return res
            except Exception as e:
                logger.debug(f"get_default_category_tree_id failed: {e}")

        tree_id = cls.get_category_tree_id(marketplace_id)
        res = (tree_id, "v1.0")
        cls._tree_id_cache[marketplace_id] = res
        return res

    @classmethod
    async def get_category_tree(cls, category_tree_id: str = "0") -> Dict[str, Any]:
        """Return the live category tree or an explicit empty result."""
        token = await ebay_auth.get_application_token()
        if not token:
            return {"categoryTreeId": category_tree_id, "rootCategoryNode": {"category": {"categoryId": "0", "categoryName": "Root"}, "childCategoryTreeNodes": []}}
        url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                response = await client.get(url, headers=headers)
                if response.status_code == 200:
                    return response.json()
        except Exception as exc:
            logger.debug("get_category_tree failed: %s", exc)
        return {"categoryTreeId": category_tree_id, "rootCategoryNode": {"category": {"categoryId": "0", "categoryName": "Root"}, "childCategoryTreeNodes": []}}

    @classmethod
    async def get_category_subtree(cls, category_tree_id: str, category_id: str) -> Dict[str, Any]:
        """Return the live subtree or an empty result when it cannot be verified."""
        token = await ebay_auth.get_application_token()
        if not token:
            return {"categoryTreeId": category_tree_id, "categorySubtreeNode": {"category": {"categoryId": category_id}, "childCategoryTreeNodes": []}}
        url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_category_subtree"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                response = await client.get(url, headers=headers, params={"category_id": category_id})
                if response.status_code == 200:
                    return response.json()
        except Exception as exc:
            logger.debug("get_category_subtree failed: %s", exc)
        return {"categoryTreeId": category_tree_id, "categorySubtreeNode": {"category": {"categoryId": category_id}, "childCategoryTreeNodes": []}}

    @classmethod
    async def fetch_item_aspects(cls, category_tree_id: str = "") -> Dict[str, Any]:
        """Fetch current category aspects or return unknown when unavailable."""
        if not category_tree_id:
            return {"categories": []}
        token = await ebay_auth.get_application_token()
        if not token:
            return {"categories": []}
        url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}/fetch_item_aspects"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(url, headers=headers)
                if response.status_code == 200:
                    return response.json()
        except Exception as exc:
            logger.debug("fetch_item_aspects failed: %s", exc)
        return {"categories": []}

    @classmethod
    async def get_compatibility_properties(cls, category_tree_id: str = "0",
                                          category_id: str = "") -> List[Dict[str, Any]]:
        """Return fitment properties reported by eBay for the requested category."""
        token = await ebay_auth.get_application_token()
        if not token or not category_id:
            return []
        url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_compatibility_properties"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                response = await client.get(url, headers=headers, params={"category_id": category_id})
                if response.status_code == 200:
                    return response.json().get("compatibilityProperties", [])
        except Exception as exc:
            logger.debug("get_compatibility_properties failed: %s", exc)
        return []

    @classmethod
    async def get_compatibility_property_values(cls, category_tree_id: str = "0",
                                               category_id: str = "",
                                               compatibility_property: str = "") -> List[str]:
        """Return current fitment values reported by eBay; never seed model lists."""
        token = await ebay_auth.get_application_token()
        if not token or not category_id or not compatibility_property:
            return []
        url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_compatibility_property_values"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        params = {"category_id": category_id, "compatibility_property": compatibility_property}
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                response = await client.get(url, headers=headers, params=params)
                if response.status_code == 200:
                    return [str(v["value"]) for v in response.json().get("compatibilityPropertyValues", []) if v.get("value")]
        except Exception as exc:
            logger.debug("get_compatibility_property_values failed: %s", exc)
        return []

    @classmethod
    async def get_expired_categories(cls, category_tree_id: str = "0") -> List[Dict[str, Any]]:
        """
        Calls /commerce/taxonomy/v1/category_tree/{category_tree_id}/get_expired_categories
        Returns list of expired or relocated categories.
        """
        token = await ebay_auth.get_application_token()
        if token:
            url = f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_expired_categories"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.get(url, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        return data.get("expiredCategories", [])
            except Exception as e:
                logger.debug(f"get_expired_categories failed: {e}")

        return []

