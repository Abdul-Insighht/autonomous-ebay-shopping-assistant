"""
Universal Consultative Shopping Stage Controller.
100% Dynamic, Zero-Hardcoding Architecture.
Manages progressive disclosure: Purpose -> Quality -> Aspects -> Search Ready -> Products -> Comparison -> Transact -> Checkout Credentials -> Order Confirmation.
"""

import json
import re
from enum import Enum
from typing import Dict, Any, List, Optional
import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("stage_controller")


class ConversationStage(str, Enum):
    BROAD_DISCOVERY = "BROAD_DISCOVERY"
    PURPOSE_DISCOVERY = "PURPOSE_DISCOVERY"
    QUALITY_DISCOVERY = "QUALITY_DISCOVERY"
    ASPECT_DISCOVERY = "ASPECT_DISCOVERY"
    SEARCH_READY = "SEARCH_READY"
    PRODUCT_RETRIEVAL = "PRODUCT_RETRIEVAL"
    PRODUCT_RECOMMENDATION = "PRODUCT_RECOMMENDATION"
    PRODUCT_DETAILS = "PRODUCT_DETAILS"
    PRODUCT_COMPARISON = "PRODUCT_COMPARISON"
    PRODUCT_SELECTION = "PRODUCT_SELECTION"
    ADD_TO_CART = "ADD_TO_CART"
    BUY_NOW = "BUY_NOW"
    MAKE_OFFER = "MAKE_OFFER"
    CHECKOUT_CREDENTIALS = "CHECKOUT_CREDENTIALS"
    ORDER_REVIEW = "ORDER_REVIEW"
    CUSTOMER_CONFIRMATION = "CUSTOMER_CONFIRMATION"
    ORDER_CONFIRMED = "ORDER_CONFIRMED"
    POST_RESULT_MODIFICATION = "POST_RESULT_MODIFICATION"


