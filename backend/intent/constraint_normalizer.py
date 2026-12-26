from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field

class ConstraintItem(BaseModel):
    """Canonical representation of an individual constraint."""
    field: str = Field(..., description="Target attribute: price, color, shoe_size, condition, etc.")
    operator: str = Field("eq", description="lte, gte, eq, in, contains")
    value: Any = Field(..., description="Target value for the constraint")
    currency: Optional[str] = Field("USD", description="Currency code for monetary fields")
    unit: Optional[str] = Field(None, description="Unit e.g. GB, TB, inch")

class SortSpec(BaseModel):
    """Canonical representation of search result ordering."""
    field: str = Field("price", description="Ordering key: price, newly_listed, distance, best_match")
    direction: str = Field("ascending", description="ascending or descending")

class CanonicalIntent(BaseModel):
    """
    Canonical request contract for eBay shopping intent.
    Separates user intent parsing from eBay API compilation and URL building.
    """
    query: str = Field(..., description="Cleaned core keyword search query")
    marketplace: str = Field("EBAY_US", description="eBay marketplace identifier e.g. EBAY_US, EBAY_GB")
    category_id: Optional[str] = Field(None, description="Resolved category ID e.g. 93427 for shoes")
    category_name: Optional[str] = Field(None, description="Resolved human-readable category name")
    constraints: List[ConstraintItem] = Field(default_factory=list, description="List of atomic constraints")
    sort: Optional[SortSpec] = Field(None, description="Explicit sorting preference")
    action: Optional[str] = Field("search", description="Requested action: search, open_item, etc.")

    def get_constraint(self, field: str) -> Optional[ConstraintItem]:
        for c in self.constraints:
            if c.field.lower() == field.lower():
                return c
        return None

    def get_constraints_by_field(self, field: str) -> List[ConstraintItem]:
        return [c for c in self.constraints if c.field.lower() == field.lower()]

    def to_legacy_dict(self) -> Dict[str, Any]:
        """Converts canonical intent into legacy flat dictionary for backward compatibility."""
        legacy: Dict[str, Any] = {
            "search_query": self.query,
            "query": self.query,
            "marketplace": self.marketplace,
            "category_id": self.category_id,
            "category_name": self.category_name,
            "aspect_filters": {},
            "delivery_options": [],
        }

        for c in self.constraints:
            f = c.field.lower()
            if f == "price":
                if c.operator == "lte":
                    legacy["price_max"] = float(c.value)
                elif c.operator == "gte":
                    legacy["price_min"] = float(c.value)
                elif c.operator == "eq":
                    legacy["price_max"] = float(c.value)
                    legacy["price_min"] = float(c.value)
                if c.currency:
                    legacy["currency"] = c.currency
            elif f in {"condition", "conditions"}:
                cond_val = c.value if isinstance(c.value, list) else [str(c.value)]
                legacy["conditions"] = cond_val
            elif f in {"buying_option", "buying_format"}:
                legacy["buying_option"] = str(c.value).upper()
            elif f in {"delivery", "shipping", "free_shipping"}:
                legacy.setdefault("delivery_options", []).append("Free Shipping")
                legacy["free_shipping"] = True
            elif f in {"location", "item_location"}:
                legacy["item_location"] = str(c.value)
            elif f in {"sold_items", "sold"}:
                legacy["sold_items"] = bool(c.value)
            elif f in {"completed_items", "completed"}:
                legacy["completed_items"] = bool(c.value)
            elif f in {"psa_vault", "vault"}:
                legacy["psa_vault"] = bool(c.value)
            elif f in {"free_returns"}:
                legacy["free_returns"] = bool(c.value)
            elif f in {"returns_accepted"}:
                legacy["returns_accepted"] = bool(c.value)
            elif f in {"benefits_charity", "charity"}:
                legacy["benefits_charity"] = bool(c.value)
            else:
                # Dynamic Taxonomy-Aware Aspect Resolution
                resolved_name = None
                if self.category_id:
                    try:
                        from backend.ebay.aspect_discovery import AspectDiscovery
                        resolved_name = AspectDiscovery.resolve_canonical_aspect_name_sync(str(self.category_id), c.field)
                    except Exception:
                        resolved_name = None

                if not resolved_name:
                    resolved_name = c.field if any(ch.isupper() for ch in c.field) else c.field.replace("_", " ").title()
                    FALLBACK_CANONICAL = {
                        "shoe_size": "US Shoe Size",
                        "ram": "RAM Size",
                        "ram_size": "RAM Size",
                        "ssd": "SSD Capacity",
                        "ssd_capacity": "SSD Capacity",
                        "screen": "Screen Size",
                        "screen_size": "Screen Size",
                        "activity": "Performance/Activity",
                        "performance_activity": "Performance/Activity",
                    }
                    resolved_name = FALLBACK_CANONICAL.get(f, resolved_name)

                val_str = str(c.value)
                if c.unit and not val_str.lower().endswith(c.unit.lower()):
                    val_str = f"{val_str} {c.unit}"
                legacy["aspect_filters"][resolved_name] = [val_str]

        if self.sort:
            if self.sort.field.lower() == "price":
                legacy["sort"] = "price" if self.sort.direction == "ascending" else "-price"
                legacy["price_preference"] = "reasonable" if self.sort.direction == "ascending" else "premium"
            elif self.sort.field.lower() in {"newly_listed", "newest"}:
                legacy["sort"] = "newlyListed"

        return legacy

    @classmethod
    def from_legacy_dict(cls, data: Dict[str, Any]) -> "CanonicalIntent":
        """Builds a CanonicalIntent from existing parser legacy output."""
        q = data.get("search_query") or data.get("query") or ""
        cat_id = data.get("category_id")
        cat_name = data.get("category_name")
        constraints: List[ConstraintItem] = []

        # Price
        if data.get("price_max") is not None:
            constraints.append(ConstraintItem(
                field="price",
                operator="lte",
                value=float(data["price_max"]),
                currency=data.get("currency", "USD")
            ))
        if data.get("price_min") is not None:
            constraints.append(ConstraintItem(
                field="price",
                operator="gte",
                value=float(data["price_min"]),
                currency=data.get("currency", "USD")
            ))

        # Conditions
        conds = data.get("conditions")
        if conds:
            constraints.append(ConstraintItem(
                field="condition",
                operator="in" if isinstance(conds, list) else "eq",
                value=conds
            ))

        # Buying option
        if data.get("buying_option"):
            constraints.append(ConstraintItem(
                field="buying_option",
                operator="eq",
                value=str(data["buying_option"]).upper()
            ))

        # Delivery options
        deliv = data.get("delivery_options") or []
        if isinstance(deliv, str):
            deliv = [deliv]
        for d in deliv:
            if "free" in str(d).lower():
                constraints.append(ConstraintItem(field="delivery", operator="eq", value="Free Shipping"))

        # Item location
        if data.get("item_location"):
            constraints.append(ConstraintItem(field="item_location", operator="eq", value=str(data["item_location"])))

        # Standard toggles
        if data.get("sold_items"):
            constraints.append(ConstraintItem(field="sold_items", operator="eq", value=True))
        if data.get("completed_items"):
            constraints.append(ConstraintItem(field="completed_items", operator="eq", value=True))
        if data.get("psa_vault"):
            constraints.append(ConstraintItem(field="psa_vault", operator="eq", value=True))
        if data.get("free_returns"):
            constraints.append(ConstraintItem(field="free_returns", operator="eq", value=True))
        if data.get("returns_accepted"):
            constraints.append(ConstraintItem(field="returns_accepted", operator="eq", value=True))
        if data.get("benefits_charity"):
            constraints.append(ConstraintItem(field="benefits_charity", operator="eq", value=True))

        # Aspect filters (Category-Aware Dynamic Grounding: preserve exact canonical aspect names)
        aspects = data.get("aspect_filters", {})
        if isinstance(aspects, dict):
            for ak, av in aspects.items():
                val = av[0] if isinstance(av, list) and av else av
                ak_clean = str(ak).strip()
                if not ak_clean:
                    continue
                # Do NOT mangle the aspect name into generic ambiguous slugs.
                # Maintain the canonical aspect name (e.g. 'RAM Size', 'SSD Capacity', 'Screen Size', 'US Shoe Size').
                constraints.append(ConstraintItem(
                    field=ak_clean,
                    operator="eq",
                    value=val
                ))

        # Sort
        sort_spec = None
        s_val = data.get("sort")
        if s_val == "price" or data.get("price_preference") == "reasonable":
            sort_spec = SortSpec(field="price", direction="ascending")
        elif s_val in {"-price", "highest"} or data.get("price_preference") == "premium":
            sort_spec = SortSpec(field="price", direction="descending")
        elif s_val in {"newly_listed", "newlyListed", "newest"}:
            sort_spec = SortSpec(field="newly_listed", direction="descending")

        return cls(
            query=q,
            marketplace=data.get("marketplace", "EBAY_US"),
            category_id=cat_id,
            category_name=cat_name,
            constraints=constraints,
            sort=sort_spec,
            action=data.get("action", "search")
        )

class ConstraintNormalizer:
    """Normalizes unstructured candidate inputs into typed CanonicalIntent objects."""

    @classmethod
    def normalize(cls, raw_dict: Dict[str, Any]) -> CanonicalIntent:
        if isinstance(raw_dict, CanonicalIntent):
            return raw_dict
        return CanonicalIntent.from_legacy_dict(raw_dict)
