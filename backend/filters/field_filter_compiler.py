from typing import Any, Dict, List, Optional
from backend.intent.constraint_normalizer import CanonicalIntent, ConstraintItem
from backend.filters.capability_registry import CapabilityRegistry

class FieldFilterCompiler:
    """Compiles canonical field constraints into eBay Browse API 'filter' parameter."""

    @classmethod
    def _infer_currency(cls, marketplace: Optional[str]) -> str:
        if not marketplace:
            return "USD"
        m_map = {
            "EBAY_US": "USD", "EBAY_GB": "GBP", "EBAY_DE": "EUR", "EBAY_AU": "AUD",
            "EBAY_CA": "CAD", "EBAY_FR": "EUR", "EBAY_IT": "EUR", "EBAY_ES": "EUR",
            "EBAY_JP": "JPY", "EBAY_IN": "INR", "EBAY_NL": "EUR", "EBAY_BE": "EUR",
            "EBAY_AT": "EUR", "EBAY_CH": "CHF", "EBAY_IE": "EUR", "EBAY_PL": "PLN",
            "EBAY_SG": "SGD", "EBAY_MY": "MYR", "EBAY_PH": "PHP", "EBAY_HK": "HKD"
        }
        return m_map.get(str(marketplace).upper(), "USD")

    @classmethod
    def compile(cls, intent: CanonicalIntent) -> Optional[str]:
        parts: List[str] = []

        # 1. Price
        p_min = None
        p_max = None
        currency = getattr(intent, "currency", None) or cls._infer_currency(getattr(intent, "marketplace", None))
        for c in intent.constraints:
            if c.field.lower() == "price":
                if c.operator == "lte":
                    p_max = c.value
                elif c.operator == "gte":
                    p_min = c.value
                elif c.operator == "eq":
                    p_min = c.value
                    p_max = c.value
                if c.currency:
                    currency = c.currency

        if p_min is not None and p_max is not None:
            parts.append(f"price:[{p_min}..{p_max}],priceCurrency:{currency}")
        elif p_max is not None:
            parts.append(f"price:[..{p_max}],priceCurrency:{currency}")
        elif p_min is not None:
            parts.append(f"price:[{p_min}..],priceCurrency:{currency}")

        # 2. Condition
        cond_ids = []
        for c in intent.constraints:
            if c.field.lower() in {"condition", "conditions"}:
                vals = c.value if isinstance(c.value, list) else [c.value]
                for v in vals:
                    cid = CapabilityRegistry.get_condition_id(str(v))
                    if cid and cid not in cond_ids:
                        cond_ids.append(cid)
        if cond_ids:
            parts.append(f"conditions:{{{ '|'.join(cond_ids) }}}")

        # 3. Buying Option
        for c in intent.constraints:
            if c.field.lower() in {"buying_option", "buying_format"}:
                opt = str(c.value).upper()
                if opt in CapabilityRegistry.FIELD_FILTERS["buying_option"]["allowed"]:
                    parts.append(f"buyingOptions:{{{opt}}}")
                break

        # 4. Delivery / Free Shipping
        for c in intent.constraints:
            if c.field.lower() in {"delivery", "shipping", "free_shipping"}:
                parts.append("maxDeliveryCost:0")
                break

        # 5. Item Location
        for c in intent.constraints:
            if c.field.lower() in {"location", "item_location"}:
                loc_clean = str(c.value).lower()
                country = CapabilityRegistry.FIELD_FILTERS["item_location"]["country_codes"].get(loc_clean, "US")
                parts.append(f"itemLocationCountry:{country}")
                break

        # 6. Returns Accepted
        for c in intent.constraints:
            if c.field.lower() in {"returns_accepted", "returns", "return_policy"}:
                if c.value is True or str(c.value).lower() in {"true", "accepted", "yes", "free"}:
                    parts.append("returnsAccepted:true")
                    break

        # 7. Sellers (Inclusion / Exclusion)
        for c in intent.constraints:
            f = c.field.lower()
            if f in {"seller", "sellers"}:
                seller_str = str(c.value).strip()
                parts.append(f"sellers:{{{seller_str}}}")
                break
            elif f in {"exclude_seller", "exclude_sellers"}:
                seller_str = str(c.value).strip()
                parts.append(f"excludeSellers:{{{seller_str}}}")
                break

        # 8. Bid Count (Auctions)
        for c in intent.constraints:
            f = c.field.lower()
            if f in {"bid_count", "bids", "bidcount"}:
                if isinstance(c.value, dict):
                    b_min = c.value.get("min", "")
                    b_max = c.value.get("max", "")
                    parts.append(f"bidCount:[{b_min}..{b_max}]")
                elif c.operator == "lte":
                    parts.append(f"bidCount:[..{c.value}]")
                elif c.operator == "gte":
                    parts.append(f"bidCount:[{c.value}..]")
                else:
                    parts.append(f"bidCount:[..{c.value}]")
                break

        # 9. Search In Description
        for c in intent.constraints:
            if c.field.lower() in {"search_in_description", "search_description"}:
                if c.value is True or str(c.value).lower() in {"true", "yes", "1"}:
                    parts.append("searchInDescription:true")
                break

        # 10. Charity Only
        for c in intent.constraints:
            if c.field.lower() in {"charity_only", "charity", "benefits_charity"}:
                if c.value is True or str(c.value).lower() in {"true", "yes", "1"}:
                    parts.append("charityOnly:true")
                break

        # 11. Seller Account Types (INDIVIDUAL or BUSINESS)
        for c in intent.constraints:
            if c.field.lower() in {"seller_account_types", "seller_account", "account_type"}:
                val = str(c.value).upper()
                if val in {"INDIVIDUAL", "BUSINESS"}:
                    parts.append(f"sellerAccountTypes:{{{val}}}")
                break

        # 12. Qualified Programs (Authenticity Guarantee, eBay Plus)
        for c in intent.constraints:
            if c.field.lower() in {"qualified_programs", "authenticity_guarantee", "ebay_plus", "program"}:
                prog = str(c.value).upper()
                if "AUTHENTICITY" in prog:
                    parts.append("qualifiedPrograms:{AUTHENTICITY_GUARANTEE}")
                elif "PLUS" in prog:
                    parts.append("qualifiedPrograms:{EBAY_PLUS}")
                else:
                    parts.append(f"qualifiedPrograms:{{{prog}}}")
                break

        # 13. Exclude Categories
        for c in intent.constraints:
            if c.field.lower() in {"exclude_category_ids", "exclude_categories", "exclude_category"}:
                cats = c.value if isinstance(c.value, list) else [c.value]
                joined = "|".join(str(cat).strip() for cat in cats)
                parts.append(f"excludeCategoryIds:{{{joined}}}")
                break

        # 14. Delivery Postal Code & Country
        for c in intent.constraints:
            f = c.field.lower()
            if f in {"delivery_postal_code", "delivery_zip", "postal_code"}:
                parts.append(f"deliveryPostalCode:{c.value}")
            elif f in {"delivery_country"}:
                parts.append(f"deliveryCountry:{c.value}")
            elif f in {"delivery_options"}:
                parts.append(f"deliveryOptions:{{{c.value}}}")

        # 15. Priority Listing
        for c in intent.constraints:
            if c.field.lower() in {"priority_listing", "priority"}:
                if c.value is True or str(c.value).lower() in {"true", "yes"}:
                    parts.append("priorityListing:{true}")
                break

        # 16. Payment Methods
        for c in intent.constraints:
            if c.field.lower() in {"payment_methods", "payment_method", "payment"}:
                pay = str(c.value).upper()
                parts.append(f"paymentMethods:{{{pay}}}")
                break

        if not parts:
            return None
        return ",".join(parts)
