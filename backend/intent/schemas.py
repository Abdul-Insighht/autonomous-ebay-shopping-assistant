"""Universal Shopping Intent & Requirement Schemas.

Pure Pydantic models for Universal Natural Language Understanding (Layer 1).
Does not assume or hardcode any category, aspect, or brand definitions.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ShoppingIntentType(str, Enum):
    PRODUCT_DISCOVERY = "product_discovery"
    SPECIFICATION_REFINEMENT = "specification_refinement"
    PRODUCT_COMPARISON = "product_comparison"
    BRAND_FILTERING = "brand_filtering"
    BUDGET_UPDATE = "budget_update"
    ORDINAL_ACTION = "ordinal_action"
    GENERAL_INQUIRY = "general_inquiry"


class RequirementNature(str, Enum):
    HARD_CONSTRAINT = "hard_constraint"  # Must match (e.g. under $50, 16GB RAM, 2 slices)
    SOFT_PREFERENCE = "soft_preference"  # Nice to have (e.g. durable, stylish, lightweight)


class ShoppingRequirement(BaseModel):
    raw_text: str = Field(..., description="Verbatim text from user turn")
    semantic_concept: str = Field(..., description="Normalized semantic field name (e.g. slices, ram, size, color, condition)")
    extracted_value: Any = Field(..., description="Extracted value (e.g. 2, 16GB, New, Blue)")
    unit: Optional[str] = Field(None, description="Optional unit (e.g. GB, in, W, V, lbs)")
    nature: RequirementNature = RequirementNature.HARD_CONSTRAINT


class UniversalShoppingIntent(BaseModel):
    raw_query: str
    product_query: str = Field(..., description="Clean core product noun phrase preserving critical type adjectives (e.g. 'toaster', 'gaming laptop', 'wireless headphones')")
    intent: ShoppingIntentType = ShoppingIntentType.PRODUCT_DISCOVERY
    price_min: Optional[float] = None
    price_max: Optional[float] = None
    currency: str = "USD"
    brand_preference: Optional[List[str]] = None
    condition_preference: Optional[List[str]] = None
    usage_context: Optional[str] = None  # e.g. "everyday use", "for travel", "programming"
    quality_preference: Optional[str] = None  # e.g. "durable", "premium", "compact"
    hard_constraints: Dict[str, Any] = Field(default_factory=dict)
    soft_preferences: List[str] = Field(default_factory=list)
    requirements: List[ShoppingRequirement] = Field(default_factory=list)
    raw_aspects: Dict[str, Any] = Field(default_factory=dict)
    buying_option: Optional[str] = None
    delivery_options: List[str] = Field(default_factory=list)
    item_location: Optional[str] = None
    source: str = "llm_universal"

    def to_legacy_dict(self) -> Dict[str, Any]:
        """Backward-compatible mapping to legacy pipeline constraint dictionary."""
        d: Dict[str, Any] = {
            "search_query": self.product_query,
            "raw_query": self.raw_query,
            "price_min": self.price_min,
            "price_max": self.price_max,
            "currency": self.currency,
            "conditions": self.condition_preference or [],
            "aspect_filters": dict(self.raw_aspects),
            "buying_option": self.buying_option,
            "delivery_options": list(self.delivery_options),
            "item_location": self.item_location,
            "source": self.source,
            "usage_context": self.usage_context,
            "quality_preference": self.quality_preference,
            "soft_preferences": list(self.soft_preferences),
            "intent": self.intent.value,
        }
        if self.brand_preference:
            d["brand"] = self.brand_preference
            d.setdefault("aspect_filters", {})["Brand"] = self.brand_preference
        return d

