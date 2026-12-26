from typing import Dict, List, Optional
from backend.intent.constraint_normalizer import CanonicalIntent
from backend.filters.compatibility_validator import CompatibilityValidationResult
from backend.filters.capability_registry import FilterFamily

class AspectFilterCompiler:
    """Compiles discovered category aspects into eBay Browse API 'aspect_filter' parameter."""

    @classmethod
    def compile(cls, validation_result: CompatibilityValidationResult) -> Optional[str]:
        cat_id = validation_result.category_id
        if not cat_id:
            return None

        aspect_clauses: Dict[str, List[str]] = {}
        for vc in validation_result.validated_constraints:
            if vc.family == FilterFamily.ASPECT_FILTER and vc.is_supported:
                aspect_name = vc.canonical_key
                val_str = str(vc.constraint.value)
                aspect_clauses.setdefault(aspect_name, []).append(val_str)

        if not aspect_clauses:
            return None

        parts = [f"categoryId:{cat_id}"]
        for name, vals in aspect_clauses.items():
            joined_vals = "|".join(vals)
            parts.append(f"{name}:{{{joined_vals}}}")

        return ",".join(parts)
