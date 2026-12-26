"""Canonical boundaries shared by interpretation, policy and future executors.

These contracts deliberately contain no category/brand defaults. An absent fact,
preference or currency is unknown, rather than an invented shopping requirement.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal[1] = 1


class MessageType(str, Enum):
    NEW_INTENT = "NEW_INTENT"
    FOLLOWUP_ANSWER = "FOLLOWUP_ANSWER"
    MODIFICATION = "MODIFICATION"
    DETAIL_QUERY = "DETAIL_QUERY"
    COMPARE_QUERY = "COMPARE_QUERY"
    MOBILE_ACTION = "MOBILE_ACTION"
    RESUME_INTENT = "RESUME_INTENT"


class Operation(str, Enum):
    NEW_SEARCH = "NEW_SEARCH"
    ANSWER_SLOT = "ANSWER_SLOT"
    MODIFY_REQUIREMENTS = "MODIFY_REQUIREMENTS"
    ANSWER_DETAIL = "ANSWER_DETAIL"
    COMPARE = "COMPARE"
    RECOMMEND = "RECOMMEND"
    EXPLAIN_RANKING = "EXPLAIN_RANKING"
    MORE_RESULTS = "MORE_RESULTS"
    RESUME_INTENT = "RESUME_INTENT"
    CLOSE_INTENT = "CLOSE_INTENT"
    FIND_ALTERNATIVE_SELLERS = "FIND_ALTERNATIVE_SELLERS"
    SELECT_EXISTING_LISTING = "SELECT_EXISTING_LISTING"
    DEVICE_NAVIGATION = "DEVICE_NAVIGATION"
    LISTING_ACTION = "LISTING_ACTION"
    ASPECT_INQUIRY = "ASPECT_INQUIRY"
    CLARIFY = "CLARIFY"
    CONFIRM_ACTION = "CONFIRM_ACTION"
    TRACK_ORDER = "TRACK_ORDER"
    CANCEL_ORDER = "CANCEL_ORDER"
    RETURN_ORDER = "RETURN_ORDER"


class LifecycleStage(str, Enum):
    DISCOVER_NEED = "DISCOVER_NEED"
    GIVE_ADVICE = "GIVE_ADVICE"
    COLLECT_REQUIREMENTS = "COLLECT_REQUIREMENTS"
    RESOLVE_CATEGORY = "RESOLVE_CATEGORY"
    DISCOVER_ASPECTS = "DISCOVER_ASPECTS"
    SEARCH_PRODUCTS = "SEARCH_PRODUCTS"
    RECOMMEND_PRODUCTS = "RECOMMEND_PRODUCTS"
    COMPARE_PRODUCTS = "COMPARE_PRODUCTS"
    REFINE_SEARCH = "REFINE_SEARCH"
    SELECT_PRODUCT = "SELECT_PRODUCT"
    VERIFY_LISTING = "VERIFY_LISTING"
    PREPARE_ORDER = "PREPARE_ORDER"
    REVIEW_CHECKOUT = "REVIEW_CHECKOUT"
    AWAIT_CONFIRMATION = "AWAIT_CONFIRMATION"
    PLACE_ORDER = "PLACE_ORDER"
    VERIFY_PAYMENT = "VERIFY_PAYMENT"
    ORDER_COMPLETED = "ORDER_COMPLETED"
    TRACK_ORDER = "TRACK_ORDER"
    CANCEL_ORDER = "CANCEL_ORDER"
    RETURN_ORDER = "RETURN_ORDER"
    HANDLE_FAILURE = "HANDLE_FAILURE"


class AdvisoryMode(str, Enum):
    BROAD_DISCOVERY = "BROAD_DISCOVERY"
    GUIDED_DISCOVERY = "GUIDED_DISCOVERY"
    SPECIFIC_SEARCH = "SPECIFIC_SEARCH"
    RECOMMENDATION_DECISION = "RECOMMENDATION_DECISION"


class Effect(str, Enum):
    PRESENT_RESULTS = "PRESENT_RESULTS"
    OPEN_ITEM = "OPEN_ITEM"
    NAVIGATE = "NAVIGATE"
    APPLY_FILTERS = "APPLY_FILTERS"
    SELECT_VARIANT = "SELECT_VARIANT"
    SET_QUANTITY = "SET_QUANTITY"
    ADD_TO_CART = "ADD_TO_CART"
    ADD_TO_WATCHLIST = "ADD_TO_WATCHLIST"
    OPEN_BUYING_OPTIONS = "OPEN_BUYING_OPTIONS"
    MAKE_OFFER = "MAKE_OFFER"
    CHECKOUT = "CHECKOUT"
    HANDLE_DIALOG = "HANDLE_DIALOG"


class Action(str, Enum):
    SELECT_ITEM = "SELECT_ITEM"
    SELECT_VARIANT = "SELECT_VARIANT"
    SET_QUANTITY = "SET_QUANTITY"
    ADD_TO_CART = "ADD_TO_CART"
    BUY_CHECKOUT = "BUY_CHECKOUT"
    ADD_TO_WATCHLIST = "ADD_TO_WATCHLIST"
    OPEN_BUYING_OPTIONS = "OPEN_BUYING_OPTIONS"
    MAKE_OFFER = "MAKE_OFFER"
    HANDLE_DIALOG = "HANDLE_DIALOG"
    VIEW_CART = "VIEW_CART"
    NAVIGATE_PORTAL = "NAVIGATE_PORTAL"
    SCROLL_DOWN = "SCROLL_DOWN"
    SCROLL_UP = "SCROLL_UP"
    GO_BACK = "GO_BACK"
    APPLY_FILTER = "APPLY_FILTER"


class SourceSpan(Contract):
    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("Source spans must be nonempty and ordered")
        return self


class RequestContext(Contract):
    turn_id: str = Field(default_factory=lambda: uuid4().hex)
    user_id: str | None = None
    session_id: str | None = None
    device_id: str | None = None
    environment: str | None = None
    marketplace: str | None = None
    locale: str | None = None
    destination: dict[str, str] | None = None


class ProductIdentity(Contract):
    text: str = Field(min_length=1)
    source_span: SourceSpan | None = None
    model: str | None = None
    category_candidate: str | None = None
    category_id: str | None = None


class Requirement(Contract):
    requirement_id: str
    id: str | None = None
    field: str = Field(min_length=1)
    semantic_role: str | None = None
    operator: Literal["eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "between"]
    value: Any
    unit: str | None = None
    system: str | None = None
    qualifier: str | None = None
    strength: Literal["hard", "soft"] = "hard"
    origin: Literal["explicit", "inferred"] = "explicit"
    source_text: str
    source_span: SourceSpan | None = None
    extraction_source: str | None = None
    resolution_status: str | None = None

    @model_validator(mode="after")
    def valid_operand(self):
        if self.operator in {"in", "not_in", "between"}:
            if not isinstance(self.value, (list, tuple)) or not self.value:
                raise ValueError("Set/range predicates require nonempty operands")
            if self.operator == "between" and len(self.value) != 2:
                raise ValueError("Between requires exactly two endpoints")
        if self.origin == "inferred" and self.strength == "hard":
            raise ValueError("Inferred advice cannot silently become a hard requirement")
        return self


class PredicateGroup(Contract):
    operator: Literal["AND", "OR"]
    members: tuple[Requirement | PredicateGroup, ...] = Field(min_length=1)


class PatchItem(Contract):
    field: str = Field(min_length=1)
    operation: Literal["UNCHANGED", "SET", "ADD_ALTERNATIVE", "REMOVE"]
    value: Any = None
    source_text: str | None = None

    @model_validator(mode="after")
    def explicit_patch(self):
        if self.operation in {"SET", "ADD_ALTERNATIVE"} and "value" not in self.model_fields_set:
            raise ValueError("Setting a field requires an explicit value (including false/null)")
        if self.operation != "UNCHANGED" and not self.source_text:
            raise ValueError("Changed fields require source text")
        return self


class RequirementPatch(Contract):
    expected_state_version: int = Field(default=1, ge=1)
    changes: tuple[PatchItem, ...] = ()


class PendingQuestion(Contract):
    question_id: str
    intent_id: str | None = None
    field: str
    answer_type: str
    text: str
    offered_options: tuple[str, ...] = ()


class ConversationState(Contract):
    active_intent_id: str | None = None
    product: ProductIdentity | None = None
    state_version: int = Field(default=1, ge=1)
    query_version: int = Field(default=1, ge=1)
    display_batch_id: str | None = None
    selected_listing_id: str | None = None
    pending_question: PendingQuestion | None = None
    requirements: tuple[Requirement, ...] = ()
    preference_states: dict[str, Literal["answered", "declined", "delegated", "flexible"]] = Field(default_factory=dict)
    advisory_mode: AdvisoryMode | None = None
    lifecycle_stage: LifecycleStage | None = None


class Fact(Contract):
    fact_id: str
    field: str
    value: Any
    unit: str | None = None
    system: str | None = None
    qualifier: str | None = None
    source: Literal["listing_api", "seller_title", "seller_description", "device", "reference", "offline"]
    source_reference: str
    observed_at: datetime
    expires_at: datetime | None = None
    listing_id: str | None = None


class Money(Contract):
    amount: Decimal = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)


class ListingSnapshot(Contract):
    listing_id: str
    url: str | None = None
    title: str
    price: Money | None = None
    shipping: Money | None = None
    facts: tuple[Fact, ...] = ()
    observed_at: datetime


class SearchDiscoverySnapshot(Contract):
    environment: str
    marketplace: str
    category_tree_id: str | None = None
    category_tree_version: str | None = None
    category_id: str | None = None
    category_path: tuple[str, ...] = ()
    source: Literal["live", "cached_live", "offline", "unavailable"]
    observed_at: datetime
    expires_at: datetime | None = None
    aspects: tuple[dict[str, Any], ...] = ()


class PredicateVerdict(Contract):
    requirement_id: str
    verdict: Literal["MATCH", "CONTRADICTION", "UNKNOWN"]
    fact_ids: tuple[str, ...] = ()
    reason_code: str


class SearchPlan(Contract):
    intent_id: str
    query_version: int = Field(ge=1)
    search_fingerprint: str
    parameters: dict[str, str] = Field(default_factory=dict)
    local_predicates: tuple[Requirement | PredicateGroup, ...] = ()
    discovery: SearchDiscoverySnapshot | DiscoverySnapshot | None = None
    unresolved_requirement_ids: tuple[str, ...] = ()


class DisplayBatch(Contract):
    batch_id: str
    intent_id: str
    query_version: int = Field(ge=1)
    ordered_listing_ids: tuple[str, ...]
    cursor: str | None = None
    screen_revision: int | None = None


class ActionRequest(Contract):
    action: Action
    source_text: str = Field(min_length=1)


class IntentType(str, Enum):
    SHOPPING_SEARCH = "SHOPPING_SEARCH"
    REFINE_SEARCH = "REFINE_SEARCH"
    COMPARE = "COMPARE"
    RETURN_TO_PREVIOUS = "RETURN_TO_PREVIOUS"
    CHIT_CHAT = "CHIT_CHAT"
    CONTROL_ACTION = "CONTROL_ACTION"


class ProductEntity(Contract):
    category_hint: str | None = None
    brand: str | None = None
    model: str | None = None
    is_explicitly_stated: bool = False


class WorkloadContext(Contract):
    primary_use: str | None = None
    applications: tuple[str, ...] = ()
    activities: tuple[str, ...] = ()


class TurnFrame(Contract):
    raw_utterance: str
    intent: IntentType
    product: ProductEntity | None = None
    workload: WorkloadContext | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    is_complete_specification: bool = False
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    confidence_by_field: dict[str, float] = Field(default_factory=dict)


class TurnInterpretation(Contract):
    """Untrusted semantic interpretation; never a device command."""
    operation: Operation
    product_text: str | None = None
    product: ProductIdentity | None = None
    turn_frame: TurnFrame | None = None
    requirements: tuple[Requirement, ...] = ()
    topic_relation: Literal["new", "same", "restore", "unknown"] = "unknown"
    advisory_mode: AdvisoryMode = AdvisoryMode.SPECIFIC_SEARCH
    requested_actions: tuple[ActionRequest, ...] = ()
    target_references: tuple[str, ...] = ()
    requested_dimensions: tuple[str, ...] = ()
    patch: RequirementPatch = Field(default_factory=RequirementPatch)
    pending_slot_answer: bool = False
    changes_discovery: bool = False
    search_text: str | None = None
    clarification: str | None = None
    source: Literal["semantic", "local", "unavailable"] = "local"


class TurnDecision(Contract):
    decision_id: str = Field(default_factory=lambda: uuid4().hex)
    context: RequestContext
    message_type: MessageType
    operation: Operation
    intent_id: str | None = None
    product_text: str | None = None
    advisory_mode: AdvisoryMode
    requires_search: bool = False
    requires_confirmation: bool = False
    requires_clarification: bool = False
    allowed_effects: tuple[Effect, ...] = ()
    actions: tuple[Action, ...] = ()
    target_references: tuple[str, ...] = ()
    requested_dimensions: tuple[str, ...] = ()
    patch: RequirementPatch = Field(default_factory=RequirementPatch)
    search_text: str | None = None
    clarification: str | None = None
    reason_code: str

    @model_validator(mode="after")
    def deny_read_side_effects(self):
        read_only = {Operation.ANSWER_DETAIL, Operation.COMPARE, Operation.EXPLAIN_RANKING,
                     Operation.CLARIFY, Operation.ASPECT_INQUIRY, Operation.RESUME_INTENT,
                     Operation.CLOSE_INTENT, Operation.TRACK_ORDER, Operation.CANCEL_ORDER,
                     Operation.RETURN_ORDER}
        if self.operation in read_only and (self.allowed_effects or self.actions or self.requires_search):
            raise ValueError("Read-only operations cannot carry search/device effects")
        if self.requires_confirmation and self.allowed_effects:
            raise ValueError("Awaiting confirmation cannot authorize a device effect")
        return self


class MobileCommand(Contract):
    command_id: str
    decision_id: str
    device_id: str
    effect: Effect
    payload_hash: str
    status: Literal["CREATED", "AWAITING_CONFIRMATION", "QUEUED", "CLAIMED", "DISPATCHED",
                    "ACKNOWLEDGED", "VERIFYING", "VERIFIED", "FAILED", "UNKNOWN", "CANCELED"]
    listing_id: str | None = None
    display_batch_id: str | None = None
    confirmation_id: str | None = None


class ResponsePlan(Contract):
    decision_id: str
    operation: Operation
    fact_ids: tuple[str, ...] = ()
    listing_ids: tuple[str, ...] = ()
    caveats: tuple[str, ...] = ()
    next_question: PendingQuestion | None = None
    available_actions: tuple[Action, ...] = ()


class SufficiencyState(str, Enum):
    READY = "READY"
    PENDING = "PENDING"
    BLOCKED = "BLOCKED"


class ConfidenceTier(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNRESOLVED = "UNRESOLVED"


class CanonicalProductIdentity(Contract):
    name: str | None = None
    brand: str | None = None
    model: str | None = None
    variant: str | None = None
    head_noun: str | None = None
    source_span: SourceSpan | None = None


class CanonicalCategory(Contract):
    id: str | None = None
    name: str | None = None
    path: tuple[str, ...] = ()
    confidence: float | None = None
    tier: Literal["HIGH", "MEDIUM", "LOW", "UNRESOLVED"] = "UNRESOLVED"
    source: str | None = None


class CategoryCandidate(Contract):
    category_id: str
    category_name: str
    path: tuple[str, ...] = ()
    score: float = 0.0
    confidence_tier: Literal["HIGH", "MEDIUM", "LOW"] = "HIGH"
    is_leaf: bool = True
    selection_status: str = "SUGGESTED"


class DiscoverySnapshot(Contract):
    product_identity: CanonicalProductIdentity
    resolved_category_id: str | None = None
    resolved_category_name: str | None = None
    confidence_tier: Literal["HIGH", "MEDIUM", "LOW", "UNRESOLVED"] = "UNRESOLVED"
    confidence_score: float = 0.0
    taxonomy_aspects: tuple[dict[str, Any], ...] = ()
    candidates: tuple[CategoryCandidate, ...] = ()
    selection_status: str = "SUGGESTED"
    clarification_needed: bool = False
    source: str = "EBAY_TAXONOMY"


class MissingInfoItem(Contract):
    field: str = Field(min_length=1)
    severity: Literal["IDENTITY_CRITICAL", "SEARCH_USEFUL", "RECOMMENDATION_CRITICAL"]
    reason: str


class CanonicalTurn(Contract):
    turn_id: str = Field(default_factory=lambda: uuid4().hex)
    buyer_id: str | None = None
    session_id: str | None = None
    device_id: str | None = None
    conversation_id: str | None = None
    task_id: str | None = None
    intent_id: str | None = None
    raw_message: str
    detected_language: str = "en"
    operation: Operation
    message_type: MessageType
    topic_relation: Literal["new", "same", "restore", "unknown"] = "unknown"
    product_identity: CanonicalProductIdentity | None = None
    category: CanonicalCategory = Field(default_factory=CanonicalCategory)
    requirements: tuple[Requirement, ...] = ()
    preferences: dict[str, Any] = Field(default_factory=dict)
    references: tuple[str, ...] = ()
    missing_information: tuple[MissingInfoItem, ...] = ()
    search_sufficiency: SufficiencyState = SufficiencyState.PENDING
    recommendation_sufficiency: SufficiencyState = SufficiencyState.PENDING
    patch: RequirementPatch = Field(default_factory=RequirementPatch)
    interpretation_source: Literal["semantic", "local", "unavailable"] = "local"
    advisory_mode: AdvisoryMode = AdvisoryMode.SPECIFIC_SEARCH
    requires_search: bool = False
    requires_clarification: bool = False
    requires_confirmation: bool = False
    clarification: str | None = None
    search_text: str | None = None
    requested_actions: tuple[ActionRequest, ...] = ()


class FinalResponse(Contract):
    message: str = ""
    recommendations: tuple[dict[str, Any], ...] = ()
    comparisons: tuple[dict[str, Any], ...] = ()
    explanations: tuple[str, ...] = ()
    follow_up_question: str | None = None
    suggested_actions: tuple[str, ...] = ()
    evidence_disclosures: tuple[str, ...] = ()
    speech_text: str = ""
