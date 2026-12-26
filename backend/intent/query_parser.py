from typing import Any, Dict, Optional
from artemis.ai.constraint_parser import ConstraintParser
from backend.intent.constraint_normalizer import CanonicalIntent, ConstraintNormalizer

class QueryParser:
    """
    Parses conversational user inputs and outputs canonical intent objects.
    Does NOT produce eBay API parameters or URLs directly.
    """

    @classmethod
    async def parse_intent(cls, prompt: str) -> CanonicalIntent:
        """Parses speech or text input into a typed CanonicalIntent object."""
        raw_constraints = await ConstraintParser.parse(prompt)
        return ConstraintNormalizer.normalize(raw_constraints)

    @classmethod
    def parse_deterministic(cls, prompt: str) -> CanonicalIntent:
        """Synchronous deterministic parsing using rule-based heuristics."""
        raw_constraints = ConstraintParser._deterministic_fallback(prompt)
        return ConstraintNormalizer.normalize(raw_constraints)
