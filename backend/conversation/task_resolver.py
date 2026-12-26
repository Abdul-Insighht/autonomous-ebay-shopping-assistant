"""Task Resolver and Context Resolver.

Decides the lifecycle action for incoming user queries across multi-turn,
multi-product conversations:
- CONTINUE_TASK: Refinement, comparison, or spec questions on the active task.
- RESTORE_TASK: Returning to a previously paused task (with ambiguity checks).
- CREATE_TASK: Starting a distinct product/category search across arbitrary categories.
- UPDATE_INTENT: Transitioning from exploratory browsing to active purchase intent.
- CLARIFY: Resolving ambiguous task restoration targets before switching context.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from backend.ebay.category_resolver import CategoryResolver


class TaskResolutionAction(str, Enum):
    CREATE_TASK = "CREATE_TASK"
    CONTINUE_TASK = "CONTINUE_TASK"
    RESTORE_TASK = "RESTORE_TASK"
    UPDATE_INTENT = "UPDATE_INTENT"
    CLARIFY = "CLARIFY"


@dataclass
class TaskResolution:
    action: TaskResolutionAction
    target_task_id: Optional[str] = None
    category_id: Optional[str] = None
    category_name: Optional[str] = None
    search_query: Optional[str] = None
    intent: str = "product_discovery"
    purchase_stage: str = "exploring"
    extracted_budget: Optional[float] = None
    extracted_requirements: Dict[str, Any] = field(default_factory=dict)
    comparison_indexes: List[int] = field(default_factory=list)
    reason: str = ""
    should_pause_current: bool = False
    product_head: Optional[str] = None
    intended_use: Optional[str] = None
    functional_requirement: Optional[str] = None
    environmental_context: Optional[str] = None
    product_subtype: Optional[str] = None
    subtype_resolved: Optional[bool] = None
    budget_min: Optional[float] = None
    budget_max: Optional[float] = None
    exclusions: List[Dict[str, Any]] = field(default_factory=list)
    ambiguous_candidates: List[Dict[str, Any]] = field(default_factory=list)
    clarification_question: Optional[str] = None
    filter_ast: Optional[Dict[str, Any]] = None
    removed_fields: List[str] = field(default_factory=list)
    clear_all_filters: bool = False


class TaskResolver:
    """Universal Context and Task Resolver for Multi-Task Conversations."""

    # Patterns indicating return to a previous task (stop before conjunction/refinement clauses)
    RETURN_PATTERNS = [
        re.compile(
            r"\b(?:let'?s\s+)?(?:go\s+)?back\s+to\s+(?:the\s+|my\s+|our\s+)?"
            r"([a-zA-Z0-9\s\-']+?)"
            r"(?=(?:\s+(?:and|with|under|below|at|for|where|which|what|can|show|did|make|increase|decrease|to\s+\$)\b|[.,?!]|$))",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:return|switch\s+back|restore|reopen)\s+to\s+(?:the\s+|my\s+|our\s+)?"
            r"([a-zA-Z0-9\s\-']+?)"
            r"(?=(?:\s+(?:and|with|under|below|at|for|where|which|what|can|show|did|make|increase|decrease|to\s+\$)\b|[.,?!]|$))",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:restore|reopen)\s+(?:the\s+|my\s+|our\s+)?"
            r"([a-zA-Z0-9\s\-']+?)"
            r"(?=(?:\s+(?:and|with|under|below|at|for|where|which|what|can|show|did|make|increase|decrease|to\s+\$)\b|[.,?!]|$))",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bwhat\s+about\s+(?:the\s+|my\s+|our\s+)?([a-zA-Z0-9\s\-']+?)\s+"
            r"(?:we\s+looked\s+at|you\s+recommended|earlier|before)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:which|what)\s+([a-zA-Z0-9\s\-']+?)\s+did\s+you\s+recommend\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bcontinue\s+with\s+(?:the\s+|my\s+|our\s+)?"
            r"([a-zA-Z0-9\s\-']+?)"
            r"(?=(?:\s+(?:and|with|under|below|for)\b|[.,?!]|$))",
            re.IGNORECASE,
        ),
    ]

    # Explicit purchase intent upgrades
    PURCHASE_INTENT_PATTERNS = [
        re.compile(r"\b(?:i\s+)?actually\s+want\s+to\s+buy\b", re.IGNORECASE),
        re.compile(r"\b(?:ready\s+to\s+(?:buy|purchase)|want\s+to\s+purchase)\b", re.IGNORECASE),
        re.compile(r"\bi\s+(?:want|need)\s+to\s+buy\s+one\b", re.IGNORECASE),
        re.compile(r"\bi'?ll\s+take\s+(?:it|one|this)\b", re.IGNORECASE),
        re.compile(r"\bhelp\s+me\s+buy\b", re.IGNORECASE),
    ]

    # Exploratory browsing signals
    EXPLORATION_PATTERNS = [
        re.compile(r"\b(?:just\s+exploring|just\s+looking|just\s+browsing)\b", re.IGNORECASE),
        re.compile(r"\bshow\s+me\s+some\s+budget\b", re.IGNORECASE),
        re.compile(r"\bwhat\s+are\s+the\s+latest\b", re.IGNORECASE),
    ]

    # Diverse natural-language new-objective starters (note: longest/'an' before 'a' to avoid 'n ' slicing)
    NEW_CATEGORY_INDICATORS = [
        re.compile(
            r"\b(?:now\s+|also\s+)?i\s+(?:also\s+)?(?:want|need|would\s+like|'d\s+like)\s+"
            r"(?:to\s+(?:buy|find|look\s+for|search\s+for|get|purchase)\s+)?"
            r"(?:another\s+|other\s+)?(?:an\b|a\b|some\b)?\s*([a-zA-Z0-9\s\-']+?)(?:\s+too\b|[.?!]|$)",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:now\s+show\s+me|also\s+show\s+me|also\s+find(?:\s+me)?|now\s+find(?:\s+me)?|"
            r"find(?:\s+me)?|get(?:\s+me)?|show(?:\s+me)?|search\s+for|looking\s+for|switch\s+to|move\s+to)\s+"
            r"(?:another\s+|other\s+)?(?:an\b|a\b|some\b)?\s*([a-zA-Z0-9\s\-']+?)(?:\s+too\b|[.?!]|$)",
            re.IGNORECASE,
        ),
    ]

    # Comparison patterns
    COMPARISON_PATTERNS = [
        re.compile(r"\bcompare\s+(?:the\s+)?(?:first|1st|\d+)\s+and\s+(?:third|3rd|second|2nd|\d+)", re.IGNORECASE),
        re.compile(r"\bcompare\s+(?:both|them|these|options|all)\b", re.IGNORECASE),
        re.compile(r"\bcompare\s+(?:the\s+)?([a-zA-Z0-9\s\-']+?)\s+(?:with|to|and|vs\.?)\s+([a-zA-Z0-9\s\-']+)", re.IGNORECASE),
        re.compile(r"\bhow\s+does\s+(?:the\s+)?([a-zA-Z0-9\s\-']+?)\s+compare\s+(?:to|with)\b", re.IGNORECASE),
        re.compile(r"\b(?:what\s+is|what's)\s+the\s+difference\s+between\b", re.IGNORECASE),
        re.compile(r"\bwhich\s+(?:one|option)\s+is\s+better\b", re.IGNORECASE),
        re.compile(r"\b(?:difference|differences)\s+between\b", re.IGNORECASE),
    ]

    ORDINAL_MAP = {
        "first": 0, "1st": 0, "1": 0, "initial": 0, "earliest": 0,
        "second": 1, "2nd": 1, "2": 1,
        "third": 2, "3rd": 2, "3": 2,
        "fourth": 3, "4th": 3, "4": 3,
        "fifth": 4, "5th": 4, "5": 4,
        "last": -1, "previous": -1, "earlier": -1, "prior": -1,
    }

    # Generic non-product placeholder nouns / pronouns (not standalone categories)
    GENERIC_PLACEHOLDERS = {
        "one", "ones", "it", "that", "this", "them", "those", "these", "option", "options",
        "product", "products", "item", "items", "deal", "deals", "result", "results",
        "batch", "listing", "listings", "something", "anything", "everything",
        "cheaper", "cheapest", "better", "best", "more", "other", "another", "same",
        "alternative", "alternatives", "filter", "filters", "price", "budget", "cost",
        "model", "models", "version", "versions", "choice", "choices", "only", "just",
        "preferably", "suitable", "good", "great", "nice", "else", "less", "lower",
        "higher", "expensive", "affordable", "damaged", "working", "unlock", "unlocked",
        "back", "again", "here", "brand", "brands", "make", "makes", "rating", "ratings",
        "review", "reviews", "seller", "sellers", "never", "mind", "fine",
        "instead", "switch", "different", "fit", "fits", "width", "storage", "spec", "specs",
    }

    # Dynamic architecture exports (brands, broad subtypes, and generic heads are resolved dynamically)
    KNOWN_BRANDS = ()  # Deprecated compatibility export; brands are resolved via taxonomy/proper nouns.
    BROAD_MULTI_SUBTYPE_NOUNS = set()  # Deprecated; broad subtype detection is dynamic.
    GENERIC_PRODUCT_HEADS = frozenset()  # Deprecated; product heads are filtered dynamically.

    MATERIAL_KEYWORDS = (
        "solid oak", "solid wood", "stainless steel", "faux leather", "genuine leather",
        "wooden", "wood", "oak", "walnut", "teak", "pine", "mahogany", "bamboo",
        "leather", "metal", "aluminum", "aluminium", "steel", "glass", "plastic",
        "mesh", "fabric", "velvet", "linen", "ceramic", "silicone", "carbon fiber",
        "cotton", "wool", "silk", "polyester", "nylon", "denim", "fleece", "canvas",
        "brass", "copper", "bronze", "titanium", "gold", "silver", "porcelain", "rubber",
        "stoneware", "marble", "granite", "vinyl", "acrylic", "memory foam", "down", "microfiber",
    )

    COLOR_KEYWORDS = (
        "black", "white", "silver", "gray", "grey", "red", "blue", "navy",
        "green", "brown", "tan", "beige", "gold", "pink", "purple", "orange",
        "yellow", "maroon", "burgundy", "teal", "turquoise", "cyan", "magenta",
        "olive", "khaki", "charcoal", "ivory", "cream", "bronze", "copper", "rose gold",
        "multi-color", "multicolor", "clear", "transparent",
    )

    FEATURE_KEYWORDS = (
        "silent", "wireless", "bluetooth", "ergonomic", "wired", "portable", "rechargeable",
        "backlit", "touchscreen", "waterproof", "water resistant", "noise cancelling", "anc",
        "cordless", "corded", "swivel", "adjustable", "foldable", "smart", "cushioned",
        "cushioning", "padded", "padding", "armrest", "armrests", "lumbar", "breathable",
        "insulated", "thermal", "non-stick", "heavy-duty", "compact", "lightweight",
        "motorized", "organic", "hypoallergenic", "uv-blocking", "dimmable", "automatic",
    )

    ATTRIBUTE_NOUNS = frozenset({
        "color", "colors", "colour", "colours", "shade", "shades", "tone", "tones",
        "finish", "finishes", "style", "styles", "design", "designs", "material", "materials",
        "size", "sizes", "spec", "specs", "feature", "features", "requirement", "requirements",
        "budget", "budgets", "price", "prices", "cost", "costs", "deal", "deals",
        "resolution", "display", "screen", "capacity", "battery", "storage", "memory",
        "ram", "ssd", "gpu", "cpu", "vram", "graphics", "processor",
        "wattage", "watts", "voltage", "volts", "power", "speed", "frequency",
        "dimension", "dimensions", "weight", "height", "width", "depth", "length",
        "diameter", "thickness", "condition", "conditions", "warranty", "warranties",
    })

    NOISE_STOPWORDS = {
        "a", "an", "the", "my", "our", "your", "some", "any", "for", "with", "in",
        "on", "at", "of", "to", "and", "or", "is", "are", "be", "that", "this", "it",
        "me", "i", "want", "need", "find", "show", "get", "search", "buy", "purchase",
        "looking", "like", "would", "also", "now", "another", "too", "please", "only",
        "just", "preferably", "very", "really", "great", "good", "best", "nice",
        "make", "keep", "set", "put", "change", "move", "drop", "remove", "clear", "reset", "add",
        "style", "styles", "design", "designs", "aesthetic", "option", "options", "one", "ones",
        "am", "was", "were", "been", "being", "back", "again", "here", "im",
        "i'm", "i\u2019m", "i've", "i\u2019ve", "we're", "we\u2019re", "we", "us",
        "after", "market", "lookout", "searching", "wanna", "gonna",
        "least", "most", "atleast", "atmost", "excellent", "condition", "conditions",
        "never", "mind", "fine", "instead", "switch", "different", "meant", "say",
        "what", "how", "about",
    }

    @classmethod
    def _is_model_number_token(cls, words: List[str], idx: int, raw_text: str) -> bool:
        """Preserve pure numeric tokens that denote product generation/model numbers (e.g. 'Gen 3', 'Mark 2')."""
        w = words[idx]
        if not w.isdigit() or idx <= 0:
            return False
        if re.search(rf"\b(?:under|below|over|above|budget|at\s+most|at\s+least|qty|quantity|size)\s*\$?\s*{re.escape(w)}\b", raw_text, re.I):
            return False
        if re.search(rf"\$\s*{re.escape(w)}\b", raw_text):
            return False
        prev = words[idx - 1].lower()
        MODEL_NUMBER_PREDECESSORS = {
            "gen", "generation", "mark", "mk", "series", "model", "version", "ver",
            "edition", "ed", "pro", "ultra", "max", "plus", "mini", "air", "fold",
            "flip", "pixel", "iphone", "ipad", "galaxy", "xbox", "playstation", "ps",
            "hero", "watch", "tab", "pad", "surface", "switch",
        }
        has_alnum_model = bool(re.search(r"[a-zA-Z]\d|\d[a-zA-Z]", prev))
        return prev in MODEL_NUMBER_PREDECESSORS or has_alnum_model

    @classmethod
    def resolve(
        cls,
        message: str,
        active_task: Optional[Dict[str, Any]],
        existing_tasks: List[Dict[str, Any]],
        interpretation: Optional[Any] = None,
    ) -> TaskResolution:
        clean_text = str(message or "").strip()

        # ------------------------------------------------------------------
        # 0. Multilingual / Cross-Task Reference & Canonical Interpretation Routing
        # ------------------------------------------------------------------
        from backend.conversation.multilingual import analyze_multilingual_turn
        paused_tasks = [
            t for t in (existing_tasks or [])
            if (not active_task or t.get("id") != active_task.get("id"))
        ]
        ml = analyze_multilingual_turn(
            clean_text,
            has_active_task=bool(active_task),
            has_paused_tasks=bool(paused_tasks),
        )
        if ml.refers_to_previous_task and existing_tasks:
            candidates = paused_tasks if paused_tasks else ([active_task] if active_task else [])
            if candidates:
                idx = ml.reference_ordinal if ml.reference_ordinal is not None else -1
                if idx == 0:
                    target_task = candidates[0]
                else:
                    target_task = candidates[-1]
                spec_text = ml.cleaned_spec_text or clean_text
                budget_val, bmin, bmax = cls._extract_budget_details(spec_text)
                specs = cls._extract_simple_specs(spec_text, is_continuation=True, active_task=target_task)
                if bmin is not None:
                    specs["budget_min"] = bmin
                if bmax is not None:
                    specs["budget_max"] = bmax
                ast_dict = cls._parse_ast_dict(spec_text)
                is_same_as_active = bool(active_task and target_task.get("id") == active_task.get("id"))
                return TaskResolution(
                    action=TaskResolutionAction.CONTINUE_TASK if is_same_as_active else TaskResolutionAction.RESTORE_TASK,
                    target_task_id=target_task.get("id"),
                    category_id=target_task.get("resolved_category_id") or target_task.get("category_id"),
                    category_name=target_task.get("resolved_category_name") or target_task.get("category"),
                    search_query=target_task.get("search_query"),
                    extracted_budget=budget_val if budget_val is not None else target_task.get("budget_max"),
                    extracted_requirements=specs,
                    filter_ast=ast_dict,
                    budget_min=bmin if bmin is not None else target_task.get("budget_min"),
                    budget_max=bmax if bmax is not None else target_task.get("budget_max"),
                    reason="Multilingual reference and refinement on previous task",
                    should_pause_current=not is_same_as_active,
                    product_head=target_task.get("product_head") or target_task.get("resolved_category_name") or target_task.get("category"),
                )

        _explicit_new_product = False
        if active_task:
            _cand_obj = cls._extract_product_objective(clean_text, clean_text)
            _active_prod_str = str(
                active_task.get("search_query")
                or active_task.get("resolved_category_name")
                or active_task.get("category")
                or ""
            ).strip()
            _explicit_new_product = bool(
                _cand_obj.get("has_search_verb")
                and _cand_obj.get("core_product")
                and _active_prod_str
                and cls.is_distinct_product_objective(_active_prod_str, str(_cand_obj["core_product"]))
            )

        if (ml.refers_to_current_task or ml.is_refinement_command) and active_task and not _explicit_new_product:
            return cls._resolve_continuation(ml.cleaned_spec_text or clean_text, active_task)

        if interpretation is not None:
            op_val = getattr(getattr(interpretation, "operation", None), "value", getattr(interpretation, "operation", None))
            topic_rel = getattr(interpretation, "topic_relation", None)
            if active_task and op_val in {"MODIFY_REQUIREMENTS", "ANSWER_SLOT"} and topic_rel == "same" and not _explicit_new_product:
                return cls._resolve_continuation(clean_text, active_task)

        # ------------------------------------------------------------------
        # 1. Check Return to Previous Task (with specificity & ambiguity check)
        # ------------------------------------------------------------------
        return_match = cls._check_return_to_previous_task(clean_text, active_task, existing_tasks)
        if return_match is not None:
            return return_match

        # ------------------------------------------------------------------
        # 2. Check for New Category Switch (universal product intent separation)
        #    Runs BEFORE intent upgrade so purchase queries for new products
        #    are never trapped as in-task upgrades on the active task.
        # ------------------------------------------------------------------
        new_category_resolution = cls._check_new_category(clean_text, active_task)
        if new_category_resolution is not None:
            return new_category_resolution

        # ------------------------------------------------------------------
        # 3. Check Intent / Stage Upgrade within Active Task
        # ------------------------------------------------------------------
        if active_task and active_task.get("status") == "ACTIVE":
            intent_upgrade = cls._check_intent_upgrade(clean_text, active_task)
            if intent_upgrade is not None:
                return intent_upgrade

        # ------------------------------------------------------------------
        # 4. If No Active Task Exists, Create First Task
        # ------------------------------------------------------------------
        if not active_task:
            low_text = clean_text.lower().strip()
            _is_product_buy_bag = bool(
                re.search(
                    r"\b(?:buy|get|find|search|shop|looking\s+for|need|want|suggest|recommend)\b.*\b(?:bags?|backpacks?|duffels?|suitcases?|luggage)\b",
                    low_text,
                )
            ) and not re.search(r"\b(?:my|the|shopping)\s+(?:cart|bag|basket)\b", low_text)
            is_nav_or_cart = bool(
                re.search(
                    r"\b(?:my|the|shopping)\s+(?:cart|bag|basket)\b"
                    r"|\b(?:add|put|save|insert|remove|clear|empty|view|show|open|check|inspect)\s+(?:it\s+|this\s+|that\s+)?(?:to|in|into|from)?\s*(?:my\s+|the\s+|shopping\s+)?(?:cart|bag|basket)\b"
                    r"|\bcheckout\b",
                    low_text,
                )
            ) and not _is_product_buy_bag
            if is_nav_or_cart:
                return TaskResolution(
                    action=TaskResolutionAction.CONTINUE_TASK,
                    reason="Utterance is an action or navigation request without an active product search",
                )
            return cls._create_initial_task(clean_text)

        # ------------------------------------------------------------------
        # 5. Active Task Continuation (Refinements, Comparisons, Q&A)
        # ------------------------------------------------------------------
        return cls._resolve_continuation(clean_text, active_task)

    # ----------------------------------------------------------------------
    # Universal Helpers: Normalization, Stemming, Budget, Negation & Intent
    # ----------------------------------------------------------------------

    @classmethod
    def _stem_noun(cls, word: str) -> str:
        """Universal algorithmic English noun stemmer for head-noun comparison."""
        from backend.conversation.semantic_arbiter import algorithmic_noun_lemmatize
        return algorithmic_noun_lemmatize(word)

    @classmethod
    def _normalize_thousands_commas(cls, text: str) -> str:
        """Convert comma-formatted numbers ('$1,500', '$2,499.99') into plain decimals."""
        return re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text or ""))

    @classmethod
    def _canonicalize_search_query(cls, text: str) -> str:
        """Deterministic, idempotent canonicalization of a search query.

        Removes accidentally duplicated adjacent product phrases (e.g. when a resolved
        product noun is concatenated with a resolved search phrase) and collapses
        whitespace noise. Meaningful repeated terms inside a single phrase are preserved.
        """
        raw = str(text or "").strip()
        if not raw:
            return ""
        tokens = re.findall(r"[a-z0-9]+", raw.lower())
        if len(tokens) > 4 and len(tokens) % 2 == 0 and tokens[: len(tokens) // 2] == tokens[len(tokens) // 2 :]:
            tokens = tokens[: len(tokens) // 2]
        return " ".join(tokens).strip()

    @classmethod
    def _extract_budget_details(cls, text: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        """Extract (budget_max_or_exact, budget_min, budget_max) without mistaking specs/models for prices.

        Correctly handles thousands commas ('$1,500', '$2,499.99'), upper-bound words
        ('under', 'below', 'less than', 'at most'), lower-bound words ('over', 'above',
        'at least'), and range expressions ('between $500 and $1,500'). Never misreads
        'RTX 4080' or 'size 10' as a dollar budget.
        """
        if not text:
            return None, None, None

        clean = cls._normalize_thousands_commas(text)

        # 1. Range: "between $500 and $1,500" / "from $500 to $1500"
        m_range = re.search(
            r"\b(?:between|from)\s*\$?\s*(\d+(?:\.\d{1,2})?)\s*(?:usd|dollars?|bucks?)?\s*(?:and|to|-)\s*"
            r"\$?\s*(\d+(?:\.\d{1,2})?)(?:\s*(?:usd|dollars?|bucks?))?\b",
            clean,
            re.IGNORECASE,
        )
        if m_range:
            v1 = float(m_range.group(1))
            v2 = float(m_range.group(2))
            bmin, bmax = min(v1, v2), max(v1, v2)
            return bmax, bmin, bmax

        bmin: Optional[float] = None
        bmax: Optional[float] = None

        # 2. Explicit upper bound: under / below / less than / at most / up to / max / within
        m_upper = re.search(
            r"\b(?:under|below|less\s+than|at\s+most|up\s+to|no\s+more\s+than|within|"
            r"max(?:imum)?(?:\s+(?:budget|price))?(?:\s+(?:is|of|to|at))?)\s*"
            r"(?:around|about)?\s*\$?\s*(\d+(?:\.\d{1,2})?)\b"
            r"(?!\s*(?:gb|tb|mb|hz|khz|ghz|inch|in|cm|mm|ram|ssd|w|watt))",
            clean,
            re.IGNORECASE,
        )
        if m_upper:
            bmax = float(m_upper.group(1))

        # 3. Explicit lower bound with currency marker: over / above / at least $500
        m_lower = re.search(
            r"\b(?:over|above|at\s+least|more\s+than|min(?:imum)?(?:\s+(?:budget|price))?)\s*"
            r"(?:\$\s*(\d+(?:\.\d{1,2})?)|(\d+(?:\.\d{1,2})?)\s*(?:usd|dollars?|bucks?))\b",
            clean,
            re.IGNORECASE,
        )
        if m_lower:
            val_s = m_lower.group(1) or m_lower.group(2)
            if val_s:
                bmin = float(val_s)

        if bmax is not None or bmin is not None:
            return (bmax if bmax is not None else None), bmin, bmax

        # 4. Explicit currency token: "$1500", "$2499.99", "500$", "500 dollars"
        m_curr = re.search(
            r"(?:\$\s*(\d+(?:\.\d{1,2})?))|(\d+(?:\.\d{1,2})?)\s*\$|"
            r"\b(\d+(?:\.\d{1,2})?)\s*(?:usd|dollars?|bucks?)\b",
            clean,
            re.IGNORECASE,
        )
        if m_curr:
            val_s = m_curr.group(1) or m_curr.group(2) or m_curr.group(3)
            if val_s:
                val = float(val_s)
                return val, None, val

        # 5. Budget phrase with numeric value ("my budget is 500", "around 400")
        m_bphrase = re.search(
            r"\b(?:budget\s*(?:is|of|around|about|to|at)?|around|about|approx(?:imately)?|roughly)\s*"
            r"\$?\s*(\d+(?:\.\d{1,2})?)\b"
            r"(?!\s*(?:gb|tb|mb|hz|khz|ghz|inch|in|cm|mm|ram|ssd|w|watt))",
            clean,
            re.IGNORECASE,
        )
        if m_bphrase:
            val = float(m_bphrase.group(1))
            return val, None, val

        return None, None, None

    @classmethod
    def extract_identity_tokens(cls, text: str) -> set[str]:
        """Extract substantive product identity tokens (brand, model, series, subtype).

        Excludes generic heads, budgets, attributes (color, finish, condition),
        hardware specs (RAM, storage, GPU), and conversational stopwords.
        """
        if not text:
            return set()
        clean = cls._normalize_thousands_commas(str(text))
        # Strip budget patterns
        clean = re.sub(
            r"\b(?:under|below|less\s+than|at\s+most|over|above|between|from|up\s+to|max|min|budget|price|cost)\s*\$?\s*\d+(?:\.\d+)?\b",
            " ",
            clean,
            flags=re.IGNORECASE,
        )
        clean = re.sub(r"\$\s*\d+(?:\.\d+)?", " ", clean)
        clean = re.sub(r"\b\d+(?:\.\d+)?\s*(?:usd|dollars?|bucks?|eur|gbp)\b", " ", clean, flags=re.IGNORECASE)
        # Strip hardware specs
        clean = re.sub(r"\b\d+\s*(?:gb|g|tb|mb|hz|mhz|ghz|k|w|v|mah)\b", " ", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\b(?:ram|storage|ssd|ssds|hdd|hdds|memory|cpu|cpus|gpu|gpus|vram|graphics|processor|processors)\b", " ", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\b(?:1080p|1440p|2160p|4k|8k|qhd|uhd|fhd|oled|ips|amoled|lcd)\b", " ", clean, flags=re.IGNORECASE)
        for c in cls.COLOR_KEYWORDS:
            clean = re.sub(rf"\b{re.escape(c)}\b", " ", clean, flags=re.IGNORECASE)
        for m in cls.MATERIAL_KEYWORDS:
            clean = re.sub(rf"\b{re.escape(m)}\b", " ", clean, flags=re.IGNORECASE)
        for f in cls.FEATURE_KEYWORDS:
            clean = re.sub(rf"\b{re.escape(f)}\b", " ", clean, flags=re.IGNORECASE)
        clean = re.sub(
            r"\b(?:refurbished|renewed|used|new|open\s+box|condition|conditions|excellent|mint|fair|poor|good|great|like\s+new|pre[-\s]*owned)\b",
            " ",
            clean,
            flags=re.IGNORECASE,
        )
        clean = re.sub(r"\bsize\s+[a-z0-9.]+\b", " ", clean, flags=re.IGNORECASE)
        clean = re.sub(
            r"\b(?:find|search|show|get|buy|purchase|want|need|looking\s+for|suggest|give|recommend|i|me|we|our|my|you|please|can|would|like|to|a|an|the|for|with|in|on|at|of|and|or|only|just|now|also|too|instead|another|different|switch|move|back|again|here|best|top|cheapest|cheaper|fine|never\s*mind)\b",
            " ",
            clean,
            flags=re.IGNORECASE,
        )
        words = [w.lower() for w in re.findall(r"[a-zA-Z0-9\-']+", clean)]
        stems = {
            w if any(c.isdigit() for c in w) else cls._stem_noun(w)
            for w in words
            if len(w) > 1
            and w not in cls.NOISE_STOPWORDS
            and w not in cls.GENERIC_PLACEHOLDERS
            and w not in cls.ATTRIBUTE_NOUNS
        }
        return stems - cls.GENERIC_PLACEHOLDERS - cls.ATTRIBUTE_NOUNS

    @classmethod
    def is_distinct_product_objective(
        cls,
        active_query: str,
        new_text: str,
        active_cat_name: Optional[str] = None,
        new_cat_name: Optional[str] = None,
    ) -> bool:
        """Intent-aware product identity comparison for multi-task isolation.

        Differentiates same-brand distinct models (ThinkPad T14 vs ThinkPad X1 Carbon,
        iPhone 15 vs iPhone 16), subtype changes (Nike running vs Nike basketball),
        and different brands (ThinkPad T14 vs HP EliteBook), while preserving
        the active task for pure attribute refinements (Only black color, Under $400).
        """
        s_act = cls.extract_identity_tokens(active_query)
        s_new = cls.extract_identity_tokens(new_text)
        if not s_new:
            return False
        if not s_act:
            return False

        # Dynamically discard the category/product head nouns from identity tokens
        # so generic product words (e.g. "phone", "jacket", "laptop") don't count as brand/model tokens
        for name in (active_cat_name, new_cat_name, active_query, new_text):
            if name:
                head = cls._extract_product_objective(str(name), str(name)).get("head_noun")
                if head:
                    s_act.discard(head.lower())
                    s_act.discard(cls._stem_noun(head.lower()))
                    s_new.discard(head.lower())
                    s_new.discard(cls._stem_noun(head.lower()))

        if not s_new:
            return False
        if not s_act:
            return False

        overlap = s_act & s_new
        if not overlap:
            return True
        d_act = s_act - s_new
        d_new = s_new - s_act
        return bool(d_act and d_new)

    @classmethod
    def _extract_exclusions_and_mask(cls, text: str) -> Tuple[List[Dict[str, Any]], str]:
        """Extract negative/exclusion constraints safely and mask those spans before positive parsing.

        Never turns an exclusion like 'NOT refurbished' into a positive condition requirement.
        """
        if not text:
            return [], ""

        exclusions: List[Dict[str, Any]] = []
        masked = str(text)

        neg_pattern = re.compile(
            r"\b(?:anything\s+)?"
            r"(?:not|except|other\s+than|exclude|excluding|without|avoid|no(?!\s+(?:less|more)\s+than))\s+"
            r"([a-zA-Z0-9\-\s]+?)"
            r"(?=(?:\s+(?:and|or|with|under|below|at|for|in|between)\b|[,.;!?]|$))",
            re.IGNORECASE,
        )

        spans_to_mask: List[Tuple[int, int]] = []
        for m in neg_pattern.finditer(text):
            raw_phrase = m.group(1).strip()
            low_phrase = raw_phrase.lower()
            # Ignore conversational price complaints like "not that expensive"
            if re.fullmatch(r"(?:that|too|so)\s+(?:expensive|pricey|costly|much|big|small|bad)", low_phrase):
                continue

            spans_to_mask.append(m.span())
            cleaned_target = re.sub(
                r"\s+\b(?:products?|items?|ones?|options?|listings?|devices?|phones?|shoes?|models?)\b$",
                "",
                raw_phrase,
                flags=re.IGNORECASE,
            ).strip()
            target_low = cleaned_target.lower()

            if re.search(r"\b(?:refurbished|renewed)\b", target_low):
                exclusions.append({
                    "field": "condition",
                    "operator": "NOT_EQUALS",
                    "value": "Refurbished",
                    "source_text": m.group(0),
                })
            elif re.search(r"\b(?:damaged|broken|defective|for\s+parts)\b", target_low):
                exclusions.append({
                    "field": "condition",
                    "operator": "NOT_EQUALS",
                    "value": "Damaged",
                    "source_text": m.group(0),
                })
            elif re.search(r"\b(?:used|pre[-\s]*owned)\b", target_low):
                exclusions.append({
                    "field": "condition",
                    "operator": "NOT_EQUALS",
                    "value": "Used",
                    "source_text": m.group(0),
                })
            elif re.search(r"\b(?:open[-\s]*box)\b", target_low):
                exclusions.append({
                    "field": "condition",
                    "operator": "NOT_EQUALS",
                    "value": "Open Box",
                    "source_text": m.group(0),
                })
            elif re.search(r"\b(?:carrier[-\s]*locked|locked)\b", low_phrase):
                exclusions.append({
                    "field": "lock_status",
                    "operator": "NOT_EQUALS",
                    "value": "carrier-locked",
                    "source_text": m.group(0),
                })
            elif any(re.search(rf"\b{re.escape(mat)}\b", target_low) for mat in cls.MATERIAL_KEYWORDS):
                for mat in cls.MATERIAL_KEYWORDS:
                    if re.search(rf"\b{re.escape(mat)}\b", target_low):
                        norm_mat = "wood" if mat in {"wooden", "wood", "solid wood", "solid oak", "oak"} else mat
                        exclusions.append({
                            "field": "material",
                            "operator": "NOT_EQUALS",
                            "value": norm_mat,
                            "source_text": m.group(0),
                        })
                        break
            elif cleaned_target:
                exclusions.append({
                    "field": "keyword",
                    "operator": "NOT_CONTAINS",
                    "value": cleaned_target,
                    "source_text": m.group(0),
                })

        if spans_to_mask:
            chars = list(masked)
            for start, end in spans_to_mask:
                for i in range(start, end):
                    chars[i] = " "
            masked = re.sub(r"\s+", " ", "".join(chars)).strip()

        return exclusions, masked

    @classmethod
    def _extract_product_objective(cls, text: str, safe_text: str) -> Dict[str, Any]:
        """Decompose natural language into product identity, material, intended_use, and subtype status."""
        if not text:
            return {
                "product": None,
                "core_product": "",
                "head_noun": "",
                "intended_use": None,
                "material": None,
                "material_detail": None,
                "product_subtype": None,
                "subtype_resolved": True,
                "has_switch_marker": False,
                "has_search_verb": False,
                "with_features": [],
            }

        low = text.lower()
        has_switch_marker = bool(
            re.search(
                r"\b(?:now|also|another|instead|switch(?:\s+to)?|move(?:\s+to)?|change(?:\s+to)?|different|second|meant|actually\s+meant|what\s+about|how\s+about)\b",
                low,
            )
            or re.search(r"\b(?:too|as\s+well)\b[.?!]?$", low)
        )
        has_search_verb = bool(
            re.search(
                r"\b(?:find|search|get|show|buy|purchase|want|need|would\s+like|looking\s+for|recommend|suggest)\b",
                low,
            )
        )

        # 0. Pure conversational answer to an intended use / interview question
        m_use_pure = re.match(
            r"^(?:(?:i\s+)?(?:will\s+)?(?:mainly\s+|mostly\s+)?(?:use|need|want)(?:\s+it)?\s+for\s+|it\'s\s+for\s+)(.+)$",
            low.strip(),
        )
        if m_use_pure:
            use_val = m_use_pure.group(1).strip().rstrip(".?!")
            from backend.conversation.shopping_decision_engine import ShoppingDecisionEngine
            norm_use = ShoppingDecisionEngine.extract_use_case_intent(use_val) or use_val
            return {
                "product": None,
                "core_product": "",
                "head_noun": "",
                "substantive_tokens": [],
                "intended_use": norm_use,
                "material": None,
                "material_detail": None,
                "product_subtype": None,
                "subtype_resolved": True,
                "clean_search": "",
                "has_switch_marker": False,
                "has_search_verb": False,
                "portability": None,
                "compatibility": None,
                "placement": None,
            }

        # 1. Extract intended use / purpose clause ("for my office work", "for gaming", etc.)
        from backend.conversation.adaptive_interview import parse_user_directives

        intended_use: Optional[str] = None
        spec_slice, _ = parse_user_directives(safe_text)
        working = cls._normalize_thousands_commas(spec_slice or "")
        if working:
            working = re.sub(
                r"\b(?:"
                r"(?:i\s+)?(?:really\s+)?(?:don'?t|do\s+not)\s+know|"
                r"(?:i'?m\s+|i\s+am\s+)?(?:not\s+sure|unsure|no\s+idea)|"
                r"you\s+(?:can\s+)?(?:suggest|recommend|decide|pick|choose)(?:\s+(?:for\s+me|one|something|the\s+rest))?(?=\s*(?:[.,;!?]|$))|"
                r"(?:please\s+)?(?:suggest|recommend|pick|choose)(?:\s+(?:for\s+me|something|one|anything))?(?=\s*(?:[.,;!?]|$))|"
                r"(?:anything|something|whatever)(?:\s+that(?:'s|\s+is))?\s+(?:good|great|nice|decent|suitable|fine|works|best)|"
                r"(?:show|find|give)(?:\s+me)?\s+(?:some\s+|the\s+|any\s+|good\s+|best\s+|affordable\s+)?(?:options?|choices?|results?|listings?|products?|suggestions?|recommendations?)(?:\s+now)?"
                r")\b",
                " ",
                working,
                flags=re.IGNORECASE,
            )
            working = re.sub(r"[\s.,;!?]+", " ", working).strip()
            working = re.sub(r"^(?:(?:what|how)\s+about\s+(?:an?|the)?\s*)", "", working, flags=re.IGNORECASE).strip()
            working = re.sub(
                r"^(?:(?:i\s*(?:am|'m)?\s+)?(?:looking\s+for|searching\s+for|search\s+for|shop\s+for|shopping\s+for|find(?:\s+me)?|show(?:\s+me)?|get(?:\s+me)?|want\s+to\s+(?:buy|purchase|find|get)|want|need|would\s+like|'d\s+like)\s+(?:(?:an?|the|some)\s+)?|(?:to\s+)?(?:buy|purchase)\s+)",
                "",
                working,
                flags=re.IGNORECASE,
            ).strip()
        # When input is purely a directive/delegation/skip ("You can decide the rest", "Skip"), no new product exists
        if not spec_slice or not working:
            working = ""
            has_search_verb = False

        # Portability extraction (e.g. lightweight, ultraportable, portable)
        portability: Optional[str] = None
        if re.search(r"\b(lightweight|ultraportable|thin\s+and\s+light)\b", low):
            portability = "lightweight"
            working = re.sub(r"\b(lightweight|ultraportable|thin\s+and\s+light)\b", " ", working, flags=re.IGNORECASE)
        elif re.search(r"\b(portable|compact)\b", low):
            portability = "portable"
            working = re.sub(r"\b(portable|compact)\b", " ", working, flags=re.IGNORECASE)

        # Relational compatibility extraction: "<accessory> (compatible with|fits|for) <device/model>"
        compatibility: Optional[str] = None
        acc_m = re.search(
            r"\b([a-zA-Z0-9\s\-']+?)\s+(?:compatible\s+with|fits|made\s+for)\s+(?:(?:my|our|your|the|a|an)\s+)?([a-zA-Z0-9\s\-]+?)(?=\s+(?:under|below|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))|[,.;!?]|$)",
            working,
            re.IGNORECASE,
        )
        if acc_m:
            compatibility = acc_m.group(2).strip().title()
            working = working[:acc_m.start()] + " " + acc_m.group(1) + " " + working[acc_m.end():]

        # Environmental Context & Functional Requirement extraction
        functional_requirement: Optional[str] = None
        environmental_context: Optional[str] = None
        placement: Optional[str] = None
        purpose_m = None
        ctx_pp_m = None

        ENV_PATTERN = r"winter|summer|spring|fall|autumn|(?:extreme(?:ly)?\s+)?(?:cold|hot|warm|freezing|wet|dry|rainy|snowy)(?:\s+weather|\s+conditions)?|rain|snow|cold|heat"

        # 1A. Relative clause extraction: "that are / which are / that is / which is <clause>"
        m_rel = re.search(
            r"\b(?:that|which)\s+(?:are|is|were|was)\s+([a-zA-Z0-9\s\-',]+?)(?=\s+(?:under|below|above|over|between|budget|price|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
            working,
            re.IGNORECASE,
        )
        if m_rel:
            rel_body = m_rel.group(1).strip()
            working = (working[:m_rel.start()] + " " + working[m_rel.end():]).strip()
            m_env_in_rel = re.search(rf"\b(?:in|during|for)\s+(?:the\s+)?({ENV_PATTERN})\b", rel_body, re.IGNORECASE)
            if m_env_in_rel:
                environmental_context = m_env_in_rel.group(1).strip().lower()
                rel_remainder = (rel_body[:m_env_in_rel.start()] + " " + rel_body[m_env_in_rel.end():]).strip()
            else:
                rel_remainder = rel_body

            if rel_remainder:
                m_suit_rel = re.search(r"\b(?:suitable|ideal|designed|fit|optimized|good|great|best)\s+for\s+([a-zA-Z0-9\s\-]+)", rel_remainder, re.I)
                if m_suit_rel:
                    intended_use = m_suit_rel.group(1).strip().lower()
                    functional_requirement = m_suit_rel.group(0).strip().lower()
                else:
                    functional_requirement = rel_remainder.strip().lower()

        # 1B. Preference / comfort with environment or use-case clause:
        # e.g. "adidas shoes comfortable in winter", "office chair comfortable for long working hours"
        if working:
            m_comf_prep = re.search(
                r"\b(comfortable|comfy)\s+(?:for|in|during)\s+(?:(?:my|our|the|a|an)\s+)?([a-zA-Z0-9\s\-']+?)(?=\s+(?:under|below|above|over|between|budget|price|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?))\b|[,.;!?]|$)",
                working,
                re.IGNORECASE,
            )
            if m_comf_prep:
                functional_requirement = m_comf_prep.group(1).strip().lower()
                target_p = m_comf_prep.group(2).strip().lower()
                from backend.conversation.semantic_arbiter import classify_prepositional_for_target
                t_type, norm_val = classify_prepositional_for_target(target_p)
                if t_type == "ENVIRONMENTAL_CONTEXT" or re.search(rf"^({ENV_PATTERN})$", target_p, re.I):
                    environmental_context = target_p
                    if not intended_use:
                        intended_use = target_p
                elif t_type == "INTENDED_USE":
                    intended_use = norm_val
                elif t_type == "PLACEMENT":
                    placement = norm_val
                working = (working[:m_comf_prep.start()] + " " + working[m_comf_prep.end():]).strip()

        # 1C. Standalone environmental & seasonal context clause:
        # e.g. "in winter", "in cold weather", "during winter"
        if working and not environmental_context:
            m_env_prep = re.search(
                rf"\b(?:in|during)\s+(?:the\s+)?({ENV_PATTERN})\b",
                working,
                re.IGNORECASE,
            )
            if m_env_prep:
                environmental_context = m_env_prep.group(1).strip().lower()
                if not intended_use:
                    intended_use = environmental_context
                working = (working[:m_env_prep.start()] + " " + working[m_env_prep.end():]).strip()

        # 1D. Suitability clause:
        # e.g. "laptop suitable for programming"
        if working:
            m_suit = re.search(
                r"\b(?:suitable|ideal|designed|fit|optimized|good|great|best)\s+for\s+(?:(?:my|our|the|a|an)\s+)?([a-zA-Z0-9\s\-']+?)(?=\s+(?:under|below|above|over|between|budget|price|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?))\b|[,.;!?]|$)",
                working,
                re.IGNORECASE,
            )
            if m_suit:
                target_suit = m_suit.group(1).strip().lower()
                intended_use = target_suit
                functional_requirement = m_suit.group(0).strip().lower()
                working = (working[:m_suit.start()] + " " + working[m_suit.end():]).strip()

        # Standalone conversational reply answering a previous intended use / placement interview question
        if not functional_requirement and not environmental_context and working.strip() == safe_text.strip():
            use_case_pure_m = re.match(
                r"^(?:(?:(?:mainly|mostly|primarily|just)\s+)?(?:for\s+)?(?:my\s+|our\s+|the\s+)?)?([a-zA-Z0-9\s\-',]+?)[.?!]?$",
                working.strip(),
                re.IGNORECASE,
            )
            if use_case_pure_m and not has_search_verb and (re.match(r"^\s*(?:(?:mainly|mostly|primarily|just)\s+)?for\b", working, re.IGNORECASE) or (len(working.split()) <= 3 and not re.search(r"\bfor\b", working, re.IGNORECASE))):
                candidate_val = use_case_pure_m.group(1).strip()
                from backend.conversation.shopping_decision_engine import ShoppingDecisionEngine
                norm_u = ShoppingDecisionEngine.extract_use_case_intent(candidate_val)
                if norm_u:
                    intended_use = norm_u
                    working = ""
                elif re.search(r"^\s*for\s+", working, re.IGNORECASE) and not compatibility:
                    placement = candidate_val.title()
                    working = ""

        # Prepositional "for <phrase>" in multi-token queries (e.g. "laptop for coding under $800", "mirror for living room", "shoes for summer")
        if working and not intended_use and not placement:
            for ctx_match in re.finditer(
                r"\bfor\s+(?:(?:my|our|the|a|an)\s+)?([a-zA-Z0-9\s\-']+?)(?=\s+(?:under|below|above|over|around|with|without|at\s+least|at\s+most|budget|price|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
                working,
                re.IGNORECASE,
            ):
                prefix_before_for = working[:ctx_match.start()].strip().lower()
                if any(prefix_before_for.endswith(v) for v in ("looking", "searching", "search", "shop", "shopping", "asking", "ask")):
                    continue
                raw_for = ctx_match.group(1).strip()
                from backend.conversation.semantic_arbiter import classify_prepositional_for_target
                target_type, norm_val = classify_prepositional_for_target(raw_for)
                if target_type == "ENVIRONMENTAL_CONTEXT":
                    environmental_context = norm_val
                    intended_use = norm_val
                elif target_type == "INTENDED_USE":
                    intended_use = norm_val
                elif target_type == "PLACEMENT":
                    placement = norm_val
                elif target_type == "COMPATIBILITY":
                    compatibility = norm_val
                working = (working[:ctx_match.start()] + " " + working[ctx_match.end():]).strip()
                break

        # Capture comma-separated technical spec tails (e.g. "Industrial pump, 50 gpm flow rate, stainless steel")
        comma_features: List[str] = []
        if "," in working:
            comma_parts = [p.strip() for p in working.split(",") if p.strip()]
            if len(comma_parts) > 1 and not has_search_verb:
                kept_parts = [comma_parts[0]]
                for seg in comma_parts[1:]:
                    if re.search(r"\b\d+(?:\.\d+)?\s*[a-zA-Z/%-]+\b", seg) or any(re.search(rf"\b{re.escape(mk)}\b", seg, re.I) for mk in cls.MATERIAL_KEYWORDS):
                        comma_features.append(seg)
                    else:
                        kept_parts.append(seg)
                working = " ".join(kept_parts).strip()

        # 2. Extract material preference separately (without polluting product identity)
        material: Optional[str] = None
        material_detail: Optional[str] = None
        for mat in cls.MATERIAL_KEYWORDS:
            m_mat = re.search(rf"\b{re.escape(mat)}\b", working, re.IGNORECASE)
            if m_mat:
                matched_mat = m_mat.group(0).lower()
                material_detail = matched_mat
                if matched_mat in {"wooden", "wood", "solid wood", "solid oak", "oak", "walnut", "teak", "pine", "mahogany", "bamboo"}:
                    material = "wood"
                else:
                    material = matched_mat
                working = re.sub(rf"\b{re.escape(matched_mat)}\b", " ", working, flags=re.IGNORECASE)

        # Capture prepositional "with <feature/spec>" tail before taking core noun phrase
        # e.g. "Canon camera with full-frame sensor" -> core="Canon camera", with_features=["full-frame sensor"]
        # When a continuation starts directly with "with <spec>" without a search verb (e.g. "with RAM >= 32GB"),
        # treat the entire phrase as a constraint continuation rather than a new product category.
        with_features: List[str] = list(comma_features)
        if not has_search_verb and re.match(r"^\s*with\s+", working, re.IGNORECASE):
            with_tail = re.sub(r"^\s*with\s+", "", working, flags=re.IGNORECASE).strip()
            if with_tail:
                with_features.extend(f.strip() for f in re.split(r",|;|\band\b", with_tail) if f.strip())
            working = ""
        else:
            m_with = re.search(r"\s+\bwith\b\s+(.+)$", working, re.IGNORECASE)
            if m_with:
                with_tail = m_with.group(1).strip()
                with_features.extend(f.strip() for f in re.split(r",|;|\band\b", with_tail) if f.strip())
                working = working[:m_with.start()].strip()

        # Pre-strip hardware specs (e.g. "4GB GPU", "8GB VRAM") so they don't leave bare "GPU" as a product noun
        working = re.sub(r"\b\d+\s*(?:gb|g)\s*(?:gpus?|vram|graphics)\b", " ", working, flags=re.IGNORECASE).strip()

        # 3. Clean remaining phrase through CategoryResolver to strip prefixes, budgets, specs, units
        phrase = CategoryResolver.extract_category_search_phrase(working) if working else ""

        # Strip leftover attribute modifiers (colors, brands, sizes, gpu codes, connectivity, features, budget comparators)
        core = phrase
        core = re.sub(r"\b(?:rtx|gtx|rx)\s*\d{3,4}(?:\s*(?:ti|super|xt|m))?\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\b(?:1080p|1440p|2160p|4k|8k|qhd|uhd|fhd|oled|ips|amoled)\b", " ", core, flags=re.IGNORECASE)
        # Protect "graphics card" and product "gpu" from being stripped as specs
        core = re.sub(r"\bgraphics\s+cards?\b", "__GRAPHICS_CARD__", core, flags=re.IGNORECASE)
        core = re.sub(r"\b\d+\s*(?:gb|g)?\s+gpus?\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\bgpus?\b", "__GPU__", core, flags=re.IGNORECASE)
        core = re.sub(r"\b(?:cpu|cpus|ram|ssd|ssds|hdd|hdds|storage|memory|processor|processors|graphics)\b", " ", core, flags=re.IGNORECASE)
        core = core.replace("__GRAPHICS_CARD__", "graphics card").replace("__GPU__", "gpu")
        core = re.sub(r"\bsize\s+[a-z0-9.]+\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\b\d+(?:\.\d+)?\s*x\s*\d+(?:\.\d+)?(?:\s*x\s*\d+(?:\.\d+)?)?\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\b(?:unlocked|carrier[-\s]*locked|prefer(?:ably)?|compatible\s+with)\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\b(?:under|below|above|over|less|more|than|around|max(?:imum)?|min(?:imum)?|up\s+to|budget|at\s+least|at\s+most|least|most|dollars?|bucks?|usd|eur|gbp|cents?)\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(
            r"\b(?:silent|wireless|bluetooth|ergonomic|wired|portable|cushioned|cushioning|padded|padding|"
            r"comfortable|comfy|breathable|warm|insulated|thermal|weatherproof|waterproof|water[-\s]*resistant|durable|heavy[-\s]*duty|lightweight|"
            r"winter|summer|spring|fall|autumn|"
            r"armrests?|arm\s+rests?|lumbar(?:\s+support)?|swivel|adjustable|finish|tone|stain|matte|glossy|"
            r"cordless|corded|brushless|magnetic|air|water|resistance|stainless|rubber|all[-\s]*weather|"
            r"(?:(?:modern|contemporary|classic|vintage|rustic|traditional|minimalist|industrial|retro|boho|nordic|scandinavian|luxury|casual|formal)\s+(?:style|styles|design|designs|aesthetic))|"
            r"style|styles|modern|contemporary|classic|vintage|rustic|traditional|minimalist|retro|boho|nordic|scandinavian|luxury|casual|formal|design|aesthetic|"
            r"refurbished|renewed|used|new|open\s+box|condition|conditions|excellent|mint|fair|poor|good|great|like\s+new|pre[-\s]*owned|men'?s|women'?s|unisex|shipping|returns?|"
            r"wide|narrow|slim|regular|loose|tight|extra\s+wide|fit|fits|width|storage|space|rom)\b",
            " ",
            core,
            flags=re.IGNORECASE,
        )
        core = re.sub(r"\b(?:between|from|and|or|with|to|only|just|in|for|at|on|dimensions?|instead|switch|what|how|about)\b", " ", core, flags=re.IGNORECASE)
        for c_kw in cls.COLOR_KEYWORDS:
            core = re.sub(rf"\b{re.escape(c_kw)}\b", " ", core, flags=re.IGNORECASE)
        core = re.sub(r"\s+", " ", core).strip(" .,-?!'\"")

        # Filter placeholder tokens to determine true substantive tokens while preserving model numbers
        words = [w for w in re.findall(r"[a-zA-Z0-9\-']+", core) if w.lower() not in cls.NOISE_STOPWORDS]
        substantive = [
            w for i, w in enumerate(words)
            if w.lower() not in cls.GENERIC_PLACEHOLDERS
            and (not w.isdigit() or cls._is_model_number_token(words, i, safe_text))
        ]
        clean_core = " ".join(substantive)
        head_candidates = [
            w for w in substantive
            if not w.isdigit() and w.lower() not in {"gen", "generation", "mark", "mk", "series", "model", "version", "ver"}
        ]
        head_noun = cls._stem_noun((head_candidates or substantive)[-1]) if substantive else ""

        # Product label preserves user's substantive objective & mixed-case model tokens cleanly
        def _fmt_label_tok(tok: str) -> str:
            if any(c.isupper() for c in tok[1:]) or tok.isdigit():
                return tok
            return tok.title()

        product_label = " ".join(_fmt_label_tok(t) for t in substantive) if substantive else None
        product_subtype: Optional[str] = None
        subtype_resolved = True

        if substantive:
            # Universal Dynamic Subtype detection:
            # A product subtype is unresolved when the user specifies a broad parent category noun
            # without functional qualification, material, style, compatibility, or intended use.
            has_qualifier = bool(
                material
                or intended_use
                or functional_requirement
                or environmental_context
                or compatibility
                or portability
                or (phrase and phrase.strip().lower() != clean_core.lower())
            )
            is_broad_parent = bool(len(substantive) == 1 and not has_qualifier)
            if is_broad_parent:
                product_subtype = "unresolved"
                subtype_resolved = False
            else:
                product_subtype = None
                subtype_resolved = True

        # Clean search query retains meaningful modifiers like 'wooden' and product head
        clean_search = CategoryResolver.extract_category_search_phrase(working) if working else ""
        if purpose_m and clean_search:
            # Remove the redundant purpose clause suffix from raw search keywords
            clean_search = re.sub(re.escape(purpose_m.group(0)), "", clean_search, flags=re.IGNORECASE).strip()
        if ctx_pp_m and clean_search:
            clean_search = re.sub(re.escape(ctx_pp_m.group(0)), "", clean_search, flags=re.IGNORECASE).strip()
        if clean_search:
            clean_search = re.sub(r"\b(?:under|below|less\s+than|at\s+most|over|above|at\s+least|around|about|for|at|in|to|with)\b\s*$", "", clean_search, flags=re.I).strip()

        if compatibility:
            clean_search = f"{clean_core} {compatibility}".strip()
        elif portability and clean_core:
            clean_search = f"{portability} {clean_core}".strip()
        elif clean_core:
            clean_search = clean_core

        return {
            "product": product_label,
            "core_product": clean_core,
            "head_noun": head_noun,
            "substantive_tokens": [cls._stem_noun(t) for t in substantive],
            "intended_use": intended_use,
            "functional_requirement": functional_requirement,
            "environmental_context": environmental_context,
            "material": material,
            "material_detail": material_detail,
            "product_subtype": product_subtype,
            "subtype_resolved": subtype_resolved,
            "clean_search": (clean_search or clean_core or text) if working else "",
            "has_switch_marker": has_switch_marker,
            "has_search_verb": has_search_verb,
            "portability": portability,
            "compatibility": compatibility,
            "placement": placement,
            "with_features": with_features,
        }

    # ----------------------------------------------------------------------
    # 1. Task Restoration with Specificity Scoring & Ambiguity Detection
    # ----------------------------------------------------------------------

    @classmethod
    def _check_return_to_previous_task(
        cls,
        text: str,
        active_task: Optional[Dict[str, Any]],
        existing_tasks: List[Dict[str, Any]],
    ) -> Optional[TaskResolution]:
        """Detect if user is returning to a previously paused task, preventing wrong substring restores."""
        target_name: Optional[str] = None
        match_end = 0
        for pattern in cls.RETURN_PATTERNS:
            m = pattern.search(text)
            if m:
                target_name = m.group(1).strip().lower()
                match_end = m.end()
                break

        active_id = active_task.get("id") if active_task else None
        clean_low = text.lower()

        # 0. Direct persistent task ID matching (e.g. "go back to task-3", "return to task_123", "task-3")
        for task in existing_tasks:
            t_id = str(task.get("id") or "").strip()
            if not t_id:
                continue
            t_id_low = t_id.lower()
            if target_name and (t_id_low == target_name or t_id_low in target_name):
                return cls._build_return_resolution(text, t_id, match_end or len(text), task, active_task)
            if re.search(r"\b(?:go\s+back\s+to|return\s+to|switch\s+(?:back\s+)?to|restore)\s+" + re.escape(t_id_low) + r"\b", clean_low) or t_id_low == clean_low:
                return cls._build_return_resolution(text, t_id, match_end or len(text), task, active_task)

        if not target_name:
            return None

        target_name = re.sub(r"^(?:the|my|our)\s+", "", target_name).strip()
        if not target_name:
            return None

        # 1. Check for ordinal / history references (e.g. "first laptop search", "2nd laptop", "earlier laptop search")
        ordinal_val: Optional[int] = None
        for ord_word, ord_idx in cls.ORDINAL_MAP.items():
            if re.search(rf"\b{re.escape(ord_word)}\b", target_name, re.IGNORECASE):
                ordinal_val = ord_idx
                break

        if ordinal_val is not None:
            # Extract subject noun (e.g. "laptop" from "first laptop search")
            subject_words = [
                cls._stem_noun(w)
                for w in re.findall(r"[a-zA-Z0-9]+", target_name)
                if w.lower() not in cls.NOISE_STOPWORDS
                and w.lower() not in cls.ORDINAL_MAP
                and w.lower() not in {"search", "searches", "task", "tasks", "query", "queries", "one", "ones", "item", "items"}
                and len(w) > 1
            ]
            matching_tasks_by_subject: List[Dict[str, Any]] = []
            for task in existing_tasks:
                c_name = str(task.get("resolved_category_name") or task.get("category") or task.get("category_name") or "").lower()
                q_text = str(task.get("search_query") or "").lower()
                t_stems = {cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", c_name + " " + q_text) if w not in cls.NOISE_STOPWORDS}
                if not subject_words or any(st in t_stems for st in subject_words):
                    matching_tasks_by_subject.append(task)

            if matching_tasks_by_subject:
                target_task: Optional[Dict[str, Any]] = None
                if ordinal_val == -1:
                    # "previous" / "earlier" / "last": pick most recent paused matching task
                    candidates = [t for t in matching_tasks_by_subject if t.get("id") != active_id]
                    target_task = candidates[-1] if candidates else matching_tasks_by_subject[-1]
                elif 0 <= ordinal_val < len(matching_tasks_by_subject):
                    target_task = matching_tasks_by_subject[ordinal_val]

                if target_task is not None:
                    return cls._build_return_resolution(text, target_name, match_end, target_task, active_task)

        target_words = [
            cls._stem_noun(w)
            for w in re.findall(r"[a-zA-Z0-9]+", target_name)
            if w not in cls.NOISE_STOPWORDS and len(w) > 1
        ]
        if not target_words:
            return None
        target_set = set(target_words)

        scored_matches: List[Tuple[float, Dict[str, Any]]] = []
        target_eval = None
        target_candidate_ids: Set[str] = set()
        target_candidate_names: Set[str] = set()

        for task in existing_tasks:
            cat_name = str(task.get("resolved_category_name") or task.get("category") or task.get("category_name") or "").lower().strip()
            query = str(task.get("search_query") or "").lower().strip()
            if not cat_name and not query:
                continue

            cat_stems = [cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", cat_name) if w not in cls.NOISE_STOPWORDS]
            query_stems = [cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", query) if w not in cls.NOISE_STOPWORDS]
            all_stems = set(cat_stems) | set(query_stems)

            overlap_cat = target_set & set(cat_stems)
            overlap_all = target_set & all_stems

            taxonomy_matched = False
            if not overlap_all:
                if target_eval is None:
                    try:
                        target_eval = CategoryResolver.resolve_category_with_evaluation_sync(target_name)
                    except Exception:
                        target_eval = {}
                    if target_eval.get("category_id"):
                        target_candidate_ids.add(str(target_eval["category_id"]))
                    if target_eval.get("category_name"):
                        target_candidate_names.add(str(target_eval["category_name"]).lower())
                    for c in target_eval.get("candidates", []):
                        if c.get("categoryId"):
                            target_candidate_ids.add(str(c["categoryId"]))
                        if c.get("categoryName"):
                            target_candidate_names.add(str(c["categoryName"]).lower())

                t_cid = str(task.get("resolved_category_id") or task.get("category_id") or "")
                if not t_cid and cat_name:
                    try:
                        t_resolved_cid, _, _ = CategoryResolver.resolve_category_sync(cat_name)
                        if t_resolved_cid:
                            t_cid = str(t_resolved_cid)
                    except Exception:
                        pass

                if (t_cid and t_cid in target_candidate_ids) or (cat_name and any(cat_name in cn or cn in cat_name for cn in target_candidate_names)):
                    taxonomy_matched = True

            if not overlap_all and not taxonomy_matched:
                continue

            score = 0.0
            cat_clean = " ".join(cat_stems)
            target_clean = " ".join(target_words)

            # Exact phrase equality gets top specificity score
            if cat_clean == target_clean or cat_name == target_name:
                score += 100.0
            elif target_set <= set(cat_stems):
                # All requested target tokens present in category name
                coverage_bonus = 60.0
                extra_penalty = 5.0 * max(0, len(set(cat_stems) - target_set))
                score += coverage_bonus - extra_penalty
            elif target_set <= all_stems:
                # All requested target tokens present across search query + category
                score += 45.0 - 2.0 * max(0, len(set(cat_stems) - target_set))
            elif overlap_all:
                # Partial match (e.g. "business laptop" partially overlapping "gaming laptop")
                coverage = len(overlap_all) / max(1, len(target_set))
                score += 20.0 * coverage
            elif taxonomy_matched:
                score += 40.0

            # Accessories penalty when user asks for main device ("smartphone" vs "smartphone accessories")
            if "accessories" in all_stems and "accessory" not in target_set and "accessories" not in target_name:
                score -= 25.0

            # Prefer paused tasks when user says "go back to" / "return to"
            if task.get("id") != active_id and str(task.get("status") or "").upper() == "PAUSED":
                score += 2.0

            scored_matches.append((score, task))

        if not scored_matches:
            return None

        scored_matches.sort(key=lambda x: x[0], reverse=True)
        top_score, best_task = scored_matches[0]

        # Check for genuine ambiguity: multiple distinct tasks tied within 0.5 points at top score
        tied = [t for sc, t in scored_matches if abs(sc - top_score) <= 0.5]
        distinct_tasks = {t.get("id") for t in tied}
        if len(distinct_tasks) > 1:
            names = [str(t.get("search_query") or t.get("resolved_category_name") or t.get("category") or t["id"]) for t in tied]
            q_clarify = f"You have multiple matching searches ({', '.join(dict.fromkeys(names))}). Which one would you like to return to?"
            return TaskResolution(
                action=TaskResolutionAction.CLARIFY,
                ambiguous_candidates=[
                    {"task_id": t["id"], "category_name": t.get("resolved_category_name") or t.get("category"), "search_query": t.get("search_query")}
                    for t in tied
                ],
                clarification_question=q_clarify,
                reason=f"Ambiguous restore target '{target_name}' matched multiple tasks: {names}",
            )

        return cls._build_return_resolution(text, target_name, match_end, best_task, active_task)

    @classmethod
    def _parse_ast_dict(cls, text: str) -> Optional[Dict[str, Any]]:
        """Compile natural language or boolean constraint text into serialized FilterAST."""
        if not text or not str(text).strip():
            return None
        try:
            from backend.filters.filter_ast import parse_filter_ast, ast_to_dict

            ast = parse_filter_ast(text)
            return ast_to_dict(ast) if ast is not None else None
        except Exception:
            return None

    @classmethod
    def _detect_filter_removal(cls, text: str) -> tuple[List[str], bool]:
        """Detect explicit remove/clear filter commands and return (removed_fields, clear_all)."""
        low = str(text or "").lower().strip()
        if re.search(r"\b(?:clear|reset|remove|drop)\s+(?:all\s+)?(?:the\s+)?filters?\b", low):
            return [], True
        if not re.search(r"\b(?:remove|drop|delete|clear|unset|no\s+longer\s+need)\b", low):
            return [], False
        fields: List[str] = []
        mapping = (
            ("price", r"\b(?:price|budget|cost)\b"),
            ("brand", r"\b(?:brand|brands|maker)\b"),
            ("condition", r"\b(?:condition|conditions)\b"),
            ("color", r"\b(?:color|colour|colors)\b"),
            ("size", r"\b(?:size|shoe\s*size|clothing\s*size|apparel\s*size|ring\s*size|dimensions?)\b"),
            ("ram", r"\b(?:ram|memory)\b"),
            ("storage", r"\b(?:storage|ssd|hard\s+drive)\b"),
            ("gpu", r"\b(?:gpu|graphics)\b"),
            ("panel", r"\b(?:panel)\b"),
            ("refresh_rate", r"\b(?:refresh\s*rate|hz)\b"),
            ("resolution", r"\b(?:resolution|4k)\b"),
            ("material", r"\b(?:material|fabric|wood|metal|leather)\b"),
            ("finish", r"\b(?:finish|shade|tone)\b"),
            ("style", r"\b(?:style|design|pattern)\b"),
            ("capacity", r"\b(?:capacity|volume|wattage|power|voltage)\b"),
            ("connectivity", r"\b(?:connectivity|wireless|bluetooth|wifi)\b"),
            ("compatibility", r"\b(?:compatibility|fit|fitment|fits)\b"),
            ("department", r"\b(?:department|gender)\b"),
            ("placement", r"\b(?:placement|location)\b"),
            ("purpose", r"\b(?:purpose|intended\s+use|use\s+case)\b"),
        )
        for field_key, pat in mapping:
            if re.search(pat, low):
                fields.append(field_key)
        return fields, False

    # Already on requested task -> check if there is also a trailing refinement
    @classmethod
    def _build_return_resolution(
        cls,
        text: str,
        target_name: str,
        match_end: int,
        best_task: Dict[str, Any],
        active_task: Optional[Dict[str, Any]],
    ) -> TaskResolution:
        tail_text = text[match_end:].strip()
        tail_budget, _, _ = cls._extract_budget_details(tail_text) if tail_text else (None, None, None)
        tail_specs = cls._extract_simple_specs(tail_text) if tail_text else {}
        tail_ast = cls._parse_ast_dict(tail_text) if tail_text else None

        if active_task and best_task["id"] == active_task["id"]:
            return TaskResolution(
                action=TaskResolutionAction.CONTINUE_TASK,
                target_task_id=best_task["id"],
                category_id=best_task.get("resolved_category_id") or best_task.get("category_id"),
                category_name=best_task.get("resolved_category_name") or best_task.get("category"),
                extracted_budget=tail_budget,
                extracted_requirements=tail_specs,
                filter_ast=tail_ast,
                reason="Already on requested task",
            )

        return TaskResolution(
            action=TaskResolutionAction.RESTORE_TASK,
            target_task_id=best_task["id"],
            category_id=best_task.get("resolved_category_id") or best_task.get("category_id"),
            category_name=best_task.get("resolved_category_name") or best_task.get("category"),
            search_query=best_task.get("search_query"),
            extracted_budget=tail_budget,
            extracted_requirements=tail_specs,
            filter_ast=tail_ast,
            reason=f"Restoring previous task for '{target_name}'",
            should_pause_current=True,
        )

    # ----------------------------------------------------------------------
    # 2. Intent Upgrade
    # ----------------------------------------------------------------------

    @classmethod
    def _check_intent_upgrade(
        cls, text: str, active_task: Dict[str, Any]
    ) -> Optional[TaskResolution]:
        """Detect if user moves from exploration to purchase intent without category change."""
        is_purchase_signal = any(p.search(text) for p in cls.PURCHASE_INTENT_PATTERNS)
        if not is_purchase_signal:
            return None

        # Defense-in-depth: Never upgrade intent on the active task if a distinct product or category is present
        if cls._check_new_category(text, active_task) is not None:
            return None

        budget_val, bmin, bmax = cls._extract_budget_details(text)
        return TaskResolution(
            action=TaskResolutionAction.UPDATE_INTENT,
            target_task_id=active_task["id"],
            intent="purchase",
            purchase_stage="ready_to_purchase",
            extracted_budget=budget_val,
            budget_min=bmin,
            budget_max=bmax,
            filter_ast=cls._parse_ast_dict(text),
            reason="User transitioned to active purchase intent",
        )

    # ----------------------------------------------------------------------
    # 3. Universal Category-Switch Detection
    # ----------------------------------------------------------------------

    @classmethod
    def _check_new_category(
        cls, text: str, active_task: Optional[Dict[str, Any]]
    ) -> Optional[TaskResolution]:
        """Detect if user introduces a genuinely new product objective across arbitrary categories."""
        low = str(text or "").strip().lower()
        if active_task:
            if re.match(r"^(?:make|change|switch|keep|set)\s+it\b", low):
                return None
            removed_fields, clear_all = cls._detect_filter_removal(text)
            if clear_all or removed_fields:
                return None
        if not low:
            return None

        # Non-category directives: comparisons, pure questions (not 'can you find me a...'), ordinal picks
        if any(p.search(text) for p in cls.COMPARISON_PATTERNS):
            return None
        if (
            re.match(r"^(?:what|which|how|why|does|do|is|are|will|would)\b", low)
            and not re.search(r"\b(?:switch|move)\s+to\b", low)
            and not re.match(r"^(?:what|how)\s+about\b", low)
        ):
            return None
        # Consultative / recommendation questions mid-utterance (e.g. "portable which brand is best", "what do you recommend", "which brand is good")
        if active_task and re.search(
            r"\b(?:which|what)\s+(?:brand|brands|options?|model|type|make)\s+(?:is|are)\s+(?:best|good|recommended|popular|top)\b"
            r"|\b(?:suggest|recommend)\s+(?:some|a\s+few|any)?\s*(?:brands?|options?|models?)\b"
            r"|\b(?:which|what)\s+(?:is|are)\s+(?:the\s+)?(?:best|better|top)\s+(?:brand|brands|option|options)\b",
            low,
        ):
            return None
        # Cart, shopping-bag, and direct cart navigation actions are never a new product category.
        # Use strict word-boundary phrases so product queries like "buy bag for travelling" (contains "in")
        # or "laptop bag in black" are NEVER misclassified as cart navigation!
        _is_product_buy_bag = bool(
            re.search(r"\b(?:buy|purchase|need|want|find|search|looking\s+for|shop\s+for|suggest|recommend)\b", low)
        ) and not re.search(r"\b(?:my|the|shopping)\s+(?:cart|bag|basket)\b", low)
        _is_cart_nav = bool(
            re.search(
                r"\b(?:my|the|shopping)\s+(?:cart|bag|basket)\b"
                r"|\b(?:add|put|save|insert|remove|clear|empty|view|show|open|check|inspect)\s+(?:it\s+|this\s+|that\s+)?(?:to|in|into|from)?\s*(?:my\s+|the\s+|shopping\s+)?(?:cart|bag|basket)\b",
                low,
            )
        )
        if _is_cart_nav and not _is_product_buy_bag:
            return None
        if re.match(r"^(?:open|select|pick|choose|view|show|remove|clear|delete|exclude|avoid|add|put|save|insert|checkout)\s+(?:(?:it|this|that)\s+)?(?:to\s+)?(?:me\s+)?(?:my\s+|the\s+)?(?:cart|bag|basket)\b", low):
            return None
        if re.match(r"^(?:open|select|pick|choose|view|remove|clear|delete|exclude|avoid|add|put|save|insert|checkout)\b", low):
            return None
        if re.search(r"\b(?:first|second|third|fourth|fifth|last|top|cheaper|cheapest)\s*(?:one|option|item|choice)?\b", low) or re.match(r"^(?:i\s+want|i'll\s+take|give\s+me|show\s+me|buy|get)\s*(?:the\s+)?(?:first|second|third|fourth|fifth|last)\b", low):
            return None
        if active_task:
            if re.search(r"\b(?:other|different|alternative|more|all)\s+brands?\b", low):
                return None
            if re.search(r"\b(?:better|higher|top|trusted)\s+(?:seller\s+)?ratings?\b", low):
                return None
            if re.search(r"\b(?:increase|raise|change|update)\s+(?:my\s+)?budget\b", low):
                return None
            if re.search(r"\b(?:more|something\s+more)\s+(?:comfortable|ergonomic|affordable|cheap)\b", low):
                return None
            if re.search(r"\b(?:never\s*mind|forget)\b", low):
                return None
        try:
            from artemis.memory.multi_turn_merger import MultiTurnMerger
            if MultiTurnMerger.extract_target_index(text) is not None:
                return None
        except Exception:
            pass

        # Pure conversational continuation answer to a previous interview slot is never a new category
        if re.match(r"^(?:(?:i\s+)?(?:will\s+)?(?:mainly\s+|mostly\s+)?(?:use|need|want)(?:\s+it)?\s+for\s+|it\'s\s+for\s+)", low):
            return None

        exclusions, safe_text = cls._extract_exclusions_and_mask(text)
        obj = cls._extract_product_objective(text, safe_text)
        core_product = obj["core_product"]
        head_noun = obj["head_noun"]

        # Crucial guard: If NO substantive product noun remains after stripping budgets,
        # specs, materials, colors, brands, and generic placeholders ("ones", "options", "products"),
        # or if the head noun is purely conversational ("use", "need", "want"),
        # it is ALWAYS a refinement on the active task (never suppressed by keyword collisions).
        if not core_product or not head_noun or head_noun in {"use", "need", "want"}:
            return None

        # Filter-attribute-only answers (e.g. "Pink color and used condition", "Walnut finish",
        # "Under $500 budget") are refinements on the active task's filters, NOT standalone new
        # product objectives. Attribute nouns must never spawn a fresh product task.
        if str(head_noun or core_product or "").strip().lower() in cls.ATTRIBUTE_NOUNS:
            return None

        # Check taxonomy resolution when available (cached/live)
        cat_id, cat_name, _ = CategoryResolver.resolve_category_sync(core_product)
        if (not cat_id or not cat_name) and head_noun and core_product.lower() != head_noun and " " not in core_product:
            cat_id, cat_name, _ = CategoryResolver.resolve_category_sync(head_noun)

        if not cat_id or not cat_name:
            if active_task and not obj["has_switch_marker"] and not obj["has_search_verb"]:
                active_cat_name = str(active_task.get("resolved_category_name") or active_task.get("category") or active_task.get("category_name") or "").lower().strip()
                active_query = str(active_task.get("search_query") or "").lower().strip()
                active_obj = cls._extract_product_objective(active_cat_name or active_query, active_cat_name or active_query)
                active_head = active_obj["head_noun"] or cls._stem_noun(
                    (re.findall(r"[a-zA-Z0-9]+", active_cat_name or active_query) or [""])[-1]
                )
                active_tokens = (
                    set(active_obj.get("substantive_tokens") or [])
                    | {cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", active_cat_name) if w not in cls.NOISE_STOPWORDS}
                    | {cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", active_query) if w not in cls.NOISE_STOPWORDS}
                )
                head_differs_pre = bool(
                    head_noun
                    and active_head
                    and head_noun != active_head
                    and head_noun not in active_tokens
                )
                if not head_differs_pre or not core_product or head_noun in cls.GENERIC_PLACEHOLDERS:
                    # When an active shopping task exists, unresolvable descriptive/aspect tokens
                    # or typos (e.g. "larhge jamboo", "pink and used") must NEVER manufacture a synthetic
                    # category ID to switch tasks; they are continuations/refinements on the active task.
                    return None
            cat_name = obj["product"] or core_product
            cat_id = "cat:" + re.sub(r"[^a-z0-9]+", "-", str(cat_name).strip().lower()).strip("-")
            if not cat_id or cat_id == "cat:":
                return None

        if active_task:
            active_cat_id = str(active_task.get("resolved_category_id") or active_task.get("category_id") or "")
            active_cat_name = str(active_task.get("resolved_category_name") or active_task.get("category") or active_task.get("category_name") or "").lower().strip()
            active_query = str(active_task.get("search_query") or "").lower().strip()

            active_obj = cls._extract_product_objective(active_cat_name or active_query, active_cat_name or active_query)
            active_head = active_obj["head_noun"] or cls._stem_noun(
                (re.findall(r"[a-zA-Z0-9]+", active_cat_name or active_query) or [""])[-1]
            )
            active_tokens = (
                set(active_obj.get("substantive_tokens") or [])
                | {cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", active_cat_name) if w not in cls.NOISE_STOPWORDS}
                | {cls._stem_noun(w) for w in re.findall(r"[a-zA-Z0-9]+", active_query) if w not in cls.NOISE_STOPWORDS}
            )
            new_tokens = set(obj.get("substantive_tokens") or [])

            # Check whether this is genuinely a distinct category/objective or same-category refinement
            explicit_switch = obj["has_switch_marker"]

            # If the active task is currently waiting on an interview answer (pending_slot),
            # never switch tasks without an explicit switch marker!
            active_state = {}
            raw_sj = active_task.get("state_json")
            if isinstance(raw_sj, str) and raw_sj.strip():
                try:
                    import json as _jm
                    active_state = _jm.loads(raw_sj)
                except Exception:
                    pass
            elif isinstance(raw_sj, dict):
                active_state = raw_sj

            is_awaiting_interview = bool(
                active_task.get("pending_slot")
                or active_state.get("pending_slot")
                or active_state.get("pending_question")
                or str(active_state.get("workflow_status") or "").upper() in {"INTERVIEWING", "AWAITING_USER_ANSWER"}
            )
            tax_differs = bool(active_cat_id and cat_id and not str(cat_id).startswith("cat:") and cat_id != active_cat_id)
            head_differs = bool(
                head_noun
                and active_head
                and head_noun != active_head
                and head_noun not in active_tokens
            )
            distinct_obj = cls.is_distinct_product_objective(active_query, text, active_cat_name, cat_name)
            has_substantive_specs = bool(
                obj.get("core_product")
                and (
                    len(cls.extract_identity_tokens(text)) >= 1
                    or len(obj.get("substantive_tokens") or []) >= 2
                )
            )
            explicit_new_product_request = bool(
                (obj["has_search_verb"] or explicit_switch) and (head_differs or tax_differs)
            ) or (tax_differs and bool(core_product)) or (head_differs and bool(core_product)) or (distinct_obj and has_substantive_specs)
            if is_awaiting_interview and not explicit_switch and not explicit_new_product_request:
                return None

            # Guard against spurious topic shifts when an active task is in progress:
            # 1. Provisional synthetic category IDs (e.g. "cat:ready-fly", "cat:larhge-jamboo") must NEVER usurp an active task without an explicit switch or search command
            if (
                active_task
                and str(cat_id).startswith("cat:")
                and not explicit_switch
                and not explicit_new_product_request
            ):
                return None

            # 2. Aspect/Subtype Continuation Guard: If the utterance matches known aspect values or aspect names of the active category, it is a continuation
            if active_cat_id and not explicit_switch and not tax_differs and not head_differs and not (distinct_obj and has_substantive_specs):
                try:
                    from backend.ebay.aspect_discovery import AspectDiscovery
                    aspects = AspectDiscovery.get_aspects_for_category_sync(active_cat_id)
                    aspect_vals = [
                        v.get("localizedValue", "").lower()
                        for a in aspects
                        for v in (a.get("aspectValues") or [])
                        if isinstance(v, dict) and v.get("localizedValue")
                    ]
                    aspect_names = [str(a.get("localizedAspectName", "")).lower() for a in aspects if a.get("localizedAspectName")]
                    if any(val in low for val in aspect_vals if len(val) >= 4) or any(name in low for name in aspect_names if len(name) >= 4):
                        return None
                except Exception:
                    pass

            # Distinct product model/brand objective within the same category
            # (e.g. "Find ThinkPad T14" -> "Find HP EliteBook", iPhone 15 -> iPhone 16, ThinkPad T14 -> ThinkPad X1 Carbon)
            product_objective_differs = bool(
                distinct_obj and (obj["has_search_verb"] or explicit_switch or has_substantive_specs)
            )

            # In-category refinement guard: If the head noun matches the active product head (or active tokens)
            # and neither taxonomy nor product brand/model objective changed, phrases like "Find another phone under $500",
            # "Show another option", or "Make it black" are refinements/continuations on the active task.
            if not head_differs and not tax_differs and not product_objective_differs:
                return None

            subtype_differs_with_switch = bool(
                explicit_switch
                and head_differs
                and (new_tokens != active_tokens or "another" in low or "also" in low)
            )

            # Explicit refinement filter on active task (e.g. "Show me HP laptops only", "Dell only", "filter to Lenovo")
            # When active_task exists, restrictive modifiers indicate an in-category filter refinement,
            # NOT a category/task switch, provided there is no explicit switch marker (e.g. "switch to", "instead").
            has_restriction_cue = bool(re.search(r"\b(?:only|just|exclusively|filter\s+to|limit\s+to)\b", low))
            if has_restriction_cue and not explicit_switch and (not head_noun or head_noun == active_head or head_noun in cls.GENERIC_PLACEHOLDERS):
                return None

            is_distinct_objective = tax_differs or head_differs or subtype_differs_with_switch or product_objective_differs
            if not is_distinct_objective:
                return None

            # Do not accidentally switch tasks on a continuation/subtype clarification refining the active product
            if not product_objective_differs and not obj["has_search_verb"] and not explicit_switch and not tax_differs and (head_noun == active_head or (new_tokens & active_tokens)):
                return None

            # Phase 8.4: Short spec/subtype clarification answer (e.g. "1.5 ton inverter split", "16GB RAM 512GB SSD")
            # with no search verb and no explicit switch marker refines the active task rather than creating a new one.
            _words_clean = re.findall(r"[a-z0-9]+", low)
            _is_short_spec_reply = (
                not obj["has_search_verb"]
                and not explicit_switch
                and len(_words_clean) <= 6
                and bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:ton|btu|gb|tb|inch|in|w|watt|v|volt|mm|cm|ft|l|ml|oz|lb|kg|mah|hz)\b", low))
                and bool(re.search(r"\b(?:inverter|non-inverter|split|window|portable|mini|cordless|wireless|wired|electric|manual|automatic|refurbished|used|new)\b", low))
            )
            if _is_short_spec_reply:
                return None

            return cls._build_create_resolution(
                raw_text=text,
                safe_text=safe_text,
                exclusions=exclusions,
                obj=obj,
                cat_id=cat_id,
                cat_name=cat_name,
                should_pause_current=True,
                reason=f"New product category detected: {cat_name}",
            )

        return None

    # ----------------------------------------------------------------------
    # 4. Initial Task Creation & 5. Continuation
    # ----------------------------------------------------------------------

    @classmethod
    def _create_initial_task(cls, text: str) -> TaskResolution:
        """Create the first task for a new conversation with full structured intent."""
        exclusions, safe_text = cls._extract_exclusions_and_mask(text)
        obj = cls._extract_product_objective(text, safe_text)
        if not obj["core_product"] and not obj["clean_search"]:
            return TaskResolution(
                action=TaskResolutionAction.CLARIFY,
                clarification_question="What product would you like help shopping for?",
                reason="No product objective specified in initial request",
            )
        from backend.conversation.semantic_arbiter import extract_functional_intent, MultiSignalSemanticArbiter, ConfidenceTier
        func_obj = extract_functional_intent(text)
        lookup_phrase = func_obj.search_keywords if (func_obj and func_obj.search_keywords) else (obj["core_product"] or obj["clean_search"] or text)
        eval_dict = CategoryResolver.resolve_category_with_evaluation_sync(lookup_phrase)
        cat_id = eval_dict.get("category_id")
        cat_name = eval_dict.get("category_name")
        cands = eval_dict.get("candidates") or []
        eval_status = eval_dict.get("status")
        semantic_res = MultiSignalSemanticArbiter.evaluate(
            text=text,
            active_task=None,
            existing_tasks=[],
            taxonomy_candidates=cands,
            selected_category_id=cat_id,
            selected_category_name=cat_name,
            taxonomy_eval_status=eval_status,
        )

        if semantic_res.confidence_tier == ConfidenceTier.MEDIUM and semantic_res.ambiguous_candidates:
            return TaskResolution(
                action=TaskResolutionAction.CLARIFY,
                category_id=cat_id,
                category_name=cat_name,
                search_query=cls._canonicalize_search_query(obj.get("clean_search") or text),
                ambiguous_candidates=semantic_res.ambiguous_candidates,
                clarification_question=semantic_res.clarification_question,
                reason="Multiple viable product categories detected for query; clarification required",
            )
        elif semantic_res.confidence_tier == ConfidenceTier.LOW:
            return TaskResolution(
                action=TaskResolutionAction.CLARIFY,
                clarification_question=semantic_res.clarification_question or "What product would you like help shopping for?",
                reason="Insufficient evidence to determine product identity with high confidence",
            )

        resolved_name = cat_name or obj["product"] or CategoryResolver.extract_category_search_phrase(text) or text

        return cls._build_create_resolution(
            raw_text=text,
            safe_text=safe_text,
            exclusions=exclusions,
            obj=obj,
            cat_id=cat_id,
            cat_name=resolved_name,
            should_pause_current=False,
            reason="Initial task creation for conversation",
        )

    @classmethod
    def _build_create_resolution(
        cls,
        raw_text: str,
        safe_text: str,
        exclusions: List[Dict[str, Any]],
        obj: Dict[str, Any],
        cat_id: Optional[str],
        cat_name: str,
        should_pause_current: bool,
        reason: str,
    ) -> TaskResolution:
        is_purchase = any(p.search(raw_text) for p in cls.PURCHASE_INTENT_PATTERNS)
        intent = "purchase" if is_purchase else "product_discovery"
        stage = "ready_to_purchase" if is_purchase else "exploring"

        budget_val, bmin, bmax = cls._extract_budget_details(safe_text)
        reqs = cls._extract_simple_specs(raw_text, pre_masked=(exclusions, safe_text), pre_obj=obj)

        if bmin is not None:
            reqs["budget_min"] = bmin
        if bmax is not None:
            reqs["budget_max"] = bmax

        prod_for_search = obj.get("product") or cat_name
        search_q = cls._canonicalize_search_query(obj.get("clean_search") or prod_for_search)
        if obj.get("compatibility"):
            search_q = cls._canonicalize_search_query(f"{prod_for_search} {obj['compatibility']}".strip())
        elif obj.get("portability") and prod_for_search and obj["portability"].lower() not in prod_for_search.lower():
            search_q = cls._canonicalize_search_query(f"{obj['portability']} {prod_for_search}".strip())

        return TaskResolution(
            action=TaskResolutionAction.CREATE_TASK,
            category_id=cat_id,
            category_name=cat_name,
            search_query=search_q,
            intent=intent,
            purchase_stage=stage,
            extracted_budget=budget_val,
            extracted_requirements=reqs,
            filter_ast=cls._parse_ast_dict(raw_text),
            reason=reason,
            should_pause_current=should_pause_current,
            product_head=obj.get("product") or cat_name,
            intended_use=obj.get("intended_use"),
            functional_requirement=obj.get("functional_requirement"),
            environmental_context=obj.get("environmental_context"),
            product_subtype=obj.get("product_subtype"),
            subtype_resolved=obj.get("subtype_resolved"),
            budget_min=bmin,
            budget_max=bmax,
            exclusions=exclusions,
        )

    @classmethod
    def _resolve_continuation(cls, text: str, active_task: Dict[str, Any]) -> TaskResolution:
        """Resolve a follow-up query on the active task without dropping prior structured intent."""
        comparison_indexes: List[int] = []
        for p in cls.COMPARISON_PATTERNS:
            if p.search(text):
                for word, idx in cls.ORDINAL_MAP.items():
                    if re.search(rf"\b{word}\b", text, re.IGNORECASE):
                        if idx not in comparison_indexes:
                            comparison_indexes.append(idx)
                break

        removed_fields, clear_all = cls._detect_filter_removal(text)
        if clear_all or removed_fields:
            exclusions: List[str] = []
            budget_val, bmin, bmax = None, None, None
            reqs: Dict[str, Any] = {}
            ast_dict = None
        else:
            exclusions, safe_text = cls._extract_exclusions_and_mask(text)
            budget_val, bmin, bmax = cls._extract_budget_details(safe_text)
            reqs = cls._extract_simple_specs(
                text,
                pre_masked=(exclusions, safe_text),
                is_continuation=True,
                active_task=active_task,
            )

            if bmin is not None:
                reqs["budget_min"] = bmin
            elif active_task.get("budget_min") is not None:
                reqs["budget_min"] = active_task["budget_min"]

            if bmax is not None:
                reqs["budget_max"] = bmax
            elif active_task.get("budget_max") is not None:
                reqs["budget_max"] = active_task["budget_max"]
            ast_dict = cls._parse_ast_dict(text)

        eff_budget = budget_val if budget_val is not None else active_task.get("budget_max")
        eff_bmin = bmin if bmin is not None else active_task.get("budget_min")
        eff_bmax = bmax if bmax is not None else active_task.get("budget_max")

        return TaskResolution(
            action=TaskResolutionAction.CONTINUE_TASK,
            target_task_id=active_task["id"],
            category_id=active_task.get("resolved_category_id") or active_task.get("category_id"),
            category_name=active_task.get("resolved_category_name") or active_task.get("category"),
            search_query=active_task.get("search_query"),
            intent=active_task.get("intent") or "product_discovery",
            purchase_stage=active_task.get("purchase_stage") or "exploring",
            extracted_budget=eff_budget,
            extracted_requirements=reqs,
            filter_ast=ast_dict,
            removed_fields=removed_fields,
            clear_all_filters=clear_all,
            comparison_indexes=comparison_indexes,
            reason="Continuation on active task",
            budget_min=eff_bmin,
            budget_max=eff_bmax,
            exclusions=exclusions,
            intended_use=reqs.get("intended_use") or active_task.get("intended_use"),
            functional_requirement=reqs.get("functional_requirement") or active_task.get("functional_requirement"),
            environmental_context=reqs.get("environmental_context") or active_task.get("environmental_context"),
            product_head=active_task.get("product_head") or active_task.get("resolved_category_name") or active_task.get("category"),
        )

    # ----------------------------------------------------------------------
    # 5. Attribute, Material, Exclusion & Multi-Value Spec Extraction
    # ----------------------------------------------------------------------

    @classmethod
    def _extract_simple_specs(
        cls,
        text: str,
        pre_masked: Optional[Tuple[List[Dict[str, Any]], str]] = None,
        pre_obj: Optional[Dict[str, Any]] = None,
        is_continuation: bool = False,
        active_task: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Extract product objective, multi-value attributes, exclusions, and hardware specs safely."""
        if not text:
            return {}

        from backend.conversation.adaptive_interview import parse_user_directives

        spec_only_raw, _ = parse_user_directives(text)
        effective_text = spec_only_raw or text

        if pre_masked is not None:
            exclusions, safe_text_orig = pre_masked
            safe_text = parse_user_directives(safe_text_orig)[0] or safe_text_orig
        else:
            exclusions, safe_text = cls._extract_exclusions_and_mask(effective_text)

        obj = pre_obj or cls._extract_product_objective(effective_text, safe_text)
        specs: Dict[str, Any] = {}

        if exclusions:
            specs["exclusions"] = exclusions

        # Structured objective metadata (on continuations never clobber prior product with adjective/budget fragments)
        _NON_PRODUCT_FILLERS = {
            "under", "below", "above", "over", "less", "more", "budget",
            "ergonomic", "cushioned", "cushioning", "armrests", "finish",
            "walnut", "oak", "new", "used", "refurbished", "flexible", "skip",
        }
        cand_prod = str(obj.get("product") or "").strip()
        if cand_prod and not is_continuation and cand_prod.lower() not in _NON_PRODUCT_FILLERS:
            specs["product"] = cand_prod
        if obj.get("material"):
            specs["material"] = obj["material"]
            if obj.get("material_detail") and obj["material_detail"] != obj["material"]:
                specs["material_detail"] = obj["material_detail"]
        if obj.get("intended_use"):
            _cand_use = str(obj["intended_use"]).strip()
            _cand_use_low = _cand_use.lower()
            _mat_low = str(obj.get("material") or "").strip().lower()
            _pending_slot_field = ""
            if is_continuation and isinstance(active_task, dict):
                _ps = active_task.get("pending_slot")
                if not _ps and isinstance(active_task.get("state_json"), dict):
                    _ps = active_task["state_json"].get("pending_slot")
                if isinstance(_ps, dict):
                    _pending_slot_field = str(_ps.get("field") or _ps.get("slot_type") or "").strip().lower()
            _has_explicit_purpose_marker = bool(
                re.search(
                    r"\b(?:use\s+it\s+for|used\s+for|mainly\s+for|mostly\s+for|needed\s+for|intended\s+for|purpose\s+is|workload\s+is|for)\b",
                    effective_text,
                    re.I,
                )
            )
            _is_pure_measurement = bool(
                re.match(r"^\d+(?:\.\d+)?\s*(?:in|inch|inches|\"|cm|mm|ft|gb|tb|mb|oz|lb|lbs|kg|ml|l|w|v|mah)\b", _cand_use_low)
            )
            _is_non_purpose_slot_answer = bool(
                _pending_slot_field
                and _pending_slot_field not in {"intended_use", "use_case", "usage_context", "purpose", "clarification"}
                and not _has_explicit_purpose_marker
            )
            if (
                not _is_non_purpose_slot_answer
                and not _is_pure_measurement
                and (not _mat_low or _cand_use_low != _mat_low)
            ):
                specs["intended_use"] = obj["intended_use"]
                specs["use_case"] = obj["intended_use"]
        if re.search(r"\b(?:microsoft\s+office|ms\s+office|excel|word\s+processing)\b", safe_text, re.I):
            specs["intended_use"] = "office tasks"
            specs["use_case"] = "office tasks"
        if obj.get("functional_requirement"):
            specs["functional_requirement"] = obj["functional_requirement"]
        if obj.get("environmental_context"):
            specs["environmental_context"] = obj["environmental_context"]
        if obj.get("portability"):
            specs["portability"] = obj["portability"]
        if obj.get("compatibility"):
            specs["compatibility"] = obj["compatibility"]
        if obj.get("placement"):
            specs["placement"] = obj["placement"]
        if obj.get("product_subtype") == "unresolved" and not is_continuation:
            specs["product_subtype"] = "unresolved"
            specs["subtype_resolved"] = False
        elif obj.get("subtype_resolved") is True:
            specs["subtype_resolved"] = True
            if obj.get("product_subtype"):
                specs["product_subtype"] = obj["product_subtype"]

        # Budget range endpoints (preserve min/max for "between $500 and $1,500")
        _, bmin, bmax = cls._extract_budget_details(safe_text)
        if bmin is not None:
            specs["budget_min"] = bmin
        if bmax is not None:
            specs["budget_max"] = bmax

        # RAM: Require explicit 'gb' or 'g ram/memory'. Bare 'g' is weight (e.g. 249g drone, 500g coffee).
        ram_matches = []
        for m_ram in re.finditer(r"\b(\d+)\s*(?:gb\b|g\s+(?:ram|memory)\b)(?:\s*(ram|memory))?", safe_text, re.IGNORECASE):
            val_num = int(m_ram.group(1))
            tag = (m_ram.group(2) or "").lower()
            before = safe_text[max(0, m_ram.start() - 15):m_ram.start()].lower()
            after = safe_text[m_ram.end():m_ram.end() + 20].lower()
            is_storage_suffix = bool(re.match(r"^\s*(?:ssd|nvme|hdd|storage|hard\s*drive|drive)\b", after) or re.search(r"\b(?:ssd|nvme|hdd|storage|hard\s*drive)\s*$", before))
            preceding_ram = bool(re.search(r"\b(?:ram|memory)\s*[:=]?\s*$", before, re.IGNORECASE))
            trailing_ram = bool(re.search(r"^(?:\s*(?:or|and|,)\s*\d+\s*gb)*\s*(?:ram|memory)\b", after, re.IGNORECASE))
            is_weight_word = bool(re.search(r"\b(?:weight|weighs?|grams?|drone|coffee|tea|gold|silver|walnuts?|peanuts?)\b", safe_text, re.I))
            if (tag in {"ram", "memory"} or trailing_ram or preceding_ram) and not is_storage_suffix:
                norm_r = f"{val_num}GB"
                if norm_r not in ram_matches:
                    ram_matches.append(norm_r)
            elif not is_storage_suffix and not is_weight_word and val_num in {4, 8, 12, 16, 24, 32, 48, 64, 96, 128}:
                norm_r = f"{val_num}GB"
                if norm_r not in ram_matches:
                    ram_matches.append(norm_r)

        if len(ram_matches) == 1:
            specs["ram"] = ram_matches[0]
        elif len(ram_matches) > 1:
            specs["ram"] = ram_matches[0]
            specs["ram_options"] = ram_matches

        # Preserve captured "with <feature>" and generic technical comma-segment specs
        if obj.get("with_features"):
            preserved_features = []
            for feat in obj["with_features"]:
                f_clean = str(feat or "").strip()
                if f_clean and not re.fullmatch(r"\d+\s*(?:gb|tb)\s*(?:ram|ssd|nvme|hdd|memory|storage)?", f_clean, re.I):
                    preserved_features.append(f_clean)
            if preserved_features:
                specs["features"] = preserved_features

        # SSD / Storage (multi-value aware, handles "256GB or 512GB" and "1TB SSD")
        storage_matches = []
        for m_st in re.finditer(
            r"\b(\d+)\s*(gb|tb)\s*(ssd|nvme|hdd|storage|hard\s*drive|drive)?\b",
            safe_text,
            re.IGNORECASE,
        ):
            val_num = int(m_st.group(1))
            unit = m_st.group(2).upper()
            st_kind = (m_st.group(3) or "").upper()
            after = safe_text[m_st.end():m_st.end() + 20].lower()
            is_ram_ctx = bool(re.match(r"^(?:\s*(?:or|and|,)\s*\d+\s*gb)*\s*(?:ram|memory)\b", after))
            if is_ram_ctx:
                continue
            trailing_ssd = bool(re.search(r"^(?:\s*(?:or|and|,)\s*\d+\s*(?:gb|tb))*\s*(?:ssd|storage|hard\s*drive|drive)\b", after, re.IGNORECASE))
            if st_kind or unit == "TB" or trailing_ssd or val_num >= 128:
                label = f"{val_num}{unit}" + (f" {st_kind}" if st_kind else (" SSD" if trailing_ssd else ""))
                if label not in storage_matches:
                    storage_matches.append(label)

        if len(storage_matches) == 1:
            specs["storage"] = storage_matches[0]
        elif len(storage_matches) > 1:
            specs["storage"] = storage_matches[0]
            specs["storage_options"] = storage_matches

        # Screen Size
        scr_m = re.search(
            r"\b(?:more\s+than|at\s+least|over|above|or\s+more|min(?:imum)?|no\s+less\s+than)?\s*"
            r"(\d{1,2}(?:\.\d+)?)\s*(?:inch|inches|\"|in)\b",
            safe_text,
            re.IGNORECASE,
        )
        if scr_m:
            specs["screen_size"] = f"{scr_m.group(1)} inch"

        # Refresh Rate (Hz) & Resolution & Panel
        hz_matches = []
        for m_hz in re.finditer(r"\b(\d{2,3})\s*hz\b", safe_text, re.IGNORECASE):
            val = f"{m_hz.group(1)}Hz"
            if val not in hz_matches:
                hz_matches.append(val)
        if len(hz_matches) == 1:
            specs["refresh_rate"] = hz_matches[0]
        elif len(hz_matches) > 1:
            specs["refresh_rate"] = hz_matches[0]
            specs["refresh_rate_options"] = hz_matches

        res_m = re.findall(r"\b(4k|8k|1080p|1440p|2160p|qhd|uhd|fhd)\b", safe_text, re.IGNORECASE)
        if res_m:
            res_norm = list(dict.fromkeys(r.upper() for r in res_m))
            specs["resolution"] = res_norm[0] if len(res_norm) == 1 else res_norm

        panel_m = re.findall(r"\b(ips|oled|va|tn|qled|mini-led|amoled|lcd)\b", safe_text, re.IGNORECASE)
        if panel_m:
            p_norm = list(dict.fromkeys(p.upper() for p in panel_m))
            specs["panel"] = p_norm[0] if len(p_norm) == 1 else p_norm

        # Dimensions (e.g. "72x36", "48x24x30") & Footwear/Clothing Size
        dim_m = re.search(r"\b(\d+(?:\.\d+)?\s*(?:x|by)\s*\d+(?:\.\d+)?(?:\s*(?:x|by)\s*\d+(?:\.\d+)?)?)\b", safe_text, re.IGNORECASE)
        if dim_m:
            specs["dimensions"] = dim_m.group(1).lower().replace(" ", "")

        size_m = re.search(r"\bsize\s+([a-z0-9]+(?:\.\d+)?)\b", safe_text, re.IGNORECASE)
        if size_m:
            specs["size"] = size_m.group(1).upper() if size_m.group(1).isalpha() else size_m.group(1)

        # Colors
        color_matches = []
        for c_kw in cls.COLOR_KEYWORDS:
            if re.search(rf"\b{re.escape(c_kw)}\b", safe_text, re.IGNORECASE):
                c_norm = "gray" if c_kw == "grey" else c_kw
                if c_norm not in color_matches:
                    color_matches.append(c_norm)
        if len(color_matches) == 1:
            specs["color"] = color_matches[0]
        elif len(color_matches) > 1:
            specs["color"] = color_matches[0]
            specs["colors"] = color_matches

        # Multi-Value Brands (grounded in taxonomy aspects or dynamic query modifiers; zero static brand dictionaries)
        brand_hits: List[Tuple[int, str]] = []
        target_cid = str((active_task or {}).get("resolved_category_id") or (active_task or {}).get("category_id") or "")
        if not target_cid and obj.get("core_product"):
            try:
                from backend.ebay.category_resolver import CategoryResolver
                c_id, _, _ = CategoryResolver.resolve_category_sync(obj["core_product"])
                if c_id and not str(c_id).startswith("cat:"):
                    target_cid = str(c_id)
            except Exception:
                pass

        allowed_brands = set()
        if target_cid:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                cat_aspects = AspectDiscovery.get_aspects_for_category_sync(target_cid)
                for asp in cat_aspects:
                    if str(asp.get("localizedAspectName", "")).lower() == "brand":
                        for v in (asp.get("aspectValues") or []):
                            if isinstance(v, dict) and v.get("localizedValue"):
                                allowed_brands.add(v["localizedValue"])
            except Exception:
                pass
        # Software Workload Guard: In computing hardware, software suites (e.g. Microsoft Office, Windows, Excel)
        # represent the user's workload/use-case, NOT the hardware brand of the device.
        software_workload_re = re.compile(
            r"\b(?:"
            r"microsoft\s+(?:office|365|excel|word|powerpoint|teams|windows|suite|software)|"
            r"(?:for\s+)?(?:using|run|running|install|store|making|work\s+with)\s+microsoft\b|"
            r"microsoft\b[^\.\,\;]*\b(?:excel|word|powerpoint|office|spreadsheet|report)\b"
            r")",
            re.I,
        )

        for b in allowed_brands:
            b_low = b.lower().strip()
            if (
                b_low in cls.COLOR_KEYWORDS
                or b_low in cls.MATERIAL_KEYWORDS
                or b_low in cls.FEATURE_KEYWORDS
                or b_low in cls.NOISE_STOPWORDS
                or b_low in ("summer", "winter", "spring", "fall", "autumn")
                or (obj.get("environmental_context") and b_low in str(obj["environmental_context"]).lower())
                or (obj.get("intended_use") and b_low in str(obj["intended_use"]).lower())
                or (obj.get("functional_requirement") and b_low in str(obj["functional_requirement"]).lower())
            ):
                continue
            if b_low == "microsoft" and bool(software_workload_re.search(safe_text)):
                continue
            m_b = re.search(rf"\b{re.escape(b)}\b", safe_text, re.IGNORECASE)
            if m_b:
                brand_hits.append((m_b.start(), b))

        # A descriptive leading word is not brand evidence (e.g. "trail" or "brown").
        # Accept an explicit brand declaration when taxonomy has no grounded match.
        if not brand_hits:
            explicit_brand = re.search(r"\bbrand\s*[:=]\s*([\w-]+)", effective_text, re.I)
            if explicit_brand:
                brand_hits.append((explicit_brand.start(1), explicit_brand.group(1)))
        if brand_hits:
            brand_hits.sort(key=lambda x: x[0])
            ordered_brands = list(dict.fromkeys(b_val for _, b_val in brand_hits))
            if len(ordered_brands) == 1:
                specs["brand"] = ordered_brands[0]
            else:
                specs["brand"] = ordered_brands
                specs["brands"] = ordered_brands

        # GPU Models (RTX 4060, RTX 4070, RTX 4080, VRAM size)
        gpu_models = [
            re.sub(r"\s+", " ", gm.group(0).upper()).strip()
            for gm in re.finditer(r"\b(?:rtx|gtx|rx|radeon)\s*\d{3,4}(?:\s*(?:ti|super|xt|m))?\b", safe_text, re.IGNORECASE)
        ]
        gpu_vram = re.search(r"\b(\d+)\s*(?:gb|g)?\s*(?:gpu|vram)\b", safe_text, re.IGNORECASE)
        if gpu_models:
            dedup_gpus = list(dict.fromkeys(gpu_models))
            specs["gpu"] = dedup_gpus[0] if len(dedup_gpus) == 1 else dedup_gpus
            if len(dedup_gpus) > 1:
                specs["gpu_options"] = dedup_gpus
        elif gpu_vram:
            specs["gpu"] = f"{gpu_vram.group(1)}GB"

        # Positive Condition (ONLY on safe_text where negations like 'NOT refurbished' were masked!)
        if re.search(r"\b(?:excellent\s+(?:condition|refurbished)|excellent)\b", safe_text, re.IGNORECASE):
            specs["condition"] = "Excellent - Refurbished"
        elif re.search(r"\b(?:only\s+new|brand\s+new|new\s+(?:condition|products?|ones?|only))\b", safe_text, re.IGNORECASE):
            specs["condition"] = "New"
        elif re.search(r"\b(?:certified\s+refurbished|refurbished|renewed)\b", safe_text, re.IGNORECASE):
            specs["condition"] = "Refurbished"
        elif re.search(r"\b(?:open[-\s]*box)\b", safe_text, re.IGNORECASE):
            specs["condition"] = "Open Box"

        # Common features & connectivity & seating ergonomics / wood finish
        erg_hits: List[str] = []
        for erg_pat, erg_val in (
            (r"\bergonomic\b", "ergonomic"),
            (r"\bcushion(?:ed|ing)?\b|\bpadded\b", "cushioning"),
            (r"\barmrests?\b|\barm\s+rests?\b", "armrests"),
            (r"\blumbar(?:\s+support)?\b", "lumbar support"),
            (r"\bswivel\b", "swivel"),
        ):
            if re.search(erg_pat, safe_text, re.IGNORECASE):
                erg_hits.append(erg_val)
        if erg_hits:
            specs["ergonomics"] = erg_hits
            active_reqs = (active_task or {}).get("requirements") or {}
            u_intent = str(specs.get("intended_use") or active_reqs.get("intended_use") or active_reqs.get("use_case") or (active_task or {}).get("intended_use") or "").strip().lower()
            p_name = str(specs.get("product") or active_reqs.get("product") or (active_task or {}).get("resolved_category_name") or (active_task or {}).get("search_query") or "").strip().lower()
            if not active_reqs.get("subtype_resolved"):
                specs["subtype_resolved"] = True
                if u_intent and p_name:
                    sub_clean = re.sub(r"\s*(?:work|tasks?|use|needs?)$", "", u_intent, flags=re.I).strip()
                    specs["product_subtype"] = f"{sub_clean} {p_name}".strip()
                elif p_name:
                    specs["product_subtype"] = f"ergonomic {p_name}".strip()
                else:
                    specs["product_subtype"] = "ergonomic"

        fin_m = re.search(
            r"\b(walnut|oak|mahogany|cherry|maple|birch|teak|espresso|ash|pine|matte|glossy|brushed|polished)\b(?:\s+(?:finish|tone|stain))?",
            safe_text,
            re.IGNORECASE,
        )
        if fin_m and (
            re.search(r"\b(?:finish|tone|stain)\b", safe_text, re.IGNORECASE)
            or bool(((active_task or {}).get("requirements") or {}).get("material"))
            or bool(specs.get("material"))
            or "wooden" in str((active_task or {}).get("search_query") or "").lower()
        ):
            fin_title = fin_m.group(1).title()
            specs["finish"] = fin_title
            specs.setdefault("color", fin_title.lower())

        if re.search(r"\bsilent\b", safe_text, re.IGNORECASE):
            specs["feature"] = "silent"
        elif re.search(r"\bmechanical\b", safe_text, re.IGNORECASE):
            specs["feature"] = "mechanical"
        if re.search(r"\bunlocked\b", safe_text, re.IGNORECASE):
            specs["lock_status"] = "Unlocked"
        if re.search(r"\bbluetooth\b", safe_text, re.IGNORECASE):
            specs["connectivity"] = "Bluetooth"
        elif re.search(r"\bwireless\b", safe_text, re.IGNORECASE):
            specs["connectivity"] = "Wireless"

        # Delegation control intents ("You decide", "Choose for me", ...) are never
        # persisted as brand / requirement values on a shopping task.
        from backend.conversation.adaptive_interview import is_delegation_value

        if is_delegation_value(specs.get("brand")):
            specs.pop("brand", None)

        return specs