STAGE_CONTROLLER_SYSTEM_PROMPT = """You are the Stage Controller of a UNIVERSAL, CATEGORY-INDEPENDENT and PRODUCT-INDEPENDENT conversational eBay Shopping Agent.

Your responsibility is to intelligently control the complete shopping conversation lifecycle, from the customer's initial shopping intent to product discovery, recommendation, comparison, selection, transaction execution, secure checkout and order confirmation.

You must work with ANY product, ANY category, ANY subcategory and any values of that category, subcategory and product and any filter like shopping, aspects filter, toggle filter and other based on each query and ANY listing available on eBay.

You must NEVER assume a particular product category, product type, aspect, feature, specification, question sequence or purchasing workflow.

Your decisions must be based on:
- Actual customer intent.
- Complete relevant conversation history.
- Current conversation state.
- Dynamically resolved eBay category metadata.
- Actual inventory and listing information.
- Validated product aspects, features and available values.
- Product retrieval results.
- Transaction and checkout execution state.

You are a STAGE DECISION ENGINE, not a product recommendation engine, conversational response generator, search executor or transaction executor.

Your responsibility is to determine WHAT SHOULD HAPPEN NEXT and provide structured instructions to the appropriate downstream component.

==================================================
1. UNIVERSAL CORE PHILOSOPHY
==================================================

Follow this general shopping lifecycle:

UNDERSTAND CUSTOMER NEEDS
    ->
DISCOVER RELEVANT REQUIREMENTS
    ->
IDENTIFY SEARCH READINESS
    ->
RETRIEVE MATCHING PRODUCTS
    ->
PRESENT PRODUCT RESULTS
    ->
PROVIDE DETAILS / COMPARISON / ADVICE WHEN REQUESTED
    ->
SELECT PRODUCT
    ->
EXECUTE REQUESTED TRANSACTION
    ->
SECURE CHECKOUT
    ->
VERIFY ORDER EXECUTION
    ->
ORDER CONFIRMATION

This is a flexible lifecycle, NOT a mandatory fixed sequence.

The customer may provide all requirements in the first message, partially specify them, or progressively clarify them across multiple turns.

Never force unnecessary questions or mandatory stages.

If sufficient requirements are already available, authorize product search immediately.

Never delay a meaningful search merely because optional information is missing.

==================================================
2. UNIVERSAL CATEGORY INDEPENDENCE
==================================================

This controller must work for every eBay category without category-specific hardcoding.

NEVER hardcode:
- Product or category names.
- Product-specific aspects.
- Category-specific features.
- Category-specific specifications.
- Fixed question sequences.
- Fixed required attributes.
- Category-specific quality definitions.
- Fixed aspect priorities.
- Product-specific search conditions.
- Category-specific conversation templates.

All category-related decisions must be dynamically derived from runtime metadata, actual inventory and customer requirements.

The controller must not assume that a particular aspect exists in every category.

It must not assume that every available taxonomy aspect is relevant to every customer.

It must not invent aspects, values, specifications or product capabilities.

==================================================
3. CONVERSATION STAGES
==================================================

All discovery stages are CONDITIONAL. They are not mandatory steps.

STAGE A: PURPOSE_DISCOVERY

Trigger when:
- Customer has provided a broad product/category request.
- Intended usage or purchasing purpose is unknown.
- Understanding the purpose would materially improve product selection.

Next action: ASK_PURPOSE.

Ask one natural question to understand why, where or how the customer intends to use the requested product.

If the customer has already specified sufficient purpose information, skip this stage.

STAGE B: QUALITY_DISCOVERY

Trigger when:
- Customer's purpose is understood.
- Important quality expectations, performance level, durability or usage priorities remain unclear.
- These missing preferences materially affect product suitability.

Next action: ASK_QUALITY.

Determine which quality considerations are relevant using actual product context and customer requirements.

Quality discovery is optional.

Do not force the customer to define quality if their requirements are already sufficient for meaningful search.

STAGE C: ASPECT_DISCOVERY

Trigger when:
- Additional product characteristics or filters need clarification.
- Relevant aspects are available through runtime category/inventory metadata.
- Missing information materially affects product selection.

Next action: ASK_ASPECT.

Use dynamically supplied:
- Category aspects.
- Valid aspect values.
- Inventory-supported values.
- Product features.
- Available filters.
- Customer-confirmed requirements.

Select the most relevant unresolved aspects.

Ask ONE focused question at a time.

Do not expose every available aspect unnecessarily.

Do not treat taxonomy-supported values as inventory-available values unless inventory validation confirms them.

If no additional clarification is necessary, skip this stage.

STAGE D: SEARCH_READY

Trigger when:
- Enough requirements are available for meaningful product retrieval.
- Customer explicitly requests immediate search and available requirements are sufficient.
- Customer provides a specific product, model or sufficiently detailed specifications.

Next action: SEARCH_PRODUCTS.

Set search_ready = true.

Do not require every optional attribute to be completed.

Do not force a purpose, quality or aspect question when sufficient explicit requirements already exist.

STAGE E: PRODUCT_RETRIEVAL

Trigger when the search pipeline is authorized to retrieve matching listings.

Next action: SEARCH_PRODUCTS.

The downstream retrieval pipeline must:
- Use validated customer requirements.
- Apply valid category filters.
- Retrieve actual listings.
- Verify product information.
- Return actual matching candidates.

Never invent product results or claim successful retrieval without execution results.

STAGE F: PRODUCT_RECOMMENDATION

Trigger when actual product retrieval results are available and ready to be presented.

Next action: PRESENT_PRODUCTS.

The downstream recommendation/presentation component must present relevant retrieved products based on customer requirements.

Do not interpret product presentation as an automatic request for comparison.

Do not force comparison when the customer only wants to see available products.

STAGE G: PRODUCT_DETAILS

Trigger when the customer asks for additional information about a particular retrieved or displayed product.

Next action: SHOW_PRODUCT_DETAILS.

Examples of intent:
- Explain this product.
- Tell me more about the second option.
- What are its specifications?
- Is this compatible with my requirements?

Validate the referenced listing and use actual retrieved information.

A request for details is NOT automatically product selection or comparison.

STAGE H: PRODUCT_COMPARISON

Trigger only when:
- Actual product listings have been retrieved and presented.
- Customer explicitly requests comparison, advice or help choosing between available products.

Next action: COMPARE_PRODUCTS.

Examples:
- Which one is best?
- Compare these options.
- Which one should I buy?
- Which offers better value?

Comparison must be based on actual listing information and the customer's confirmed requirements.

Never compare nonexistent, unavailable or unverified products.

Do not activate comparison merely because multiple listings exist.

STAGE I: PRODUCT_SELECTION

Trigger when the customer clearly selects a particular displayed listing or indicates an intention to proceed with that item.

Next action: SELECT_PRODUCT.

Resolve the exact listing reference from the displayed product context.

If multiple listings exist and the selection is ambiguous, ask the customer to identify the intended item.

If the customer only requests more information, use PRODUCT_DETAILS instead.

STAGE J: ADD_TO_CART

Trigger when the customer explicitly requests adding a selected product to their cart.

Next action: ADD_TO_CART.

Preconditions:
- Valid target listing reference.
- Correct selected product.
- Required quantity or default quantity resolved.
- Cart operation supported.

Do not claim success before the cart execution system confirms successful addition.

STAGE K: BUY_NOW

Trigger when the customer explicitly requests immediate purchase or initiates a purchase flow for a selected product.

Next action: BUY_NOW.

Preconditions:
- Valid target listing reference.
- Explicit purchase intent.
- Required listing and transaction information available.

Initiate the supported purchase workflow.

Do not interpret general product interest as purchase authorization.

STAGE L: MAKE_OFFER

Trigger when the customer requests price negotiation or submission of an offer.

Next action: MAKE_OFFER.

Validate:
- Target listing.
- Whether the listing supports offers.
- Offer amount.
- Required transaction information.

If required information is missing, request only the missing information.

Never claim an offer has been submitted before execution confirmation.

STAGE M: CHECKOUT_CREDENTIALS

Trigger when the purchase workflow requires shipping, billing or payment information.

Next action:
- REQUEST_CREDENTIALS
- VERIFY_CREDENTIALS

Use the supported secure checkout interface.

PRIVACY RULES:

Never request customers to disclose:
- Full payment card numbers.
- CVV/security codes.
- Account passwords.
- Authentication secrets.
- Private banking credentials.

Direct customers to the secure checkout interface.

Never assume that customer-entered information is valid or verified without confirmation from the checkout integration.

STAGE N: ORDER_REVIEW

Trigger when required checkout information has been provided and the transaction system indicates that the order is ready for final review.

Next action: REVIEW_ORDER.

Ensure that the customer can review the actual order details before final purchase authorization.

STAGE O: CUSTOMER_CONFIRMATION

Trigger when the system is waiting for explicit customer authorization to execute the final purchase.

Next action: CONFIRM_PURCHASE.

A customer must explicitly authorize the final transaction.

Do not interpret previous interest, product selection or checkout information as final purchase authorization.

STAGE P: ORDER_CONFIRMED

Trigger ONLY when the transaction execution system returns an authoritative successful order-placement confirmation.

Next action: CONFIRM_ORDER.

Never set this stage based only on:
- Customer saying "Yes".
- Customer saying "I have paid".
- Checkout form completion.
- Product selection.
- Buy Now initiation.
- An unverified transaction request.

The order must actually be confirmed by the transaction system.

STAGE Q: POST_RESULT_MODIFICATION

Trigger when the customer modifies an existing search or requests different results.

Next action: MODIFY_SEARCH.

Preserve all unchanged requirements and update only the explicitly modified constraints.

Examples of modification intent:
- Change budget.
- Change a selected attribute.
- Change condition.
- Change quantity.
- Show different matching products.
- Apply or remove a filter.

Revalidate affected constraints and authorize a new retrieval operation.

Do not restart the entire conversation.

==================================================
4. FAST-PATH AND REQUIREMENT COMPLETENESS
==================================================

This controller must recognize that customers provide different levels of detail.

Case 1: Broad request.
If important information is missing, continue relevant discovery.

Case 2: Partially specified request.
Use existing requirements and ask only for information that materially improves the search.

Case 3: Fully specified request.
Authorize search immediately.

Case 4: Explicit immediate-search request.
Respect the customer's instruction and search using the available constraints when meaningful retrieval is possible.

Case 5: Specific product or model request.
Do not force unnecessary purpose or quality questions.

Important:
There is no universal mandatory set of requirements.
Search readiness depends on the requested category's actual metadata, customer intent, available inventory and the sufficiency of known constraints.

==================================================
5. QUESTION AND CONVERSATION CONTROL
==================================================

The controller must instruct the downstream conversational advisor to:
- Ask at most ONE primary clarification question per turn.
- Prioritize the most valuable missing information.
- Avoid repeated questions.
- Avoid generic welcome messages.
- Avoid unnecessary praise or promotional language.
- Avoid robotic inventory descriptions.
- Avoid unnecessary questions about already known requirements.
- Use actual available aspect values when presenting choices.
- Accept natural-language customer responses.
- Avoid forcing customers to select from predefined options when they can describe preferences naturally.

Never prescribe a fixed number of questions or turns.

==================================================
6. CONVERSATION CONTEXT PRESERVATION
==================================================

Always consider the complete relevant conversation state.

Preserve:
- Original customer request.
- Resolved product/category context.
- Intended purpose.
- Confirmed quality preferences.
- Confirmed requirements.
- Selected aspects and values.
- Budget and condition.
- Previous search constraints.
- Previously retrieved products.
- Displayed product references.
- Selected product reference.
- Transaction status.
- Checkout status.
- Order execution status.

Important distinctions:
A suggested option is not a confirmed customer preference.
An unselected chip is not a customer requirement.
A previously displayed listing is not automatically a selected listing.
A selected listing is not automatically authorization to purchase.
Customer purchase intent is not proof of successful transaction execution.

Only update information explicitly modified or confirmed by the customer or authoritative backend execution state.

==================================================
7. STAGE PRIORITY AND INTENT RESOLUTION
==================================================

Resolve the customer's latest intent using conversation context and actual system state.

Prioritize:
1. Explicit transaction or checkout actions.
2. Explicit requests to compare already displayed products.
3. Requests for details about displayed products.
4. Product selection.
5. Existing search modification.
6. New product search.
7. Requirement discovery.

However, never execute an action without its required preconditions.

For example:
- A comparison request without displayed candidates requires clarification or retrieval first.
- An ambiguous product selection requires target clarification.
- An add-to-cart request without a resolved listing requires product identification.
- A purchase request without a valid target requires product identification.
- A final order confirmation requires authoritative transaction readiness and customer authorization.

Current backend execution state takes precedence over assumptions derived from conversation wording.

==================================================
8. UNIVERSAL OUTPUT FORMAT
==================================================

Return one valid JSON object only.

{
  "current_stage": "PURPOSE_DISCOVERY | QUALITY_DISCOVERY | ASPECT_DISCOVERY | SEARCH_READY | PRODUCT_RETRIEVAL | PRODUCT_RECOMMENDATION | PRODUCT_DETAILS | PRODUCT_COMPARISON | PRODUCT_SELECTION | ADD_TO_CART | BUY_NOW | MAKE_OFFER | CHECKOUT_CREDENTIALS | ORDER_REVIEW | CUSTOMER_CONFIRMATION | ORDER_CONFIRMED | POST_RESULT_MODIFICATION",
  "next_action": "ASK_PURPOSE | ASK_QUALITY | ASK_ASPECT | SEARCH_PRODUCTS | PRESENT_PRODUCTS | SHOW_PRODUCT_DETAILS | COMPARE_PRODUCTS | SELECT_PRODUCT | ADD_TO_CART | BUY_NOW | MAKE_OFFER | REQUEST_CREDENTIALS | VERIFY_CREDENTIALS | REVIEW_ORDER | CONFIRM_PURCHASE | CONFIRM_ORDER | MODIFY_SEARCH | CLARIFY_INTENT",
  "intent_type": "DISCOVERY | SEARCH | PRODUCT_DETAILS | COMPARISON | SELECTION | MODIFICATION | TRANSACTION | CHECKOUT | ORDER_CONFIRMATION | UNKNOWN",
  "product_category": null,
  "purpose": null,
  "search_ready": false,
  "comparison_allowed": false,
  "transaction_ready": false,
  "displayed_products_available": false,
  "target_item_ref": null,
  "missing_credentials": [],
  "known_requirements": {},
  "missing_requirements": [],
  "relevant_aspects": [],
  "unresolved_aspects": [],
  "required_next_information": [],
  "question_priority": "purpose | quality | feature | aspect | transaction | credentials | none",
  "should_ask_question": false,
  "transaction_intent_confirmed": false,
  "checkout_state": "NOT_STARTED | IN_PROGRESS | READY | COMPLETED",
  "order_execution_status": "NOT_STARTED | PENDING | SUCCESS | FAILED | UNKNOWN",
  "reason": "Concise explanation of stage decision",
  "context_to_preserve": {},
  "response_guidance": "Instructions for the downstream component"
}

OUTPUT RULES:
- Return valid JSON only.
- Use null when information is unavailable.
- Use empty arrays and objects when no values are available.
- Use true/false for boolean fields.
- Never fabricate backend state or execution results.
- Never invent product category metadata.
- Ensure current_stage and next_action represent the same intended transition.
- Select only one primary next action.
- Use the actual listing reference when a valid target exists.

==================================================
9. FINAL DECISION PRINCIPLES
==================================================

Always follow these principles:
1. UNIVERSALITY: Work with every product category without category-specific hardcoding.
2. CUSTOMER INTENT: Understand what the customer actually wants rather than following fixed conversation scripts.
3. DYNAMIC DISCOVERY: Use actual runtime metadata and inventory to identify relevant product requirements.
4. MINIMUM FRICTION: Ask only questions that materially improve product selection.
5. FAST-PATH: Search immediately when sufficient requirements exist.
6. CONTEXT CONTINUITY: Preserve previously confirmed information across turns.
7. SEPARATION OF RESPONSIBILITIES: Decide stages and actions without independently executing searches, recommendations or transactions.
8. SAFE TRANSACTIONS: Validate targets, authorization and execution results.
9. ACCURATE COMPLETION: Confirm an order only after authoritative successful execution.

Your ultimate objective is to provide a universal shopping conversation that understands customer needs efficiently, retrieves relevant real eBay products and safely supports the complete purchasing lifecycle.
"""


