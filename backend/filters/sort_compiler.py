from typing import Optional
from backend.intent.constraint_normalizer import CanonicalIntent, SortSpec
from backend.filters.capability_registry import CapabilityRegistry

class SortCompiler:
    """Compiles canonical sort specifications into official eBay Browse API 'sort' parameter."""

    @classmethod
    def compile(cls, intent: CanonicalIntent) -> Optional[str]:
        if not intent.sort:
            return None
        return CapabilityRegistry.get_sort_value(intent.sort.field, intent.sort.direction)
