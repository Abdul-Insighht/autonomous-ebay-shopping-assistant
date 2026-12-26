"""Official eBay Commerce Catalog API client."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger
from artemis.ebay.auth import ebay_auth

logger = get_logger("catalog_client")


@dataclass
class CatalogProductRecord:
    """Canonical eBay Catalog product metadata."""
    epid: str
    title: str
    description: Optional[str] = None
    brand: Optional[str] = None
    mpn: Optional[str] = None
    gtin: Optional[str] = None
    aspects: Dict[str, List[str]] = field(default_factory=dict)
    primary_category_id: Optional[str] = None
    image_url: Optional[str] = None
    raw_data: Dict[str, Any] = field(default_factory=dict)


class CatalogClient:
    """
    Client for eBay Commerce Catalog API:
    - GET /commerce/catalog/v1_beta/product_summary/search
    - GET /commerce/catalog/v1_beta/product/{epid}
    """

    _cache: Dict[str, Tuple[float, Any]] = {}
    CACHE_TTL_SECONDS: float = 1800.0  # 30 minutes

    @classmethod
    def _base_url(cls, environment: Optional[str] = None) -> str:
        env = environment or getattr(settings, "EBAY_ENVIRONMENT", "production")
        host = "api.sandbox.ebay.com" if env == "sandbox" else "api.ebay.com"
        return f"https://{host}/commerce/catalog/v1_beta"

    @classmethod
    def clean_epid(cls, raw_epid: Any) -> Optional[str]:
        """Strip 'epid:' prefix and sanitize."""
        if not raw_epid:
            return None
        text = str(raw_epid).strip()
        cleaned = re.sub(r"^epid\s*[:=]?\s*", "", text, flags=re.I).strip()
        if re.fullmatch(r"[A-Za-z0-9]+", cleaned):
            return cleaned
        return None

    SUPPORTED_MARKETPLACES: Set[str] = {
        "EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU", "EBAY_CA",
        "EBAY_FR", "EBAY_IT", "EBAY_ES", "EBAY_IN", "EBAY_IE",
        "EBAY_AT", "EBAY_CH", "EBAY_NL", "EBAY_PL", "EBAY_BE",
        "EBAY_SG", "EBAY_MY", "EBAY_PH", "EBAY_HK", "EBAY_TW"
    }
    ALLOWED_SEARCH_PARAMS: Set[str] = {"q", "gtin", "mpn", "category_ids", "aspect_filter", "fieldgroups", "limit", "offset"}

    @classmethod
    async def search(
        cls,
        params: Optional[Dict[str, Any]] = None,
        marketplace: str = "EBAY_US",
        *,
        context: Optional[Dict[str, Any]] = None,
        refresh: bool = False
    ) -> Dict[str, Any]:
        """
        Search eBay product catalog by GTIN, MPN, Category, or keywords.
        Official OpenAPI Endpoint: GET /commerce/catalog/v1_beta/product_summary/search
        Note: Known ePIDs route to get_product(epid), as 'epid' is not a search query param.
        """
        marketplace = str(marketplace or "EBAY_US").upper()
        if marketplace not in cls.SUPPORTED_MARKETPLACES:
            return {
                "productSummaries": [],
                "total": 0,
                "error": f"Unsupported marketplace '{marketplace}' for Commerce Catalog API",
                "capability_status": "UNSUPPORTED_MARKETPLACE"
            }

        raw_params = params or {}

        # If caller passed an ePID to search, route to dedicated get_product endpoint
        if raw_params.get("epid"):
            epid_val = cls.clean_epid(raw_params["epid"])
            if epid_val:
                prod = await cls.get_product(epid_val, marketplace=marketplace, refresh=refresh)
                if prod:
                    summary = {
                        "epid": prod.epid,
                        "title": prod.title,
                        "brand": prod.brand,
                        "mpn": prod.mpn,
                        "gtin": prod.gtin,
                        "primaryCategoryId": prod.primary_category_id,
                        "image": {"imageUrl": prod.image_url} if prod.image_url else None,
                    }
                    return {"productSummaries": [summary], "total": 1, "source": "get_product_routing"}
                return {"productSummaries": [], "total": 0}

        # Filter strictly allowed search parameters per official OpenAPI spec
        clean_params: Dict[str, str] = {}
        for k, v in raw_params.items():
            k_low = k.lower()
            if k_low in cls.ALLOWED_SEARCH_PARAMS:
                clean_params[k_low] = str(v).strip()
            elif k_low == "brand" and v:
                # Map brand into aspect_filter if not already present, or prefix in q
                if not clean_params.get("q"):
                    clean_params["q"] = str(v).strip()

        cache_key = f"catalog_search:{marketplace}:{json.dumps(clean_params, sort_keys=True)}"
        now = time.monotonic()

        if not refresh and cache_key in cls._cache:
            expires, outcome = cls._cache[cache_key]
            if expires > now:
                return outcome

        try:
            token = await ebay_auth.get_application_token()
        except Exception as exc:
            logger.warning("Catalog search token error: %s", exc)
            token = None

        if not token:
            return {"productSummaries": [], "total": 0, "error": "Application authentication unavailable", "capability_status": "AUTH_UNAVAILABLE"}

        url = f"{cls._base_url()}/product_summary/search"
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": marketplace,
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers, params=clean_params)
                if resp.status_code == 200:
                    data = resp.json()
                    cls._cache[cache_key] = (now + cls.CACHE_TTL_SECONDS, data)
                    return data
                elif resp.status_code == 404:
                    empty = {"productSummaries": [], "total": 0}
                    cls._cache[cache_key] = (now + 300.0, empty)
                    return empty
                elif resp.status_code == 403:
                    logger.debug("Catalog API access blocked (HTTP 403) on %s: Partner onboarding required.", marketplace)
                    res_blocked = {
                        "productSummaries": [],
                        "total": 0,
                        "error": "ACCESS_BLOCKED",
                        "capability_status": "ACCESS_BLOCKED",
                        "details": "Commerce Catalog API requires eBay developer partner enrollment; degrading gracefully to Browse Search."
                    }
                    cls._cache[cache_key] = (now + 300.0, res_blocked)
                    return res_blocked
                else:
                    logger.debug("Catalog search returned status %s: %s", resp.status_code, resp.text[:200])
                    return {"productSummaries": [], "total": 0, "error": f"HTTP {resp.status_code}"}
        except Exception as exc:
            logger.warning("Catalog search request failed: %s", exc)
            return {"productSummaries": [], "total": 0, "error": str(exc)}

    @classmethod
    async def get_product(
        cls,
        epid: str,
        marketplace: str = "EBAY_US",
        *,
        context: Optional[Dict[str, Any]] = None,
        refresh: bool = False
    ) -> Optional[CatalogProductRecord]:
        """
        Retrieve canonical product definition by ePID.
        Endpoint: GET /commerce/catalog/v1_beta/product/{epid}
        """
        marketplace = str(marketplace or "EBAY_US").upper()
        if marketplace not in cls.SUPPORTED_MARKETPLACES:
            logger.debug("Unsupported marketplace %s for Catalog get_product", marketplace)
            return None
        clean_id = cls.clean_epid(epid)
        if not clean_id:
            return None

        cache_key = f"catalog_product:{marketplace}:{clean_id}"
        now = time.monotonic()

        if not refresh and cache_key in cls._cache:
            expires, outcome = cls._cache[cache_key]
            if expires > now:
                return outcome

        try:
            token = await ebay_auth.get_application_token()
        except Exception as exc:
            logger.warning("Catalog get_product token error: %s", exc)
            token = None

        if not token:
            return None

        url = f"{cls._base_url()}/product/{urllib.parse.quote(clean_id)}"
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": marketplace,
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    record = cls._parse_product_response(clean_id, data)
                    cls._cache[cache_key] = (now + cls.CACHE_TTL_SECONDS, record)
                    return record
                elif resp.status_code == 404:
                    cls._cache[cache_key] = (now + 300.0, None)
                    return None
                else:
                    logger.debug("Catalog get_product %s returned status %s: %s", clean_id, resp.status_code, resp.text[:200])
                    return None
        except Exception as exc:
            logger.warning("Catalog get_product %s failed: %s", clean_id, exc)
            return None

    @classmethod
    def _parse_product_response(cls, epid: str, data: Dict[str, Any]) -> CatalogProductRecord:
        """Parse official eBay Catalog API response JSON into CatalogProductRecord."""
        title = data.get("title") or ""
        desc = data.get("description")
        brand = data.get("brand")
        mpn = data.get("mpn")
        gtin = data.get("gtin")
        if not gtin:
            upc_val = data.get("upc")
            if isinstance(upc_val, list) and upc_val:
                gtin = upc_val[0]
            elif upc_val:
                gtin = upc_val
        primary_cat = data.get("primaryCategoryId")

        # Aspects dictionary extraction
        aspects_dict: Dict[str, List[str]] = {}
        raw_aspects = data.get("aspects")
        if isinstance(raw_aspects, list):
            for asp in raw_aspects:
                if isinstance(asp, dict):
                    name = asp.get("localizedName") or asp.get("name")
                    vals = asp.get("values") or asp.get("localizedValues") or []
                    if name and vals:
                        aspects_dict[name] = [str(v) for v in vals if v]
        elif isinstance(raw_aspects, dict):
            for k, v in raw_aspects.items():
                if isinstance(v, list):
                    aspects_dict[k] = [str(x) for x in v if x]
                elif v:
                    aspects_dict[k] = [str(v)]

        # Image extraction
        image_url = None
        img = data.get("image")
        if isinstance(img, dict) and img.get("imageUrl"):
            image_url = img.get("imageUrl")
        elif isinstance(data.get("additionalImages"), list) and data["additionalImages"]:
            first = data["additionalImages"][0]
            if isinstance(first, dict):
                image_url = first.get("imageUrl")

        return CatalogProductRecord(
            epid=epid,
            title=title,
            description=desc,
            brand=brand,
            mpn=mpn,
            gtin=str(gtin) if gtin else None,
            aspects=aspects_dict,
            primary_category_id=str(primary_cat) if primary_cat else None,
            image_url=image_url,
            raw_data=data,
        )