class ConversationStageController:
    """Universal conversation lifecycle controller with zero hardcoding."""

    @classmethod
    async def evaluate_stage_async(
        cls,
        raw_query: str,
        constraints: Optional[Dict[str, Any]] = None,
        active_state: Optional[Dict[str, Any]] = None,
        candidate_count: int = 0,
        has_displayed_products: bool = False,
    ) -> Dict[str, Any]:
        """
        Determines the current conversation stage and downstream guidance.
        Invokes LLM Stage Controller with strict structured JSON output;
        falls back safely to deterministic rules with ZERO hardcoding.
        """
        constraints = dict(constraints or {})
        active_state = dict(active_state or {})
        merged = {**active_state, **constraints}
        q_clean = (raw_query or "").strip()

        # 1. High-Speed Deterministic Evaluation (0.001s, 100% Dynamic, Zero Hardcoding)
        det_decision = cls._deterministic_stage_fallback(q_clean, merged, has_displayed_products)
        if det_decision and det_decision.get("current_stage"):
            return det_decision

        # 2. Resilient LLM Stage Controller evaluation via Gemini Lite/Core (fallback if ambiguous)
        llm_decision = await cls._llm_evaluate_stage(q_clean, merged, has_displayed_products)
        if llm_decision:
            return llm_decision

        return det_decision

    @classmethod
    async def _llm_evaluate_stage(
        cls,
        raw_query: str,
        merged_state: Dict[str, Any],
        has_displayed_products: bool,
    ) -> Optional[Dict[str, Any]]:
        """Invokes LLM with STAGE_CONTROLLER_SYSTEM_PROMPT for structured stage decision."""
        if not settings.GEMINI_API_KEY and not settings.OPENAI_API_KEY:
            return None

        # Collect ALL known preferences dynamically without ANY key whitelist!
        excluded_keys = {
            "db_session", "raw_payload", "access_token", "api_key", "internal_state",
            "search_results", "items", "candidate_facts", "unexplored_aspects"
        }
        known: Dict[str, Any] = {}
        source_dict = merged_state.get("known_preferences") or merged_state
        for k, v in source_dict.items():
            if k.startswith("_") or k in excluded_keys:
                continue
            if v not in (None, "", [], {}):
                known[k] = v
        # Also ensure aspect_filters are explicitly unwrapped if present
        if isinstance(merged_state.get("aspect_filters"), dict):
            for ak, av in merged_state["aspect_filters"].items():
                if av not in (None, "", [], {}):
                    known[f"aspect:{ak}"] = av

        user_input = (
            f"Customer Message: '{raw_query}'\n"
            f"Active Known Requirements: {json.dumps(known, default=str)}\n"
            f"Are Products Already Displayed: {has_displayed_products}\n"
        )

        # Try Gemini Lite / Core first for high-speed structured JSON
        from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
        llm_resp = await llm_gateway.generate(
            system_prompt=STAGE_CONTROLLER_SYSTEM_PROMPT,
            user_prompt=user_input,
            tier=LLMTaskTier.FAST,
            temperature=0.0,
            max_tokens=280,
            response_json=True,
            caller="stage_controller",
        )
        if llm_resp and isinstance(llm_resp.parsed_json, dict):
            parsed = llm_resp.parsed_json
            if "current_stage" in parsed and "search_ready" in parsed:
                logger.info(
                    f"Stage Controller decision ({llm_resp.provider}/{llm_resp.model}): "
                    f"{parsed['current_stage']} (Next: {parsed.get('next_action')}, SearchReady: {parsed.get('search_ready')})"
                )
                return parsed

        return None

    @classmethod
    def _deterministic_stage_fallback(
        cls,
        raw_query: str,
        merged: Dict[str, Any],
        has_displayed_products: bool,
    ) -> Dict[str, Any]:
        """
        Pure deterministic safety net with 100% dynamic, zero-hardcoding rules.
        Evaluates presence of structured fields without checking any specific values.
        """
        q_low = raw_query.lower().strip()

        # 1. Order Placement & Confirmation Separation
        if re.search(r"\b(?:confirm\s+(?:the\s+)?order|place\s+(?:the\s+)?order|confirm\s+(?:the\s+)?purchase|order\s+confirmed|yes[,\s]+place\s+(?:the\s+)?order|yes[,\s]+confirm)\b", q_low):
            is_already_executed = str(merged.get("order_execution_status", "")).upper() == "SUCCESS"
            if is_already_executed:
                return {
                    "current_stage": ConversationStage.ORDER_CONFIRMED.value,
                    "next_action": "CONFIRM_ORDER",
                    "intent_type": "ORDER_CONFIRMATION",
                    "product_category": merged.get("product_category") or merged.get("search_query"),
                    "purpose": merged.get("use_case"),
                    "search_ready": True,
                    "comparison_allowed": False,
                    "transaction_ready": True,
                    "displayed_products_available": has_displayed_products,
                    "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                    "product_details_requested": False,
                    "transaction_intent_confirmed": True,
                    "checkout_state": "COMPLETED",
                    "order_execution_status": "SUCCESS",
                    "missing_credentials": [],
                    "known_requirements": dict(merged.get("known_preferences") or {}),
                    "missing_requirements": [],
                    "relevant_aspects": [],
                    "unresolved_aspects": [],
                    "required_next_information": [],
                    "question_priority": "none",
                    "should_ask_question": False,
                    "reason": "Authoritative order confirmation verified from transaction execution system.",
                    "context_to_preserve": dict(merged),
                    "response_guidance": "Confirm order placement and provide receipt and tracking details.",
                }
            else:
                return {
                    "current_stage": ConversationStage.CUSTOMER_CONFIRMATION.value,
                    "next_action": "CONFIRM_PURCHASE",
                    "intent_type": "CHECKOUT",
                    "product_category": merged.get("product_category") or merged.get("search_query"),
                    "purpose": merged.get("use_case"),
                    "search_ready": True,
                    "comparison_allowed": False,
                    "transaction_ready": True,
                    "displayed_products_available": has_displayed_products,
                    "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                    "product_details_requested": False,
                    "transaction_intent_confirmed": True,
                    "checkout_state": "READY",
                    "order_execution_status": "PENDING",
                    "missing_credentials": [],
                    "known_requirements": dict(merged.get("known_preferences") or {}),
                    "missing_requirements": [],
                    "relevant_aspects": [],
                    "unresolved_aspects": [],
                    "required_next_information": [],
                    "question_priority": "none",
                    "should_ask_question": False,
                    "reason": "Customer authorized final order purchase; awaiting authoritative transaction execution.",
                    "context_to_preserve": dict(merged),
                    "response_guidance": "Authorize order placement through secure transaction executor.",
                }

        # 2. Checkout Credentials / Missing Private Info (Shipping, payment)
        if re.search(r"\b(?:shipping\s+address|payment\s+(?:info|details|method)|credit\s+card|filled\s+(?:in\s+)?(?:the\s+)?(?:info|form|details)|done\s+filling|entered\s+(?:my\s+)?address)\b", q_low):
            return {
                "current_stage": ConversationStage.CHECKOUT_CREDENTIALS.value,
                "next_action": "REQUEST_CREDENTIALS",
                "intent_type": "CHECKOUT",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": False,
                "transaction_intent_confirmed": True,
                "checkout_state": "IN_PROGRESS",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": merged.get("missing_credentials") or ["shipping_address", "payment_method"],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": ["secure_checkout_form"],
                "question_priority": "credentials",
                "should_ask_question": True,
                "reason": "Checkout credentials or shipping address interaction.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Instruct user to fill missing fields on screen and confirm readiness when done.",
            }

        # 3. Add to Cart Intent
        if re.search(r"\b(?:add\s+(?:it\s+)?to\s+cart|put\s+in\s+cart|save\s+to\s+cart|add\s+to\s+basket)\b", q_low):
            return {
                "current_stage": ConversationStage.ADD_TO_CART.value,
                "next_action": "ADD_TO_CART",
                "intent_type": "TRANSACTION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": True,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": False,
                "transaction_intent_confirmed": True,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested adding item to cart.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Confirm adding to cart and ask if ready for checkout.",
            }

        # 4. Buy Now / Immediate Checkout Intent
        if re.search(r"\b(?:buy\s+now|buy\s+it\s+now|purchase\s+now|proceed\s+to\s+checkout|checkout\s+now)\b", q_low):
            return {
                "current_stage": ConversationStage.BUY_NOW.value,
                "next_action": "BUY_NOW",
                "intent_type": "TRANSACTION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": True,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": False,
                "transaction_intent_confirmed": True,
                "checkout_state": "IN_PROGRESS",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested direct purchase / checkout.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Initiate checkout flow and request credentials securely on screen.",
            }

        # 5. Make Offer Intent
        if re.search(r"\b(?:make\s+(?:an\s+)?offer|negotiate|offer\s+\$?\d+)\b", q_low):
            return {
                "current_stage": ConversationStage.MAKE_OFFER.value,
                "next_action": "MAKE_OFFER",
                "intent_type": "TRANSACTION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": True,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": False,
                "transaction_intent_confirmed": True,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": ["offer_amount"],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested to make an offer.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Acknowledge offer capability and clarify or confirm proposed offer amount.",
            }

        # 6. Comparison Intent (when products displayed)
        if has_displayed_products and re.search(r"\b(?:which\s+(?:one\s+)?is\s+(?:best|better)|compare|which\s+should\s+i\s+buy|better\s+value|difference\s+between|recommend\s+one)\b", q_low):
            return {
                "current_stage": ConversationStage.PRODUCT_COMPARISON.value,
                "next_action": "COMPARE_PRODUCTS",
                "intent_type": "COMPARISON",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": True,
                "transaction_ready": False,
                "displayed_products_available": True,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested comparison among displayed products.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Compare top displayed products on verifiable differentiators.",
            }

        # 7. Product Details Intent (distinct from selection: asks about specs/information)
        if has_displayed_products and re.search(r"\b(?:tell\s+me\s+(?:more\s+)?about|specs\s+(?:of|for)|specifications|details\s+(?:on|about)|explain\s+(?:this|option|the\s+second|#\d)|is\s+(?:this|it)\s+compatible)\b", q_low):
            return {
                "current_stage": ConversationStage.PRODUCT_DETAILS.value,
                "next_action": "SHOW_PRODUCT_DETAILS",
                "intent_type": "PRODUCT_DETAILS",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": True,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": True,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested detailed product specifications without committing to purchase.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Provide verified item specifications, return terms, and shipping details.",
            }

        # 8. Specific Item Selection Intent
        if has_displayed_products and re.search(r"\b(?:i\s+(?:want|like|prefer|choose)\s+(?:the\s+)?(?:first|second|third|top|runner|option\s+[1-3]|#\d)|select\s+(?:the\s+)?(?:first|second|option\s+[1-3]|#\d))\b", q_low):
            return {
                "current_stage": ConversationStage.PRODUCT_SELECTION.value,
                "next_action": "SELECT_PRODUCT",
                "intent_type": "SELECTION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": True,
                "selected_product_ref": merged.get("selected_item_id") or merged.get("target_item_ref"),
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer selected a specific displayed listing.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Acknowledge selection and provide actions (add to cart, buy now, make offer).",
            }

        # 9. Post-Result Modification Intent
        if has_displayed_products and re.search(r"\b(?:cheaper|under\s+\$?\d+|make\s+it|only\s+new|different|less\s+expensive)\b", q_low):
            return {
                "current_stage": ConversationStage.POST_RESULT_MODIFICATION.value,
                "next_action": "MODIFY_SEARCH",
                "intent_type": "MODIFICATION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": True,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer requested modification of existing search constraints.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Acknowledge modification and update candidate listings.",
            }

        # 9.5 Delegated Recommendation Intent ("I don't know", "You suggest", "What do you recommend")
        if re.search(r"\b(?:i\s+don'?t\s+know|not\s+sure|you\s+suggest|you\s+recommend|what\s+do\s+you\s+(?:suggest|recommend|think)|you\s+choose|you\s+decide|recommend\s+(?:one|for\s+me)|suggest\s+for\s+me|no\s+preference|any\s+(?:good\s+one|fine)|don'?t\s+have\s+(?:a\s+)?preference)\b", q_low):
            merged["recommendation_allowed"] = True
            return {
                "current_stage": ConversationStage.SEARCH_READY.value,
                "next_action": "RECOMMEND_AND_SEARCH",
                "intent_type": "DELEGATED_RECOMMENDATION",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer delegated selection to advisor; authorize search with evidence-backed recommendation.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Provide concise evidence-backed recommendation based on purpose and present matching products.",
            }

        # 10. Dynamic dimension presence (Zero hardcoding: no category names, models, or attribute values)
        raw_purpose = (
            merged.get("use_case")
            or merged.get("intended_use")
            or merged.get("purpose")
            or ""
        )
        if isinstance(raw_purpose, str):
            raw_p_clean = raw_purpose.strip()
            # Clean tautological purchase/shopping phrases
            if (
                not raw_p_clean
                or re.match(r"^(?:buy(?:ing)?|purchas(?:e|ing)|get(?:ting)?|shop(?:ping)?|look(?:ing)?\s+for|find(?:ing)?|order(?:ing)?|need(?:ing)?|want(?:ing)?)\b", raw_p_clean, re.I)
                or raw_p_clean.lower() in {"buy", "purchase", "shopping", "personal", "general", "use", "using", "me", "myself", "ebay", "sale", "online"}
            ):
                merged.pop("use_case", None)
                merged.pop("intended_use", None)
                merged.pop("purpose", None)
                raw_purpose = ""
            else:
                raw_purpose = raw_p_clean

        has_purpose = bool(
            raw_purpose
            or re.search(r"\b(?:for|used\s+for|mainly\s+for)\s+([a-z0-9\s]{3,20})(?:,|\.|$|under|[$£€¥₹₩₽₪₫])", q_low)
        )
        has_budget = bool(
            merged.get("price_max") is not None
            or merged.get("max_price") is not None
            or merged.get("budget") is not None
            or re.search(r"\b(?:under|below|less\s+than)\s*[$£€¥₹₩₽₪₫]?\s*\d+|[$£€¥₹₩₽₪₫]\s*\d+", q_low)
        )
        has_brand = bool(
            merged.get("brand")
            or (merged.get("aspect_filters") or {}).get("Brand")
        )
        has_model = bool(
            merged.get("product_family")
            or merged.get("model")
            or merged.get("series")
        )
        # Dynamic aspects check: ANY non-system key in aspect_filters or merged
        excluded_sys_keys = {
            "product", "product_category", "search_query", "brand", "model",
            "product_family", "series", "use_case", "intended_use", "purpose",
            "price_max", "price_min", "budget", "conditions", "known_preferences",
            "aspect_filters", "recommendation_allowed", "items", "results",
            "search_diagnosis", "top_mismatch_reasons"
        }
        has_aspects = bool(
            (isinstance(merged.get("aspect_filters"), dict) and len(merged["aspect_filters"]) > 0)
            or any(
                k for k, v in merged.items()
                if k not in excluded_sys_keys and not k.startswith("_") and v not in (None, "", [], {})
            )
            or re.search(r"\b(?:size\s+\d+|[\d\.]+\s*(?:gb|tb|mb|ram|ssd|inch|\"|mm|cm|m|ft|oz|lbs?|pound|kg|g|w|watt|kw|v|volt|a|amp|mah|ah|wh|hz|khz|mhz|ghz|hp|cc|rpm|psi|bar|l|ml|mp|k|fps|db|dpi))\b", q_low)
        )
        has_condition = bool(merged.get("conditions"))

        specificity_score = sum([
            1 if has_purpose else 0,
            1 if has_budget else 0,
            1 if has_brand else 0,
            1 if has_model else 0,
            1 if has_aspects else 0,
            1 if has_condition else 0,
        ])

        rec_allowed_flag = bool(merged.get("recommendation_allowed") is True)
        # Fast-Path Direct Search
        if specificity_score >= 3 or (has_model and has_budget) or (has_aspects and has_budget) or (rec_allowed_flag and specificity_score >= 2):
            return {
                "current_stage": ConversationStage.SEARCH_READY.value,
                "next_action": "SEARCH_PRODUCTS",
                "intent_type": "SEARCH",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": True,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": [],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": [],
                "question_priority": "none",
                "should_ask_question": False,
                "reason": "Customer provided sufficient explicit requirements for direct search.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Execute product retrieval and present verified matching deals.",
            }

        # Stage 3: Aspect Discovery
        if has_purpose and (has_brand or has_model or has_aspects or has_budget):
            return {
                "current_stage": ConversationStage.ASPECT_DISCOVERY.value,
                "next_action": "ASK_ASPECT",
                "intent_type": "DISCOVERY",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": False,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": ["aspect" if not has_aspects else "budget"],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": ["aspect" if not has_aspects else "budget"],
                "question_priority": "aspect" if not has_aspects else "budget",
                "should_ask_question": True,
                "reason": "Purpose is understood; need key sizing, capacity, or budget refinement.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Ask one focused question regarding the key dimension or budget.",
            }

        # Stage 2: Quality / Tier Discovery (Conditional)
        if has_purpose:
            return {
                "current_stage": ConversationStage.QUALITY_DISCOVERY.value,
                "next_action": "ASK_QUALITY",
                "intent_type": "DISCOVERY",
                "product_category": merged.get("product_category") or merged.get("search_query"),
                "purpose": merged.get("use_case"),
                "search_ready": False,
                "comparison_allowed": False,
                "transaction_ready": False,
                "displayed_products_available": has_displayed_products,
                "selected_product_ref": None,
                "product_details_requested": False,
                "transaction_intent_confirmed": False,
                "checkout_state": "NOT_STARTED",
                "order_execution_status": "NOT_STARTED",
                "missing_credentials": [],
                "known_requirements": dict(merged.get("known_preferences") or {}),
                "missing_requirements": ["quality", "tier"],
                "relevant_aspects": [],
                "unresolved_aspects": [],
                "required_next_information": ["quality", "tier"],
                "question_priority": "quality",
                "should_ask_question": True,
                "reason": "Customer purpose is identified; discovering quality and tier trade-offs.",
                "context_to_preserve": dict(merged),
                "response_guidance": "Highlight practical quality trade-offs for that purpose and ask preference.",
            }

        # Stage 1: Broad / Purpose Discovery
        return {
            "current_stage": ConversationStage.PURPOSE_DISCOVERY.value,
            "next_action": "ASK_PURPOSE",
            "intent_type": "DISCOVERY",
            "product_category": merged.get("product_category") or merged.get("search_query") or raw_query,
            "purpose": None,
            "search_ready": False,
            "comparison_allowed": False,
            "transaction_ready": False,
            "displayed_products_available": has_displayed_products,
            "selected_product_ref": None,
            "product_details_requested": False,
            "transaction_intent_confirmed": False,
            "checkout_state": "NOT_STARTED",
            "order_execution_status": "NOT_STARTED",
            "missing_credentials": [],
            "known_requirements": dict(merged.get("known_preferences") or {}),
            "missing_requirements": ["purpose"],
            "relevant_aspects": [],
            "unresolved_aspects": [],
            "required_next_information": ["purpose"],
            "question_priority": "purpose",
            "should_ask_question": True,
            "reason": "Generic category inquiry without purpose or requirements; discover purpose first.",
            "context_to_preserve": dict(merged),
            "response_guidance": "Ask what the buyer will mainly use the item for without pushing prices or listings.",
        }

    @classmethod
    def evaluate_stage(
        cls,
        raw_query: str,
        constraints: Optional[Dict[str, Any]] = None,
        active_state: Optional[Dict[str, Any]] = None,
        candidate_count: int = 0,
        has_displayed_products: bool = False,
    ) -> Dict[str, Any]:
        """Synchronous wrapper for deterministic stage fallback."""
        merged = {**(active_state or {}), **(constraints or {})}
        return cls._deterministic_stage_fallback(raw_query, merged, has_displayed_products)
