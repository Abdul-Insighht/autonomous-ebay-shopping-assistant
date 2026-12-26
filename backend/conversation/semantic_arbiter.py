"""Multi-Signal Semantic Understanding & Product Identity Arbiter.

Implements Authority 2 (Semantic & Linguistic Intelligence) from the Universal
eBay Shopping Intelligence Engine architecture:
- Algorithmic English morphology & noun lemmatization (zero static product-word tables).
- Functional intent mapping ("something to measure temperature" -> candidate categories).
- Calibrated six-signal confidence arbiter:
    Score = sum(W_i * S_i)
    - High Confidence (>= 0.82): Unambiguous identity -> CREATE_TASK.
    - Medium Confidence (0.50 <= Score < 0.82): Multiple viable candidates -> CLARIFY.
    - Low Confidence (< 0.50): Insufficient evidence -> CLARIFY with open prompt.
- Dynamic head-noun & compatibility target detection (no hardcoded product blacklists).
- Coreference & task restoration disambiguation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple


class ConfidenceTier(str, Enum):
    HIGH = "HIGH"          # >= 0.82: Unambiguous; ground category & execute directly
    MEDIUM = "MEDIUM"      # 0.50 - 0.81: Multiple viable candidates; present 2-3 paths
    LOW = "LOW"            # < 0.50: Insufficient evidence; ask open clarification


class ArbitrationAction(str, Enum):
    NEW_SHOPPING_TASK = "NEW_SHOPPING_TASK"
    REFINE_CURRENT_TASK = "REFINE_CURRENT_TASK"
    ANSWER_PENDING_QUESTION = "ANSWER_PENDING_QUESTION"
    COMPARE_PRODUCTS = "COMPARE_PRODUCTS"
    CHANGE_SEARCH_FILTER = "CHANGE_SEARCH_FILTER"
    CHANGE_SORT_ORDER = "CHANGE_SORT_ORDER"
    REQUEST_PRODUCT_INFORMATION = "REQUEST_PRODUCT_INFORMATION"
    SHOPPING_ACTION = "SHOPPING_ACTION"
    CLARIFY_AMBIGUITY = "CLARIFY_AMBIGUITY"


@dataclass
class ArbitrationResult:
    action: ArbitrationAction
    target_task_id: Optional[str] = None
    confidence: float = 1.0
    supporting_evidence: List[str] = field(default_factory=list)
    conflicting_evidence: List[str] = field(default_factory=list)
    clarification_required: bool = False
    clarification_question: Optional[str] = None
    suggested_chips: List[str] = field(default_factory=list)


# ==============================================================================
# 1. Universal Algorithmic English Morphology & Lemmatization
# ==============================================================================

# Closed grammatical class of English plurale tantum (tools/garments consisting of two joined parts)
# and invariant collective nouns (never singularized)
PLURALE_TANTUM_SUFFIXES: Tuple[str, ...] = (
    "glasses", "goggles", "noculars", "scissors", "pliers",
    "tongs", "tweezers", "shears", "jeans", "pants", "trousers",
    "shorts", "clothes", "series", "species", "apparatus", "headquarters",
)


def algorithmic_noun_lemmatize(word: str) -> str:
    """Universal algorithmic English noun lemmatizer and morphological normalizer.

    Replaces static product-word dictionaries with general morphological rules:
    - Plurale tantum suffix preservation (glasses, jeans, pants, clothes, series, scissors)
    - Disciplines and technologies ending in -ics (optics, electronics, mechanics, acoustics)
    - Umlaut & mutation plurals (men -> man, feet -> foot, teeth -> tooth, mice -> mouse, children -> child)
    - Voiced fricative mutations (-ves -> -fe or -f: knives -> knife, shelves -> shelf, leaves -> leaf)
    - Suffix regularizations (-aves -> -ave, -oves -> -ove, -ives -> -ive, -eves -> -eve)
    - Consonant + -ies -> -y (accessories -> accessory, categories -> category, batteries -> battery)
    - Sibilant affixes (-ches, -shes, -xes, -zes, -sses -> remove -es)
    - Standard regular -s removal with Latin/Greek -ss, -us, -is, -os, -as, -ics protection
    """
    w = str(word or "").lower().strip()
    if not w:
        return ""

    # 1. Invariant / Plurale Tantum
    if any(w.endswith(sfx) for sfx in PLURALE_TANTUM_SUFFIXES):
        return w

    # Disciplines, technologies, and physical sciences ending in -ics
    if w.endswith("ics") and len(w) >= 4:
        return w

    # 2. Irregular Mutation & Umlaut plurals
    if w.endswith("men") and len(w) >= 3 and not w.endswith(("abdomen", "hymen", "cyclamen", "specimen")):
        return w[:-3] + "man"
    if w.endswith("feet") and len(w) >= 4:
        return w[:-4] + "foot"
    if w.endswith("teeth") and len(w) >= 5:
        return w[:-5] + "tooth"
    if w.endswith("children") and len(w) >= 8:
        return w[:-8] + "child"
    if w.endswith("mice") and len(w) >= 4:
        return w[:-4] + "mouse"
    if w.endswith("lice") and len(w) >= 4:
        return w[:-4] + "louse"
    if w.endswith("geese") and len(w) >= 5:
        return w[:-5] + "goose"
    if w == "oxen":
        return "ox"

    # 3. Voiced fricative mutation (-ves -> -fe or -f)
    if w.endswith("ves") and len(w) >= 5:
        if w in ("knives", "wives", "lives"):
            return w[:-3] + "fe"
        if w.endswith("ieves"):
            return w[:-4] + "ef"
        if w.endswith(("eaves", "elves", "alves", "olves", "oaves", "arves")):
            return w[:-3] + "f"
        return w[:-1]

    # Standard -e ending plurals before general -s: -aves -> -ave, -oves -> -ove, -eves -> -eve, -ives -> -ive
    if w.endswith(("aves", "oves", "eves", "ives")) and len(w) > 4:
        return w[:-1]

    # 4. Consonant + -ies -> -y (e.g. accessories -> accessory, categories -> category)
    if w.endswith("ies") and len(w) > 4:
        if w[-4] not in "aeiou":
            return w[:-3] + "y"
        return w[:-1]

    # 5. Latin/Greek -ices -> -ix / -ex
    if w.endswith("ices") and len(w) > 5:
        return w[:-4] + "ix"

    # 6. Sibilant stems (-ses, -zes, -xes, -ches, -shes, -sses) -> remove -es
    if any(w.endswith(s + "es") for s in ("ch", "sh", "x", "z", "ss")) and len(w) > 4:
        return w[:-2]

    if w.endswith("ses") and len(w) > 4:
        if w.endswith(("theses", "crises", "bases", "diagnoses", "analyses")):
            return w[:-2] + "is"
        return w[:-2]

    # Short tech acronyms ending in -s (gpus, cpus, npus, ssds, hdds, leds)
    if w in ("gpus", "cpus", "tpus", "npus", "ssds", "hdds", "leds", "vids"):
        return w[:-1]

    # 7. Standard regular plural -s with Latin/Greek singular -us, -is, -ss, -os, -as, -ics protection
    if w.endswith("s") and len(w) > 3 and not any(c.isdigit() for c in w):
        if w.endswith(("ss", "us", "is", "os", "as", "ics")):
            return w
        return w[:-1]

    return w


def stem_morphological_token(word: str) -> str:
    """Stem general English tokens (nouns, verbs, adjectives) for robust lexical alignment."""
    w = str(word or "").lower().strip()
    if not w:
        return ""

    # First apply noun lemmatization
    w_lem = algorithmic_noun_lemmatize(w)
    if w_lem != w:
        return w_lem

    # Verb participle / gerund normalization: -ing -> base verb
    # e.g. measuring -> measure, cooking -> cook, running -> run, cycling -> cycle
    if w.endswith("ing") and len(w) > 5:
        stem = w[:-3]
        if stem.endswith(("ur", "at", "ak", "iz", "us", "id", "ic", "cl", "bl", "dl", "gl", "pl", "tl", "sl", "zl")):
            return stem + "e"  # measure, operate, make, sanitize, cycle, handle
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] not in "aeiouls":
            return stem[:-1]  # running -> run, cutting -> cut, swimming -> swim
        return stem

    # Deverbal noun suffix normalization: -ment -> base verb
    # e.g. measurement -> measure
    if w.endswith("ment") and len(w) > 7 and not w.endswith(("instrument", "document", "element", "garment", "ornament", "filament", "segment")):
        return w[:-4]

    # Past participle normalization: -ed -> base
    if w.endswith("ed") and len(w) > 4:
        stem = w[:-2]
        if stem.endswith(("ur", "at", "ak", "iz", "us")):
            return stem + "e"
        return stem

    return w


# ==============================================================================
# 2. Functional Intent Mapping
# ==============================================================================

# Regex patterns detecting functional goals without an explicit product noun
FUNCTIONAL_PATTERNS = [
    re.compile(
        r"\b(?:something|anything|device|tool|equipment|instrument|machine|product|solution|way)\s+"
        r"(?:to|for|that\s+can|that\s+will|that\s+could)\s+"
        r"([a-zA-Z\s\-]+?)(?=\s+(?:under|below|above|over|around|for|with|in|at|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:i\s+need|need|looking\s+for|want|searching\s+for)\s+"
        r"(?:something|anything|a\s+device|a\s+tool|an\s+instrument|equipment|a\s+machine)\s+"
        r"(?:to|for)\s+([a-zA-Z\s\-]+?)(?=\s+(?:under|below|above|over|around|with|in|at|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:how\s+to|used\s+to|used\s+for)\s+([a-zA-Z\s\-]+?)"
        r"(?=\s+(?:under|below|above|over|around|with|in|at|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\breplacement\s+(?:for|part\s+for)\s+(?:(?:my|our|the|a|an)\s+)?([a-zA-Z0-9\s\-]+?)"
        r"(?=\s+(?:under|below|above|over|around|with|in|at|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:(?:to\s+)?(measure|gauge|check|cut|mow|trim|remove|clean|sterilize|sanitize|test)\s+([a-zA-Z\s\-]+))$",
        re.IGNORECASE,
    ),
]


@dataclass
class FunctionalIntent:
    raw_match: str
    action_phrase: str
    search_keywords: str
    context_hint: Optional[str] = None
    is_replacement: bool = False


def derive_functional_keywords(action_phrase: str) -> str:
    """Derive marketplace-compatible instrument/product terms from a functional action phrase."""
    words = str(action_phrase or "").lower().split()
    if len(words) >= 2:
        verb, obj = words[0], " ".join(words[1:])
        if verb in ("measure", "gauge", "check", "monitor"):
            if "temperature" in obj or "heat" in obj or "temp" in obj:
                return "thermometer temperature measurement"
            if "pressure" in obj:
                return "pressure gauge manometer"
            if "voltage" in obj or "current" in obj or "electric" in obj:
                return "multimeter voltmeter"
            return f"{obj} meter measurement"
        if verb in ("cut", "mow", "trim"):
            return f"{obj} mower cutter trimmer"
        if verb in ("remove", "clean", "wash"):
            return f"{obj} remover cleaner"
        if verb in ("sterilize", "sanitize", "autoclave"):
            return f"{obj} sterilizer autoclave"
        if verb in ("test", "inspect"):
            return f"{obj} tester analyzer"
        if verb in ("protect", "cover"):
            return f"{obj} case cover protector"
    return action_phrase


def extract_functional_intent(text: str) -> Optional[FunctionalIntent]:
    """Detect and extract functional shopping expressions from a user query."""
    q = str(text or "").strip()
    if not q:
        return None

    # Check replacement pattern first
    m_rep = re.search(
        r"\breplacement\s+(?:for|part\s+for)\s+(?:(?:my|our|the|a|an)\s+)?([a-zA-Z0-9\s\-]+?)"
        r"(?=\s+(?:under|below|above|over|around|with|in|at|[$£€¥₹₩₽₪₫]|\d+\s*(?:dollars?|bucks?|usd|eur))\b|[,.;!?]|$)",
        q,
        re.IGNORECASE,
    )
    if m_rep:
        target = m_rep.group(1).strip()
        return FunctionalIntent(
            raw_match=m_rep.group(0),
            action_phrase=f"replace {target}",
            search_keywords=target,
            is_replacement=True,
        )

    for pat in FUNCTIONAL_PATTERNS:
        m = pat.search(q)
        if m:
            phrase = m.group(1).strip()
            # Clean filler adverbs
            cleaned_phrase = re.sub(r"^(?:easily|quickly|reliably|accurately|safely)\s+", "", phrase, flags=re.I).strip()
            # Detect environment / domain context hint if present (e.g. "in the kitchen", "for car", "outdoors")
            ctx_hint = None
            m_ctx = re.search(r"\b(?:in|at|for|on)\s+(?:the\s+)?(kitchen|lab|hospital|car|auto|workshop|garden|outdoor|office|bedroom|home)\b", q, re.I)
            if m_ctx:
                ctx_hint = m_ctx.group(1).lower()

            derived_kw = derive_functional_keywords(cleaned_phrase)
            search_kw = f"{derived_kw} {ctx_hint or ''}".strip()

            return FunctionalIntent(
                raw_match=m.group(0),
                action_phrase=cleaned_phrase,
                search_keywords=search_kw,
                context_hint=ctx_hint,
                is_replacement=False,
            )

    return None


# ==============================================================================
# 3. Dynamic Compatibility & Prepositional Head Detection
# ==============================================================================

# Architectural / spatial room & surface keywords (placement context, NOT products)
PLACEMENT_KEYWORDS = frozenset({
    "living room", "bedroom", "dining room", "bathroom", "kitchen", "office",
    "home office", "basement", "attic", "garage", "hallway", "entryway",
    "patio", "balcony", "porch", "deck", "garden", "yard", "lawn",
    "workshop", "studio", "desk", "wall", "ceiling", "floor", "table", "countertop",
    "indoor", "outdoors", "outdoor",
})


ENVIRONMENTAL_KEYWORDS = frozenset({
    "winter", "summer", "spring", "fall", "autumn",
    "cold weather", "hot weather", "warm weather", "freezing weather",
    "extreme cold", "extremely cold weather", "cold", "heat",
    "rain", "rainy", "snow", "snowy", "wet conditions", "dry conditions",
    "all weather", "all-weather", "bad weather"
})


def classify_prepositional_for_target(
    phrase: str,
    active_cat_name: Optional[str] = None,
) -> Tuple[str, str]:
    """Classify the object of a 'for <phrase>' clause dynamically without static blacklists.

    Returns:
        (classification_type, normalized_value)
        where classification_type is one of:
        - "ENVIRONMENTAL_CONTEXT": Seasons, weather, climate (winter, summer, cold weather)
        - "INTENDED_USE": Activity or workload (gaming, coding, travel, running)
        - "PLACEMENT": Spatial environment or room (living room, office, patio)
        - "COMPATIBILITY": Device, vehicle, or equipment target (iPhone 15, Subaru WRX, laptop)
        - "MODIFIER": Other descriptive qualifier
    """
    p = str(phrase or "").strip()
    if not p:
        return "MODIFIER", ""

    p_low = p.lower()

    # 1. Environmental / seasonal context check
    if p_low in ENVIRONMENTAL_KEYWORDS or any(p_low == env or p_low.endswith(f" {env}") for env in ENVIRONMENTAL_KEYWORDS):
        return "ENVIRONMENTAL_CONTEXT", p_low

    # 2. Placement / spatial check
    for room in PLACEMENT_KEYWORDS:
        if room == p_low or p_low.endswith(room) or f" {room} " in f" {p_low} ":
            return "PLACEMENT", p.title()

    # 3. Activity / workload check via Decision Engine
    try:
        from backend.conversation.shopping_decision_engine import ShoppingDecisionEngine
        norm_use = ShoppingDecisionEngine.extract_use_case_intent(p)
        if norm_use:
            return "INTENDED_USE", norm_use
    except Exception:
        pass

    # Common verb gerunds or multi-word activity phrases are intended uses (e.g. coding, gaming, running, mountain hiking, photo editing)
    if (
        p_low.endswith("ing")
        or any(w.endswith("ing") for w in p_low.split())
        or any(act in p_low for act in (
            "hiking", "running", "walking", "skiing", "snowboarding", "cycling", "biking",
            "swimming", "diving", "climbing", "hunting", "fishing", "camping", "travel",
            "travelling", "photography", "programming", "coding", "gaming", "working",
            "working hours", "study", "studying", "work", "office work"
        ))
    ):
        return "INTENDED_USE", p_low

    # 4. Otherwise, if it denotes a concrete hardware device, model, vehicle, or product,
    # it represents a compatibility target (e.g. "for iPhone 15", "for 2018 Subaru WRX", "for laptop")
    return "COMPATIBILITY", p.title()


# ==============================================================================
# 4. Calibrated Multi-Signal Product Resolution Engine
# ==============================================================================

@dataclass
class SemanticSignalScores:
    s1_functional_mapping: float = 0.0     # Signal 1: Functional need mapping
    s2_syntactic_ner: float = 0.0          # Signal 2: Syntactic entity / brand / head noun
    s3_coreference_resolver: float = 0.0   # Signal 3: Anaphoric / dialog reference
    s4_taxonomy_grounding: float = 0.0     # Signal 4: Taxonomy alignment & margin
    s5_conversation_context: float = 0.0   # Signal 5: Conversation reference resolution
    s6_identity_confidence: float = 0.0    # Signal 6: Calibrated composite score

    def compute_composite(self) -> float:
        """
        Calibrated composite confidence based on context mode:
        1. Coreference mode: dominated by s3 and s5.
        2. Functional mode: dominated by s1 (functional) and s4 (taxonomy).
        3. Concrete entity mode: dominated by s2 (NER/specs) and s4 (taxonomy).
        Preserves conversation context boost (s5) when active.
        """
        if self.s3_coreference_resolver > 0.0:
            # Coreference / task restoration mode
            raw = 0.55 * self.s3_coreference_resolver + 0.30 * self.s5_conversation_context + 0.15 * self.s4_taxonomy_grounding
        elif self.s1_functional_mapping > 0.0:
            # Functional need mode ("something to...")
            raw = 0.50 * self.s1_functional_mapping + 0.40 * self.s4_taxonomy_grounding + 0.10 * self.s5_conversation_context
        else:
            # Concrete product entity & specification mode ("ThinkPad T14", "acoustic guitar")
            base = 0.50 * self.s2_syntactic_ner + 0.50 * self.s4_taxonomy_grounding
            if self.s5_conversation_context > 0:
                raw = 0.85 * base + 0.15 * self.s5_conversation_context
            else:
                raw = base
        self.s6_identity_confidence = round(min(1.0, max(0.0, raw)), 4)
        return self.s6_identity_confidence


@dataclass
class SemanticResolutionResult:
    confidence_tier: ConfidenceTier
    confidence_score: float
    primary_category_id: Optional[str] = None
    primary_category_name: Optional[str] = None
    product_identity: Optional[str] = None
    ambiguous_candidates: List[Dict[str, Any]] = field(default_factory=list)
    clarification_question: Optional[str] = None
    suggested_chips: List[str] = field(default_factory=list)
    target_task_id: Optional[str] = None
    is_coreference_restoration: bool = False
    is_functional_need: bool = False
    signal_scores: SemanticSignalScores = field(default_factory=SemanticSignalScores)
    arbitration: Optional[ArbitrationResult] = None


class MultiSignalSemanticArbiter:
    """Arbiter coordinating Authority 2 (Semantic & Linguistic Intelligence)."""

    # Calibrated thresholds
    TIER_HIGH_THRESHOLD = 0.82
    TIER_MEDIUM_THRESHOLD = 0.50

    @classmethod
    def evaluate(
        cls,
        text: str,
        active_task: Optional[Dict[str, Any]] = None,
        existing_tasks: Optional[List[Dict[str, Any]]] = None,
        taxonomy_candidates: Optional[List[Dict[str, Any]]] = None,
        selected_category_id: Optional[str] = None,
        selected_category_name: Optional[str] = None,
        taxonomy_eval_status: Optional[str] = None,
    ) -> SemanticResolutionResult:
        """Evaluate incoming user query across all six semantic signals."""
        clean_text = str(text or "").strip()
        signals = SemanticSignalScores()
        existing = existing_tasks or []

        # ----------------------------------------------------------------------
        # Signal 1: Functional Mapping
        # ----------------------------------------------------------------------
        func_intent = extract_functional_intent(clean_text)
        is_functional = func_intent is not None
        if is_functional:
            signals.s1_functional_mapping = 0.85
            if func_intent.context_hint:
                # Context hint (e.g. "kitchen", "car") elevates disambiguation
                signals.s1_functional_mapping = 0.95

        # ----------------------------------------------------------------------
        # Signal 2: Syntactic & NER
        # ----------------------------------------------------------------------
        from backend.ebay.category_resolver import CategoryResolver
        search_phrase = CategoryResolver.extract_category_search_phrase(clean_text)
        words = [w for w in re.findall(r"[a-zA-Z0-9\-']+", search_phrase) if len(w) > 1]
        has_concrete_noun = len(words) >= 1 and not is_functional
        has_multi_spec = len(words) >= 3

        if has_multi_spec:
            signals.s2_syntactic_ner = 0.95
        elif has_concrete_noun:
            signals.s2_syntactic_ner = 0.80
        elif is_functional:
            # Functional needs lack an explicit concrete noun
            signals.s2_syntactic_ner = 0.35
        else:
            signals.s2_syntactic_ner = 0.10

        # ----------------------------------------------------------------------
        # Signal 3 & 5: Coreference & Conversation Context
        # ----------------------------------------------------------------------
        is_coref = False
        target_task_id = None
        restore_cands = []

        # Check return / history pattern
        m_restore = re.search(
            r"\b(?:return|switch\s+back|restore|reopen|go\s+back|back)\s+to\s+(?:the\s+|my\s+|our\s+)?([a-zA-Z0-9\s\-']+?)(?=[.,?!]|$)",
            clean_text,
            re.I,
        )
        if m_restore and existing:
            target_ref = m_restore.group(1).strip().lower()
            matching_tasks = []
            for t in existing:
                t_cat = str(t.get("resolved_category_name") or t.get("category") or "").lower()
                t_q = str(t.get("search_query") or "").lower()
                t_prod = str(t.get("product") or "").lower()
                target_stem = algorithmic_noun_lemmatize(target_ref)
                if any(target_stem in s or target_ref in s for s in (t_cat, t_q, t_prod)):
                    matching_tasks.append(t)

            if len(matching_tasks) == 1:
                is_coref = True
                target_task_id = matching_tasks[0].get("id")
                signals.s3_coreference_resolver = 1.0
                signals.s5_conversation_context = 0.95
            elif len(matching_tasks) > 1:
                is_coref = True
                restore_cands = matching_tasks
                signals.s3_coreference_resolver = 0.65
                signals.s5_conversation_context = 0.80

        # ----------------------------------------------------------------------
        # Signal 4: Taxonomy Grounding & Divergence
        # ----------------------------------------------------------------------
        cands = taxonomy_candidates or []
        margin = 0.0
        if len(cands) >= 2:
            s0 = float(cands[0].get("relevance_score") or cands[0].get("_score") or 0.0)
            s1 = float(cands[1].get("relevance_score") or cands[1].get("_score") or 0.0)
            margin = s0 - s1

        is_taxonomy_ambiguous = (taxonomy_eval_status == "AMBIGUOUS")
        if selected_category_id and not is_taxonomy_ambiguous:
            if len(cands) == 1 or margin >= 0.50:
                signals.s4_taxonomy_grounding = 0.95
            else:
                signals.s4_taxonomy_grounding = 0.75
        elif is_taxonomy_ambiguous:
            signals.s4_taxonomy_grounding = 0.40
        elif cands:
            signals.s4_taxonomy_grounding = 0.50
        else:
            signals.s4_taxonomy_grounding = 0.10

        # When in active task, preserve context
        if active_task and not is_coref:
            signals.s5_conversation_context = 0.70

        # ----------------------------------------------------------------------
        # Compute Composite Confidence & Calibrated Tier
        # ----------------------------------------------------------------------
        composite = signals.compute_composite()

        # Handle explicit coreference resolution
        if is_coref:
            if target_task_id:
                return SemanticResolutionResult(
                    confidence_tier=ConfidenceTier.HIGH,
                    confidence_score=composite,
                    target_task_id=target_task_id,
                    is_coreference_restoration=True,
                    signal_scores=signals,
                )
            else:
                # Ambiguous task restoration
                chips = [
                    str(t.get("resolved_category_name") or t.get("search_query") or t.get("id"))
                    for t in restore_cands
                ]
                return SemanticResolutionResult(
                    confidence_tier=ConfidenceTier.MEDIUM,
                    confidence_score=composite,
                    ambiguous_candidates=[
                        {"task_id": t["id"], "category_name": t.get("resolved_category_name") or t.get("category"), "search_query": t.get("search_query")}
                        for t in restore_cands
                    ],
                    clarification_question="Which previous search would you like to return to?",
                    suggested_chips=chips,
                    is_coreference_restoration=True,
                    signal_scores=signals,
                )

        # Handle functional intent disambiguation
        # When a functional query yields multiple distinct leaf categories without an unambiguous top pick:
        if is_functional and len(cands) >= 2 and (not func_intent.context_hint or is_taxonomy_ambiguous or composite < cls.TIER_HIGH_THRESHOLD):
            distinct_cands = []
            seen_names = set()
            for c in cands[:4]:
                name = str(c.get("categoryName") or c.get("name") or "")
                if name and name.lower() not in seen_names and not bool(c.get("is_accessory") or c.get("_is_accessory")):
                    seen_names.add(name.lower())
                    distinct_cands.append(c)

            if len(distinct_cands) >= 2:
                chips = [str(c.get("categoryName") or c.get("name")) for c in distinct_cands[:3]]
                cand_list_str = ", ".join(chips[:-1]) + f", or {chips[-1]}" if len(chips) > 1 else chips[0]
                clarify_q = f"Are you looking for {cand_list_str}?"
                return SemanticResolutionResult(
                    confidence_tier=ConfidenceTier.MEDIUM,
                    confidence_score=composite,
                    primary_category_id=selected_category_id,
                    primary_category_name=selected_category_name,
                    product_identity=func_intent.action_phrase.title(),
                    ambiguous_candidates=distinct_cands[:3],
                    clarification_question=clarify_q,
                    suggested_chips=chips,
                    is_functional_need=True,
                    signal_scores=signals,
                )

        # Categorize by Calibrated Confidence Tiers
        if composite >= cls.TIER_HIGH_THRESHOLD and selected_category_id and not is_taxonomy_ambiguous:
            tier = ConfidenceTier.HIGH
            clarify_q = None
            chips = []
        elif composite >= cls.TIER_MEDIUM_THRESHOLD:
            tier = ConfidenceTier.MEDIUM
            chips = [str(c.get("categoryName") or c.get("name") or "") for c in (cands or [])[:3] if c.get("categoryName") or c.get("name")]
            if chips:
                cand_list_str = ", ".join(chips[:-1]) + f", or {chips[-1]}" if len(chips) > 1 else chips[0]
                clarify_q = f"Did you mean {cand_list_str}?"
            else:
                clarify_q = "Could you please specify which type of item you are looking for?"
        else:
            tier = ConfidenceTier.LOW
            clarify_q = "What product would you like help shopping for?"
            chips = []

        arb_res = cls.arbitrate_action(
            text=clean_text,
            active_task=active_task,
            existing_tasks=existing_tasks,
            taxonomy_candidates=taxonomy_candidates,
        )

        return SemanticResolutionResult(
            confidence_tier=tier,
            confidence_score=composite,
            primary_category_id=selected_category_id,
            primary_category_name=selected_category_name,
            product_identity=search_phrase.title() if search_phrase else None,
            ambiguous_candidates=cands[:3] if tier == ConfidenceTier.MEDIUM else [],
            clarification_question=clarify_q,
            suggested_chips=chips,
            is_functional_need=is_functional,
            signal_scores=signals,
            arbitration=arb_res,
        )

    @classmethod
    def arbitrate_action(
        cls,
        text: str,
        active_task: Optional[Dict[str, Any]] = None,
        existing_tasks: Optional[List[Dict[str, Any]]] = None,
        pending_question: Optional[Dict[str, Any]] = None,
        taxonomy_candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> ArbitrationResult:
        """
        Evidence-based arbitration across all candidate actions.
        Distinguishes new tasks, task refinements, slot answers, comparisons,
        filter/sort changes, details queries, and direct shopping actions.
        """
        clean = str(text or "").strip()
        evidence_pro: List[str] = []

        # 1. Shopping Action (Add to cart, Buy, Checkout)
        if re.search(r"\b(?:add\s+(?:it\s+)?to\s+(?:my\s+)?(?:cart|bag)|buy\s+(?:it\s+)?now|checkout|make\s+(?:an\s+)?offer|view\s+cart)\b", clean, re.I):
            evidence_pro.append("Direct transaction action phrase recognized")
            return ArbitrationResult(
                action=ArbitrationAction.SHOPPING_ACTION,
                confidence=0.98,
                supporting_evidence=evidence_pro,
            )

        # 2. Product Comparison
        if re.search(r"\b(?:compare|versus|comparison)\b|\bvs\.?\b|which\s+is\s+better|compare\s+(?:the\s+)?(?:first\s+two|options|items|both)\b", clean, re.I):
            evidence_pro.append("Comparative inquiry detected")
            return ArbitrationResult(
                action=ArbitrationAction.COMPARE_PRODUCTS,
                confidence=0.95,
                supporting_evidence=evidence_pro,
            )

        # 3. Sort Order / Search Filter modification
        if re.search(r"\b(?:sort\s+by|cheapest\s+first|lowest\s+price|highest\s+rated|best\s+seller|free\s+shipping\s+only)\b", clean, re.I):
            evidence_pro.append("Explicit sort or filter directive detected")
            act = ArbitrationAction.CHANGE_SORT_ORDER if ("sort" in clean.lower() or "first" in clean.lower()) else ArbitrationAction.CHANGE_SEARCH_FILTER
            return ArbitrationResult(
                action=act,
                confidence=0.95,
                supporting_evidence=evidence_pro,
            )

        # 4. Product Information / Details request
        if re.search(r"\b(?:tell\s+me\s+more|specs?|details?|warranty|return\s+policy|shipping\s+cost|item\s+details)\b", clean, re.I):
            evidence_pro.append("Item detail / specification query detected")
            return ArbitrationResult(
                action=ArbitrationAction.REQUEST_PRODUCT_INFORMATION,
                confidence=0.92,
                supporting_evidence=evidence_pro,
            )

        # 5. Answer Pending Question
        pending = pending_question or (active_task and (active_task.get("pending_slot") or active_task.get("pending_question")))
        if pending:
            field_name = (pending.get("field") if isinstance(pending, dict) else str(pending)) or ""
            is_new_search_cmd = bool(re.match(r"^(?:search(?:\s+for)?|find(?:\s+me)?|buy|switch\s+to)\s+(?:a\s+|an\s+|some\s+)?(?!it\b|this\b)[a-zA-Z0-9]+", clean, re.I))
            if not is_new_search_cmd:
                evidence_pro.append(f"Answer resolves active question for slot: {field_name}")
                return ArbitrationResult(
                    action=ArbitrationAction.ANSWER_PENDING_QUESTION,
                    target_task_id=active_task.get("id") if active_task else None,
                    confidence=0.95,
                    supporting_evidence=evidence_pro,
                )

        # 6. Task Restoration / Resume
        m_restore = re.search(
            r"\b(?:return|switch\s+back|restore|reopen|go\s+back|back)\s+to\s+(?:the\s+|my\s+|our\s+)?([a-zA-Z0-9\s\-']+?)(?=[.,?!]|$)",
            clean,
            re.I,
        )
        if m_restore and existing_tasks:
            target_ref = m_restore.group(1).strip().lower()
            matching = [
                t for t in existing_tasks
                if target_ref in str(t.get("product") or t.get("category") or "").lower()
            ]
            if len(matching) == 1:
                evidence_pro.append(f"Explicit restoration target matched task: {matching[0].get('id')}")
                return ArbitrationResult(
                    action=ArbitrationAction.REFINE_CURRENT_TASK,
                    target_task_id=matching[0].get("id"),
                    confidence=0.96,
                    supporting_evidence=evidence_pro,
                )

        # 7. Decision: NEW_SHOPPING_TASK vs REFINE_CURRENT_TASK
        if not active_task:
            evidence_pro.append("No active task present; initiating fresh shopping task")
            return ArbitrationResult(
                action=ArbitrationAction.NEW_SHOPPING_TASK,
                confidence=0.95,
                supporting_evidence=evidence_pro,
            )

        # Active task exists: determine if query is distinct product vs refinement
        curr_prod = str(active_task.get("product") or active_task.get("resolved_category_name") or "").lower()
        from backend.ebay.category_resolver import CategoryResolver
        search_phrase = CategoryResolver.extract_category_search_phrase(clean).lower()

        is_pronoun_or_workload = bool(
            re.match(r"^(?:it|this|that|them|these|those)\b", clean.lower())
            or re.search(r"\b(?:it|this|that)\s+for\b", clean.lower())
            or re.search(r"\b(?:university\s+work|college|school|office\s+work|study|gaming|coding|programming|workload|daily\s+use)\b", clean.lower())
        )
        if is_pronoun_or_workload:
            evidence_pro.append("Query specifies intended use/workload or pronoun reference for active task")
            return ArbitrationResult(
                action=ArbitrationAction.ANSWER_PENDING_QUESTION if pending else ArbitrationAction.REFINE_CURRENT_TASK,
                target_task_id=active_task.get("id"),
                confidence=0.92,
                supporting_evidence=evidence_pro,
            )

        curr_words = set(re.findall(r"[a-z0-9]+", curr_prod))
        new_words = set(re.findall(r"[a-z0-9]+", search_phrase)) - {"a", "an", "the", "some", "with", "for", "under", "in"}

        is_pure_refinement = bool(
            re.match(r"^(?:with|under|below|less\s+than|above|over|between|[$£€¥₹₩₽₪₫]|in|color|size|capacity|make\s+it|also)\b", clean, re.I)
            or (len(new_words) <= 2 and not re.search(r"\b(?:want|need|buy|search|find)\b", clean, re.I))
            or (curr_words and new_words and (new_words & curr_words))
        )

        if is_pure_refinement:
            evidence_pro.append("Query modifies constraints or refines active product task")
            return ArbitrationResult(
                action=ArbitrationAction.REFINE_CURRENT_TASK,
                target_task_id=active_task.get("id"),
                confidence=0.90,
                supporting_evidence=evidence_pro,
            )

        # Distinct new product declared
        if new_words and not (new_words & curr_words):
            evidence_pro.append(f"Distinct new product identity detected: '{search_phrase}' vs current '{curr_prod}'")
            return ArbitrationResult(
                action=ArbitrationAction.NEW_SHOPPING_TASK,
                confidence=0.92,
                supporting_evidence=evidence_pro,
            )

        return ArbitrationResult(
            action=ArbitrationAction.REFINE_CURRENT_TASK,
            target_task_id=active_task.get("id"),
            confidence=0.80,
            supporting_evidence=["Defaulting to task refinement on ambiguous constraint match"],
        )
