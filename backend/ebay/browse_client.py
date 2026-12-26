"""Compatibility API over the single live Browse transport."""
import base64
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional
from backend.ebay.transport import BrowseTransport, search_result


class BrowseClient:
    @classmethod
    async def search(cls, params, fallback_query="", constraints=None, *, context=None):
        from backend.ebay.transport import BrowseContext
        start = time.monotonic()
        context = context or BrowseContext.configured(constraints)
        params = {k: str(v) for k, v in params.items() if v is not None}
        outcome = await BrowseTransport.request("GET", "/item_summary/search", context=context, params=params)
        return search_result(outcome, params, round((time.monotonic() - start) * 1000, 1),
                             cls.parse_refinements(outcome.data) if outcome.succeeded else {})

    @classmethod
    def normalize_image_payload(cls, image_input: Any) -> str:
        """
        Normalizes and validates image input for search_by_image:
        - Accepts bytes, data URIs ('data:image/...;base64,...'), or raw base64.
        - Strips whitespace and header prefixes.
        - Validates base64 structure and size limit (max 10MB).
        """
        if isinstance(image_input, bytes):
            return base64.b64encode(image_input).decode("utf-8")
        text = str(image_input or "").strip()
        if text.startswith("data:"):
            parts = text.split(",", 1)
            text = parts[1].strip() if len(parts) > 1 else text
        clean_b64 = re.sub(r"\s+", "", text)
        if not clean_b64:
            raise ValueError("12001: Image payload cannot be empty.")
        try:
            decoded = base64.b64decode(clean_b64, validate=True)
            if len(decoded) == 0:
                raise ValueError("Image payload decoded to empty byte array.")
            if len(decoded) > 10 * 1024 * 1024:
                raise ValueError("Image exceeds maximum size limit of 10MB.")
        except Exception as exc:
            raise ValueError(f"Invalid base64 image payload: {exc}")
        return clean_b64

    @classmethod
    async def search_by_image(cls, image_payload=None, params=None, *, image_base64=None, context=None):
        start = time.monotonic()
        raw = image_payload if image_payload is not None else image_base64
        normalized_b64 = cls.normalize_image_payload(raw)
        clean_params = {k: str(v) for k, v in (params or {}).items() if v is not None}
        outcome = await BrowseTransport.request("POST", "/item_summary/search_by_image",
                                               context=context, params=clean_params or None, payload={"image": normalized_b64})
        return search_result(outcome, clean_params or {}, round((time.monotonic() - start) * 1000, 1),
                             cls.parse_refinements(outcome.data) if outcome.succeeded else {})

    @classmethod
    def normalize_compatibility_properties(cls, properties: Any) -> List[Dict[str, str]]:
        """
        Normalizes automotive compatibility properties (Year, Make, Model, Trim, Engine).
        Accepts:
        - List of dicts: [{'name': 'Year', 'value': '2018'}, ...]
        - Dict: {'Year': '2018', 'Make': 'Honda', 'Model': 'Civic'}
        """
        CANONICAL_NAMES = {
            "year": "Year",
            "make": "Make",
            "model": "Model",
            "trim": "Trim",
            "engine": "Engine",
            "submodel": "Submodel",
        }
        normalized: List[Dict[str, str]] = []
        if isinstance(properties, dict):
            for k, v in properties.items():
                if v is not None and str(v).strip():
                    c_name = CANONICAL_NAMES.get(str(k).strip().lower(), str(k).strip())
                    normalized.append({"name": c_name, "value": str(v).strip()})
        elif isinstance(properties, list):
            for item in properties:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("propertyName") or item.get("key")
                    val = item.get("value") or item.get("propertyValue")
                    if name and val is not None and str(val).strip():
                        c_name = CANONICAL_NAMES.get(str(name).strip().lower(), str(name).strip())
                        normalized.append({"name": c_name, "value": str(val).strip()})
        return normalized

    @classmethod
    async def check_compatibility(cls, item_id, compatibility_properties, *, context=None):
        norm_props = cls.normalize_compatibility_properties(compatibility_properties)
        outcome = await BrowseTransport.request("POST", cls._item_path(item_id) + "/check_compatibility",
                                               context=context, payload={"compatibilityProperties": norm_props})
        return outcome.data if outcome.succeeded else {"compatibilityStatus": "UNKNOWN", "api_error": outcome.error}

    @staticmethod
    def _item_path(item_id):
        # Preserve explicit item identifiers; never rewrite numeric legacy IDs into synthetic v1|id|0 IDs.
        text = str(item_id or "").strip()
        return "/item/" + urllib.parse.quote(text, safe="|-")

    @staticmethod
    def classify_item_identifier(item_or_id: Any) -> Dict[str, Any]:
        """Distinguish REST itemId, numeric legacyItemId, itemGroupId, child variationId, and SKU."""
        if isinstance(item_or_id, dict):
            raw_id = str(item_or_id.get("itemId") or "").strip()
            legacy_id = str(item_or_id.get("legacyItemId") or "").strip() or None
            primary_group = item_or_id.get("primaryItemGroup") if isinstance(item_or_id.get("primaryItemGroup"), dict) else {}
            group_href = str(item_or_id.get("itemGroupHref") or primary_group.get("itemGroupHref") or "").strip()
            group_id = (
                item_or_id.get("itemGroupId")
                or item_or_id.get("item_group_id")
                or primary_group.get("itemGroupId")
            )
            if not group_id and group_href:
                parsed = urllib.parse.urlparse(group_href)
                qs = urllib.parse.parse_qs(parsed.query)
                if qs.get("item_group_id"):
                    group_id = qs["item_group_id"][0]
                elif parsed.path.rstrip("/").split("/")[-1]:
                    tail = parsed.path.rstrip("/").split("/")[-1]
                    if tail and tail != "get_items_by_item_group":
                        group_id = tail
            group_type = str(item_or_id.get("itemGroupType") or primary_group.get("itemGroupType") or "").strip() or None
            variation_id = str(item_or_id.get("variationId") or item_or_id.get("_resolved_variation_id") or "").strip() or None
            variation_sku = str(item_or_id.get("sku") or item_or_id.get("variationSku") or "").strip() or None
            has_variations_flag = bool(item_or_id.get("hasVariations"))
        else:
            raw_id = str(item_or_id or "").strip()
            legacy_id = None
            group_id = None
            group_type = None
            variation_id = None
            variation_sku = None
            has_variations_flag = False

        rest_item_id = None
        if raw_id.startswith("v1|"):
            rest_item_id = raw_id
            parts = raw_id.split("|")
            if not legacy_id and len(parts) >= 2 and parts[1].isdigit():
                legacy_id = parts[1]
            if not variation_id and len(parts) >= 3 and parts[2] not in {"", "0"}:
                variation_id = parts[2]
        elif raw_id.isdigit() and not legacy_id:
            legacy_id = raw_id

        is_variation_group = bool(
            group_id
            or group_type == "SELLER_DEFINED_VARIATIONS"
            or has_variations_flag
        )
        return {
            "raw_id": raw_id or None,
            "rest_item_id": rest_item_id,
            "legacy_item_id": legacy_id,
            "item_group_id": str(group_id).strip() if group_id else None,
            "item_group_type": group_type,
            "variation_id": variation_id,
            "variation_sku": variation_sku,
            "is_variation_group": is_variation_group,
        }

    @classmethod
    async def get_item(cls, item_id, fieldgroups=None, *, context=None, refresh=False):
        text = str(item_id or "").strip()
        if text.isdigit():
            return await cls.get_item_by_legacy_id(text, context=context)
        outcome = await BrowseTransport.request("GET", cls._item_path(text), context=context,
                                               params={"fieldgroups": fieldgroups} if fieldgroups else None,
                                               refresh=refresh)
        return outcome.data if outcome.succeeded else None

    @classmethod
    async def get_item_by_legacy_id(cls, legacy_item_id, *, context=None):
        outcome = await BrowseTransport.request("GET", "/item/get_item_by_legacy_id", context=context,
                                               params={"legacy_item_id": legacy_item_id})
        return outcome.data if outcome.succeeded else None

    @classmethod
    async def get_items_by_item_group(cls, item_group_id, *, context=None, refresh=False):
        outcome = await BrowseTransport.request("GET", "/item/get_items_by_item_group", context=context,
                                               params={"item_group_id": item_group_id}, refresh=refresh)
        return outcome.data if outcome.succeeded else None

    @classmethod
    async def get_compatibility(cls, item_id, *, context=None):
        outcome = await BrowseTransport.request("GET", cls._item_path(item_id) + "/get_compatibility", context=context)
        return outcome.data if outcome.succeeded else None

    @classmethod
    async def get_items(cls, item_ids=None, item_group_ids=None, quantity_for_shipping_estimate=None, *, context=None):
        def identifiers(values):
            return [str(v).strip() for v in (values if isinstance(values, (list, tuple)) else str(values or "").split(",")) if str(v).strip()]
        items, groups = identifiers(item_ids), identifiers(item_group_ids)
        if items and groups:
            raise ValueError("11014: item_ids and item_group_ids cannot be used at the same time")
        if not items and not groups:
            raise ValueError("11017: item_ids or item_group_ids is required")
        if len(items) > 20:
            raise ValueError("11015: maximum number of item IDs is 20")
        if len(groups) > 10:
            raise ValueError("11016: maximum number of item group IDs is 10")
        if quantity_for_shipping_estimate is not None and (isinstance(quantity_for_shipping_estimate, bool) or not isinstance(quantity_for_shipping_estimate, int) or quantity_for_shipping_estimate <= 0):
            raise ValueError("11019: quantity_for_shipping_estimate must be a positive integer")
        params = {"item_ids" if items else "item_group_ids": ",".join(items or groups)}
        if quantity_for_shipping_estimate is not None:
            params["quantity_for_shipping_estimate"] = str(quantity_for_shipping_estimate)
        outcome = await BrowseTransport.request("GET", "/item", context=context, params=params)
        return outcome.data if outcome.succeeded else {"items": [], "retrieval_status": outcome.status.value, "api_error": outcome.error}

    @classmethod
    def escape_aspect_value(cls, val: str) -> str:
        """
        Escapes pipe '|' characters in aspect filter values with a backslash '\\|'
        per official OpenAPI spec note (e.g. 'Bed|Stü' -> 'Bed\\|Stü').
        """
        parts = val.split(r"\|")
        escaped_parts = [p.replace("|", r"\|") for p in parts]
        return r"\|".join(escaped_parts)

    @classmethod
    def validate_search_params(cls, params: Dict[str, Any]) -> List[str]:
        """
        Validates eBay Browse API search query parameters against official OpenAPI 3.1.0 specifications.
        Returns a list of error descriptions (empty list if all valid).
        """
        errors: List[str] = []
        q = params.get("q")
        cat_ids = params.get("category_ids")
        epid = params.get("epid")
        gtin = params.get("gtin")

        # 12001: Must have a valid 'q', 'category_ids', 'epid' or 'gtin'
        if not any([q, cat_ids, epid, gtin]):
            errors.append("12001: The call must have a valid 'q', 'category_ids', 'epid' or 'gtin' query parameter.")

        # Keywords mutual exclusion with epid / gtin
        if q:
            if epid or gtin:
                errors.append("When specifying keywords using the 'q' parameter, do not include an 'epid' or 'gtin' parameter value.")
            if "*" in str(q):
                errors.append("The '*' wildcard character is not allowed in the 'q' field.")
            if len(str(q)) > 100:
                errors.append(f"Strings longer than 100 characters in 'q' are truncated/invalid (current length: {len(str(q))}).")

        # Limit & Offset
        limit_val = params.get("limit")
        offset_val = params.get("offset")
        limit_int = 50
        if limit_val is not None:
            try:
                limit_int = int(limit_val)
                if limit_int < 1 or limit_int > 200:
                    errors.append(f"12006: The 'limit' value should be between 1 and 200 (inclusive), got {limit_int}.")
            except ValueError:
                errors.append("12007: The 'limit' value must be an integer value.")

        if offset_val is not None:
            try:
                offset_int = int(offset_val)
                if offset_int < 0:
                    errors.append("12004: The 'offset' value cannot be negative.")
                elif offset_int >= 10000:
                    errors.append(f"12029: The offset value ({offset_int}) must be less than 10,000.")
                elif limit_val is not None and limit_int > 0 and (offset_int % limit_int != 0):
                    errors.append(f"12515: The 'offset' value ({offset_int}) must be either zero or a multiple of the 'limit' value ({limit_int}).")
            except ValueError:
                errors.append("12005: The 'offset' value must be an integer.")

        # Charity IDs
        charity_ids = params.get("charity_ids")
        if charity_ids:
            c_list = [c.strip() for c in str(charity_ids).split(",") if c.strip()]
            if len(c_list) > 20:
                errors.append(f"12025: The 'charity_ids' field has exceeded the maximum limit of 20 ({len(c_list)} > 20).")

        # Auto-correct
        auto_correct = params.get("auto_correct")
        if auto_correct and auto_correct != "KEYWORD":
            errors.append(f"12027: The 'auto_correct' value '{auto_correct}' is invalid. Valid value is 'KEYWORD'.")

        # Aspect filter categoryId check
        aspect_filter = params.get("aspect_filter")
        if aspect_filter:
            if "categoryId:" not in str(aspect_filter):
                errors.append("12017: The 'aspect_filter' query parameter must include a categoryId.")
            elif cat_ids:
                import re
                m = re.search(r"categoryId:(\d+)", str(aspect_filter))
                if m and str(cat_ids).strip() != m.group(1):
                    errors.append(f"The category ID in 'category_ids' ({cat_ids}) and 'aspect_filter' ({m.group(1)}) must be the same.")

        return errors

    # -------------------------------------------------------------------------
    # Refinement Parsing: Category, Aspect, Condition, Buying Option Breakdown
    # -------------------------------------------------------------------------

    @classmethod
    def parse_refinements(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extracts structured refinement summaries from eBay Browse API response:
        - Aspect Refinements: e.g. {"Color": {"Black": 50, "Blue": 20}, "Brand": {"Samsung": 40}}
          Allows AI to explain to users: "50 items are Blue, 20 are Black"
        - Category Refinements: category distributions and counts
        - Condition Refinements: counts by condition (New, Used, Refurbished)
        - Buying Option Refinements: counts by buying format (Fixed Price vs Auction)
        """
        refinements: Dict[str, Any] = {
            "aspect_refinements": {},
            "category_refinements": [],
            "condition_refinements": {},
            "buying_option_refinements": {}
        }

        refinement = data.get("refinement") if isinstance(data, dict) else None
        refinement = refinement if isinstance(refinement, dict) else {}
        def objects(key):
            values = refinement.get(key)
            return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []

        aspect_dists = objects("aspectDistributions")
        for ad in aspect_dists:
            aspect_name = ad.get("localizedAspectName", "")
            vals = {}
            distributions = ad.get("aspectValueDistributions")
            for av in distributions if isinstance(distributions, list) else []:
                if not isinstance(av, dict):
                    continue
                val_name = av.get("localizedAspectValue", "")
                cnt = av.get("matchCount", 0)
                if val_name:
                    vals[val_name] = cnt
            if aspect_name and vals:
                refinements["aspect_refinements"][aspect_name] = vals

        cat_dists = objects("categoryDistributions")
        for cd in cat_dists:
            refinements["category_refinements"].append({
                "category_id": cd.get("categoryId"),
                "category_name": cd.get("categoryName"),
                "match_count": cd.get("matchCount", 0)
            })

        cond_dists = objects("conditionDistributions")
        for cond in cond_dists:
            c_name = cond.get("condition", "")
            c_id = cond.get("conditionId", "")
            cnt = cond.get("matchCount", 0)
            refinements["condition_refinements"][c_name or c_id] = cnt

        buy_dists = objects("buyingOptionDistributions")
        for bo in buy_dists:
            opt = bo.get("buyingOption", "")
            cnt = bo.get("matchCount", 0)
            refinements["buying_option_refinements"][opt] = cnt

        return refinements

