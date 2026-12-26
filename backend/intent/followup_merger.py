from typing import Any, Dict, Optional
from backend.intent.constraint_normalizer import CanonicalIntent, ConstraintItem, SortSpec

class FollowupMerger:
    """
    Merges conversational followup constraints into current canonical session intent.
    Preserves historical constraints while accurately overriding or extending specific fields.
    """

    @classmethod
    def _resolve_canonical_size_field(cls, category_id: Optional[str], category_name: Optional[str], query: Optional[str]) -> str:
        """Dynamically resolve canonical size attribute field from category and query context."""
        context_str = f"{category_name or ''} {query or ''}".lower()
        if any(w in context_str for w in ("shoe", "sneaker", "footwear", "boot", "cleat", "sandal", "heel")):
            return "shoe_size"
        if any(w in context_str for w in ("dress", "shirt", "jacket", "coat", "pants", "clothing", "apparel", "suit")):
            return "clothing_size"
        if any(w in context_str for w in ("ring", "jewelry")):
            return "ring_size"
        return "size"

    @classmethod
    def merge(cls, base_intent: CanonicalIntent, followup_intent: CanonicalIntent) -> CanonicalIntent:
        """Merges new followup constraints into the active base intent."""
        query = base_intent.query
        modifier_prefixes = ("only", "in", "with", "for", "size", "color", "colour", "under", "above", "make", "sort", "below")
        is_modifier = any(followup_intent.query.lower().startswith(p) for p in modifier_prefixes) or bool(followup_intent.constraints)
        if followup_intent.query and not is_modifier and len(followup_intent.query.split()) > 1:
            query = followup_intent.query

        category_id = followup_intent.category_id or base_intent.category_id
        category_name = followup_intent.category_name or base_intent.category_name
        sort = followup_intent.sort or base_intent.sort

        # Constraint merging by field
        merged_constraints: Dict[str, ConstraintItem] = {}
        for c in base_intent.constraints:
            key = f"{c.field}:{c.operator}"
            merged_constraints[key] = c

        SINGLE_VALUED_FIELDS = {"brand", "condition", "shoe_size", "ram", "ssd", "storage", "gpu_model", "color"}

        for c in followup_intent.constraints:
            field = str(c.field).strip()
            eff_field = field.lower()
            # If context provides specific sizing taxonomy, map to canonical size field
            if eff_field == "size":
                target_size_field = cls._resolve_canonical_size_field(category_id, category_name, base_intent.query)
                if target_size_field != "size":
                    field = target_size_field
                    c = ConstraintItem(field=target_size_field, operator=c.operator, value=c.value, currency=c.currency, unit=c.unit)
            if field in SINGLE_VALUED_FIELDS:
                for old_k in list(merged_constraints.keys()):
                    if old_k.startswith(f"{field}:"):
                        del merged_constraints[old_k]
            key = f"{field}:{c.operator}"
            # Overwrite or add
            merged_constraints[key] = c

        return CanonicalIntent(
            query=query,
            marketplace=followup_intent.marketplace or base_intent.marketplace,
            category_id=category_id,
            category_name=category_name,
            constraints=list(merged_constraints.values()),
            sort=sort,
            action=followup_intent.action or base_intent.action,
        )
