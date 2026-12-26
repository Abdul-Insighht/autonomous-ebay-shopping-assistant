from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from backend.intent.constraint_normalizer import CanonicalIntent, ConstraintItem
from backend.filters.capability_registry import CapabilityRegistry, FilterFamily
from backend.ebay.aspect_discovery import AspectDiscovery

class ValidatedConstraint(BaseModel):
    constraint: ConstraintItem
    family: FilterFamily
    target_param: str
    is_supported: bool
    canonical_key: str
    details: str

class CompatibilityValidationResult(BaseModel):
    category_id: Optional[str]
    is_category_supported: bool
    validated_constraints: List[ValidatedConstraint]
    unsupported_constraints: List[ConstraintItem]

class CompatibilityValidator:
    """
    Validates canonical constraints against eBay Browse API capabilities
    and dynamic category aspects before compiling parameters.
    Guarantees unavailable capabilities are never fabricated or silently dropped.
    """

    @classmethod
    async def validate(
        cls,
        intent: CanonicalIntent,
        category_id: Optional[str] = None
    ) -> CompatibilityValidationResult:
        cat_id = category_id or intent.category_id
        validated: List[ValidatedConstraint] = []
        unsupported: List[ConstraintItem] = []

        for c in intent.constraints:
            f = c.field.lower()

            # 1. Price field filter
            if f == "price":
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="price",
                    details=f"Price range filter: operator={c.operator}, value={c.value} {c.currency or 'USD'}"
                ))

            # 2. Condition field filter
            elif f in {"condition", "conditions"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="conditions",
                    details=f"Item condition filter: {c.value}"
                ))

            # 3. Buying option field filter
            elif f in {"buying_option", "buying_format"}:
                opt = str(c.value).upper()
                is_supp = opt in CapabilityRegistry.FIELD_FILTERS["buying_option"]["allowed"]
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=is_supp,
                    canonical_key="buyingOptions",
                    details=f"buyingOptions:{{{opt}}}"
                ))

            # 4. Delivery field filter
            elif f in {"delivery", "shipping", "free_shipping"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="maxDeliveryCost",
                    details="maxDeliveryCost:0"
                ))

            # 5. Item location field filter
            elif f in {"location", "item_location"}:
                loc_clean = str(c.value).lower()
                country_code = CapabilityRegistry.FIELD_FILTERS["item_location"]["country_codes"].get(loc_clean)
                if country_code:
                    validated.append(ValidatedConstraint(
                        constraint=c,
                        family=FilterFamily.FIELD_FILTER,
                        target_param="filter",
                        is_supported=True,
                        canonical_key="itemLocationCountry",
                        details=f"itemLocationCountry:{country_code}"
                    ))
                else:
                    unsupported.append(c)
                    validated.append(ValidatedConstraint(
                        constraint=c,
                        family=FilterFamily.UNSUPPORTED,
                        target_param="none",
                        is_supported=False,
                        canonical_key=c.field,
                        details=f"Location '{c.value}' not in standard country codes; requires native UI/region resolution"
                    ))

            # 6. Returns Accepted field filter
            elif f in {"returns_accepted", "returns", "return_policy"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="returnsAccepted",
                    details="returnsAccepted:true"
                ))

            # 7. Seller restriction field filter
            elif f in {"seller", "sellers"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="sellers",
                    details=f"sellers:{{{c.value}}}"
                ))

            elif f in {"exclude_seller", "exclude_sellers"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.FIELD_FILTER,
                    target_param="filter",
                    is_supported=True,
                    canonical_key="excludeSellers",
                    details=f"excludeSellers:{{{c.value}}}"
                ))

            # 7B. Automotive Vehicle Fitment constraint
            elif f in {"vehicle", "compatibility", "vehicle_compatibility", "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_trim", "vehicle_engine"}:
                validated.append(ValidatedConstraint(
                    constraint=c,
                    family=FilterFamily.LOCAL_FILTER,
                    target_param="check_compatibility",
                    is_supported=True,
                    canonical_key="vehicle_compatibility",
                    details=f"Automotive fitment verification via Browse check_compatibility: {c.field}={c.value}"
                ))

            # 8. Category Aspect filter (Shoe Size, Color, Activity, RAM, Storage, etc.)
            else:
                aspect_name = None
                if cat_id:
                    aspect_name = await AspectDiscovery.resolve_canonical_aspect_name(cat_id, c.field, intent.marketplace)

                if aspect_name:
                    validated.append(ValidatedConstraint(
                        constraint=c,
                        family=FilterFamily.ASPECT_FILTER,
                        target_param="aspect_filter",
                        is_supported=True,
                        canonical_key=aspect_name,
                        details=f"Discovered category aspect '{aspect_name}': {{{c.value}}}"
                    ))
                else:
                    # Not an API-supported aspect for this category
                    # Check if verifiable locally
                    if f in CapabilityRegistry.LOCAL_VERIFIABLE_FIELDS:
                        validated.append(ValidatedConstraint(
                            constraint=c,
                            family=FilterFamily.LOCAL_FILTER,
                            target_param="local_verifier",
                            is_supported=True,
                            canonical_key=c.field,
                            details=f"Local Python inspection: {c.field}={c.value}"
                        ))
                    else:
                        # Unsupported constraint: must be tracked explicitly
                        unsupported.append(c)
                        validated.append(ValidatedConstraint(
                            constraint=c,
                            family=FilterFamily.UNSUPPORTED,
                            target_param="none",
                            is_supported=False,
                            canonical_key=c.field,
                            details=f"Constraint '{c.field}' is not supported by category {cat_id or 'unknown'}"
                        ))

        return CompatibilityValidationResult(
            category_id=cat_id,
            is_category_supported=cat_id is not None,
            validated_constraints=validated,
            unsupported_constraints=unsupported,
        )
