# Universal Buyer-Friendly Conversational Intelligence & Response Quality — Forensic Audit & Surgical Fix Plan

> **Status**: Audit & Planning Only (No production code modified yet — awaiting approval)
> **Scope**: Strictly scoped to the exact source-code portions responsible for the calculator conversation failures, internal schema leakage, premature technical/brand interrogation, unsupported brand recommendations, delegation misrouting, and context loss.

---

## 1. Executive Summary & Live Reproduction Trace

We executed the exact calculator conversation against the live pipeline (`artemis/gateway/pipeline.py -> execute_full_pipeline`):

1. **User**: `"I want to buy a calculator."`
2. **User**: `"Office work."`
3. **User**: `"I don't know. You suggest."`
4. **User**: `"Show me options"`

### Observed Live Trace vs. Desired Behavior

| Turn | User Input | Actual Pipeline Behavior Observed | Root Cause Location |
| :--- | :--- | :--- | :--- |
| **Turn 1** | `"I want to buy a calculator."` |1. `CategoryResolver.resolve("Calculator")` scores `9972 Calculators` (`1.30`) vs `58042 Vintage Calculators` (`1.22`), declares `AMBIGUOUS` (`margin 0.08 < 0.55`), and returns `category_id = None`.<br>2. `InterviewReadinessGate` triggers clarification for `usage_context`, **but** `AdaptiveQuestionSelector.select_next_question` picks `budget` (`impact_score=0.92` > `usage_context=0.90`) as `pending_slot.field = "budget"`.<br>3. `LLMInterviewGenerator` ignores `fallback_question` (about budget) and asks about **purpose/use case** (`"Are you looking for a simple calculator for everyday home use, or something more advanced for school or professional work?"`) while `pending_slot.field` remains `"budget"`. | `backend/ebay/category_resolver.py:348-371`<br>`backend/conversation/adaptive_interview.py:1871-1893, 2147-2162`<br>`artemis/ai/llm_interview_generator.py:53-120` |
| **Turn 2** | `"Office work."` | **Path A (Semantic Interpreter Active)**:<br>`interpret_turn` returns `Operation.ANSWER_SLOT` with default `changes_discovery=False`. `TurnPolicy.decide` sets `requires_search=False`. When the interview gate finishes or hands off, `pipeline.py:3137` checks `if not decision.requires_search:` and immediately aborts with:<br>`"I could not complete that request from the current context. Which listing or requirement do you mean?"`<br><br>**Path B (In-Progress Interview Continuation)**:<br>1. `intended_use="office work"` promotes `features` (`0.74`) to `HIGH_VALUE, BUYER_PREFERENCE` in `_classify_taxonomy_aspect` (`adaptive_interview.py:1067`), prompting: `"Any connectivity options or built-in extras for office tasks?"`<br>2. Next, `brand` (`impact_score=0.48 >= 0.42`) triggers `InterviewReadinessGate` Step 4 (`ASK_PREFERENCE`), asking: `"Which brand would you prefer?"` | `backend/conversation/interpreter.py:380-385`<br>`backend/conversation/normalization.py:63-67`<br>`backend/conversation/policy.py:101`<br>`artemis/gateway/pipeline.py:3137-3140`<br>`backend/conversation/adaptive_interview.py:1063-1073, 2178-2213` |
| **Turn 3** | `"I don't know. You suggest."` | 1. `_DIRECTIVE_PATTERNS["delegated"]` (`adaptive_interview.py:145-150`) and `preference_status` (`guidance.py:41-61`) do **not** match `"i don't know"`, `"you suggest"`, or `"anything good"`.<br>2. `TaskResolver._extract_product_objective` fails to strip the phrase as a directive, extracting `core_product = "don't know you suggest"` and creating a **new shopping task**: `✨ New Shopping Task: (Don'T Know You Suggest)` (resolved to Category `261186 Books`).<br>3. When a user DOES trigger `immediate_search`/`delegated`, `SearchReadinessGate.evaluate_with_context` (`adaptive_interview.py:2316-2325`) concatenates `missing_essential + non_budget_hv_missing` (which includes all `HIGH_VALUE` `PRODUCT_FACT` fields from taxonomy/evidence) into `uncertainty_disclosure`:<br>`"Searching without unstated connectivity, gpu, processor, processor_speed, ram, screen_size, storage, features, product_subtype, form_factor, model, most_suitable_for, operating_system, series, storage_type..."` | `backend/conversation/adaptive_interview.py:145-165, 2076, 2316-2325, 2349-2358`<br>`backend/conversation/guidance.py:41-61`<br>`backend/conversation/task_resolver.py:635-640`<br>`artemis/gateway/pipeline.py:4129-4131` |
| **Turn 4** | `"Show me options"` | 1. If `pending_slot` was cleared by Turn 2's error or `active_task` was lost, `TaskResolver` / `ConstraintParser` parses `"options"` as a new product (`✨ New Shopping Task: (options)` -> Category `13564`).<br>2. During candidate validation (`ItemValidator.validate_item -> ProductRelevanceValidator.evaluate_compatibility`), `artemis/ai/relevance_validator.py:535` references undefined variable `item_aspects_str` (instead of `aspect_text`), raising `NameError: name 'item_aspects_str' is not defined`.<br>3. In `RecommendationReadinessGate.evaluate` (`adaptive_interview.py:2446-2448`), internal pillar keys (`pillar4_evidence_completeness`) are string-formatted into user speech: `"Found options matching your general criteria, but 4 evidence completeness could not be independently verified from listing details."` | `artemis/ai/relevance_validator.py:535`<br>`backend/conversation/adaptive_interview.py:2446-2448`<br>`backend/memory/store.py:324-355` |

---

## 2. Detailed Root Cause Analysis of All 7 Questions

### Q1. Why do irrelevant hardware attributes (`gpu`, `ram`, `processor`, `processor_speed`, `operating_system`, `storage_type`, etc.) enter the calculator requirements?
1. **Unfiltered `ITEM_EVIDENCE` promotion (`backend/conversation/adaptive_interview.py:1320-1339`)**:
   In `DynamicAttributeDiscoverer.discover`, every aspect found in `observed_item_aspects` (from `search_evidence`) that is not in `TAXONOMY_NOISE_ASPECTS` and not `{"color", "finish", "condition"}` is unconditionally registered as `AttributeTier.HIGH_VALUE` (`impact_score=0.70`).
2. **Task/Query contamination on `"Office work"` (`backend/conversation/task_resolver.py` & `backend/memory/store.py:346-355`)**:
   When `"Office work"` is executed as a preliminary search query (`q='Office work'`), eBay returns office desktop PCs and laptops whose `aspect_distributions` contain `GPU`, `Processor`, `Processor Speed`, `RAM Size`, `Screen Size`, `Storage Capacity`, `Form Factor`, `Operating System`, `Series`, `Storage Type`.
3. **`missing_high_value` includes `PRODUCT_FACT` catalog fields (`backend/conversation/adaptive_interview.py:2076`)**:
   `missing_high_value = [a.key for a in attributes if a.tier == AttributeTier.HIGH_VALUE and a.state == "missing"]` collects every `HIGH_VALUE` attribute regardless of whether `a.category == AttributeCategory.PRODUCT_FACT` (a listing fact to be read from products, not a missing buyer requirement).

### Q2. Why does the interview generator ask unfamiliar technical questions (`"Any connectivity options or built-in extras for office tasks?"`, `"Which brand would you prefer?"`)?
1. **Hardcoded feature promotion on `"office"`/`"work"` (`backend/conversation/adaptive_interview.py:1067-1068`)**:
   In `DynamicAttributeDiscoverer._classify_taxonomy_aspect`:
   ```python
   if key == "features" and any(k in intended_use_low for k in ("office", "work", "ergonomic", "gaming", "travel")):
       return AttributeTier.HIGH_VALUE, AttributeCategory.BUYER_PREFERENCE, 0.74, ...
   ```
   For a calculator used for `"office work"`, this promotes generic taxonomy `Features` (and `Connectivity`) to a `HIGH_VALUE` buyer preference to ask the user.
2. **Mandatory optional brand question (`backend/conversation/adaptive_interview.py:1071-1073, 2178-2213`)**:
   `brand` is assigned `impact_score = 0.48` (`AttributeTier.OPTIONAL, AttributeCategory.BUYER_PREFERENCE`). In `InterviewReadinessGate.evaluate_with_context` (line 2184), any unasked optional buyer preference with `impact_score >= 0.42` triggers an extra `ASK_PREFERENCE` interview turn (`"Which brand would you prefer?"`) whenever `asked_optional_count == 0` and `specificity_count >= 1`.
3. **Selector vs. Gate mismatch (`backend/conversation/adaptive_interview.py:1871-1893` vs `2147-2162`)**:
   `InterviewReadinessGate` checks `critical_hv_to_ask` (excluding `budget`), but `AdaptiveQuestionSelector.select_next_question` sorts all candidates by `impact_score` where `budget` (`0.92`) beats `usage_context` (`0.90`) and `use_case` (`0.89`). Then `LLMInterviewGenerator` rewrites the question to ask about use case while `pending_slot["field"]` stays `"budget"`.

### Q3. Why are internal field names exposed in the user response?
1. **`SearchReadinessGate.evaluate_with_context` (`backend/conversation/adaptive_interview.py:2317-2325, 2350-2358`)**:
   Directly interpolates raw internal attribute keys (`missing_essential + non_budget_hv_missing`) into `uncertainty_disclosure`:
   ```python
   uncertainty_disclosure=f"Searching without unstated {unspec}; results may include approximate or unverified matches."
   ```
2. **`RecommendationReadinessGate.evaluate` (`backend/conversation/adaptive_interview.py:2446-2448`)**:
   Interpolates internal dictionary keys (`pillar1_subtype_compatibility`, `pillar4_evidence_completeness`) by stripping `"pillar"` and `"_"`, producing `"4 evidence completeness could not be independently verified"`.
3. **`artemis/gateway/pipeline.py:4129-4131`**:
   Prepends `uncertainty_disclosure` directly onto the spoken `speech_response` sent to the user.

### Q4. Why does the agent change from office calculator to scientific calculator?
1. **`CategoryResolver.evaluate_category_candidates` (`backend/ebay/category_resolver.py:348-371`)**:
   Marks `"calculator"` as `AMBIGUOUS` because `"Calculators"` (`9972`) and `"Vintage Calculators"` (`58042`) are within `0.08` score points, leaving `category_id = None`.
2. **Missing calculator subtype / office-use mapping (`backend/conversation/task_resolver.py:798-808` & `backend/conversation/adaptive_interview.py:890-927, 1341-1372`)**:
   When the user specifies `"Office work"` for a calculator, the system stores `use_case = "office work"` (`"office tasks"`) but keeps `search_query = "calculator"` without mapping office calculator intent to basic/desktop/printing calculator subtypes or filtering out graphing/scientific school calculators in `ProductRelevanceValidator`.

### Q5. Why does Canon receive a preference (`"Canon is typically a common choice"`) without product evidence?
- **`artemis/ai/conversational_advisor.py:547` & `1408-1409`**:
  In `ConversationalAdvisor._pick_closest_value`, when no lexical/numeric match exists between `requested_val` and `available_options`, line 547 returns `available_options[0]` (the first item in the list, e.g., `"Canon"`). Then line 1409 states:
  ```python
  elif rec_opt_fmt and rec_opt_fmt in curated_opts:
      recommend_clause = f" {rec_opt_fmt} is typically a common choice for this setup."
  ```
  This is an ungrounded endorsement of `available_options[0]`.

### Q6. Why does the final turn lose task context and output `"I could not complete that request from the current context. Which listing or requirement do you mean?"`?
There are **four interacting bugs** in the continuation path:
1. **`backend/conversation/normalization.py:63-67` & `backend/conversation/policy.py:101`**:
   When `interpret_turn` uses the Gemini semantic interpreter, `TurnInterpretation` for `Operation.ANSWER_SLOT` / `Operation.MODIFY_REQUIREMENTS` often returns `changes_discovery=False` (the Pydantic default in `backend/domain/contracts.py:95`). `TurnPolicy.decide` sets `requires_search = interpretation.changes_discovery` (`False`). Once the interview gate completes and allows search, `artemis/gateway/pipeline.py:3137` checks `if not decision.requires_search:` and aborts with `"I could not complete that request from the current context. Which listing or requirement do you mean?"`.
2. **Unrecognized novice delegation phrases (`backend/conversation/adaptive_interview.py:145-165` & `backend/conversation/guidance.py:44-52`)**:
   `"I don't know. You suggest."`, `"You suggest"`, `"I'm not sure"`, `"Anything good"` are not matched by `_DIRECTIVE_PATTERNS["delegated"]`. As a result, `parse_user_directives` leaves `"I don't know. You suggest"` in `spec_text`, which `TaskResolver` treats as a new product search query (`"Don'T Know You Suggest"`).
3. **`backend/memory/store.py:324-355` (`get_or_create_conversation`)**:
   When a caller supplies an explicit `conversation_id` that is not yet in the `conversations` table, `create_conversation` ignores the passed `conversation_id` and generates a new random `_new_id("conv")`, breaking multi-turn task lookup on subsequent turns using that `conversation_id`.
4. **`artemis/ai/relevance_validator.py:535` (`NameError: name 'item_aspects_str' is not defined`)**:
   Crashes Stage 4/5 candidate validation whenever `_FUNCTIONAL_PROFILES` family checking runs.

---

## 3. Surgical Code Fixes (Scoped Strictly to the Broken Portions)

Per your instruction (*"just un part ma daikho or source of code portion ma jha issue ha srf un part ko fix kiya jaii takai ya issues ko fix kr sakai"*), we do **not** need new engines or broad architectural rewrites. We only need surgical fixes in the exact functions below:

### Fix 1: `backend/conversation/adaptive_interview.py`
1. **Expand delegation & novice-uncertainty directives (`_DIRECTIVE_PATTERNS`, lines 134–165)**:
   - Add `"you suggest"`, `"i don't know"`, `"i dont know"`, `"not sure"`, `"i'm not sure"`, `"anything good"`, `"whatever is good"`, `"suggest for me"`, `"show me options"` to `_DIRECTIVE_PATTERNS` (`delegated` / `immediate_search`).
   - When `delegated` is triggered for an office/everyday use case on a multi-subtype product (e.g. calculator for office work), use sensible search preferences (e.g. desktop/basic office calculator) as soft ranking/query guidance without locking them as hard user-mandated constraints.
2. **Prevent irrelevant `ITEM_EVIDENCE` & `PRODUCT_FACT` promotion (`_classify_taxonomy_aspect` & `discover`, lines 1045–1077, 1320–1395)**:
   - Guard hardware specs (`gpu`, `ram`, `processor`, `processor_speed`, `operating_system`, `storage_type`, `screen_size`, `form_factor`) in `_classify_taxonomy_aspect` and `observed_item_aspects` so they are classified as `AttributeTier.IRRELEVANT` when the product/category is not a computer/tablet/smartphone/gaming-console.
   - Do **not** promote generic `features` or `connectivity` to `HIGH_VALUE, BUYER_PREFERENCE` merely because `intended_use_low` contains `"office"` or `"work"` (lines 1067–1068).
   - Lower `brand` impact score below the auto-interrogation threshold (or exclude `brand` from mandatory `ASK_PREFERENCE` in `InterviewReadinessGate` line 2178) so the assistant never forces `"Which brand would you prefer?"` before searching.
   - Include `"calculator"` in multi-purpose/use-case-guided products so Turn 1 asks a helpful purpose/type question (`everyday office calculations, school/university math, or accounting/printing`) rather than jumping straight to raw budget or technical specs.
3. **Fix Question Selector vs. Gate Priority (`AdaptiveQuestionSelector.select_next_question`, lines 1871–1893)**:
   - When `missing_essential` or non-budget `critical_hv_to_ask` (`use_case`, `usage_context`, `product_subtype`, `compatibility`, `size`) exist, select those **before** `"budget"` so `pending_slot.field` always matches the actual question intent.
4. **Sanitize `uncertainty_disclosure` (`SearchReadinessGate` & `RecommendationReadinessGate`, lines 2315–2359, 2446–2459)**:
   - Never dump internal attribute key lists (`Searching without unstated connectivity, gpu, processor...`) or internal pillar names (`4 evidence completeness`) into `uncertainty_disclosure`.
   - Keep raw attribute keys in `unknown_preserved` (for developer logs/diagnostics) and make `uncertainty_disclosure` either `None` (for normal delegated searches) or natural buyer-friendly English when a genuinely critical personal fit attribute (like shoe size or vehicle model) was skipped.

### Fix 2: `artemis/ai/llm_interview_generator.py`
1. **Enforce Slot-Intent Alignment (`generate_interview_question` & `_is_valid_generated_question`, lines 53–164)**:
   - Pass the selected `primary_key` / `pending_slot` intent explicitly to the prompt and validate that if `primary_key == "budget"`, the generated question actually asks about budget/price range (or if `primary_key in {"use_case", "usage_context", "product_subtype"}`, it asks about purpose/type in beginner-friendly language with practical examples).

### Fix 3: `artemis/ai/conversational_advisor.py`
1. **Remove Unsupported Brand/Option Endorsement (`_pick_closest_value` & `build_turn_consultation`, lines 511–547, 1408–1411)**:
   - Remove `recommend_clause = f" {rec_opt_fmt} is typically a common choice for this setup."` when `rec_opt_fmt` is merely a fallback option from `available_options[0]`. Never endorse a brand (like `Canon`) without verified listing/buyer evidence.

### Fix 4: `backend/ebay/category_resolver.py`
1. **Prefer Exact Primary Leaf Over Vintage/Niche Sibling (`evaluate_category_candidates`, lines 298–371)**:
   - Give an exact leaf-name stem match (`leaf_stems == prod_stems`, e.g., `"Calculators"` for `"calculator"`) a primary-category bonus over qualified/vintage/collectible branches (`"Vintage Calculators"` under `"Vintage Electronics"`), preventing false `AMBIGUOUS` returns (`None, None`) on unambiguous product nouns.

### Fix 5: `backend/conversation/normalization.py`, `backend/conversation/policy.py`, `backend/conversation/guidance.py`, `backend/conversation/task_resolver.py`, `artemis/gateway/pipeline.py`, `backend/memory/store.py`, and `artemis/ai/relevance_validator.py`
1. **`backend/conversation/normalization.py:63-67` & `backend/conversation/policy.py:101`**:
   - Ensure `Operation.ANSWER_SLOT` and `Operation.MODIFY_REQUIREMENTS` always set `changes_discovery=True` / `needs_search=True` so completing an interview slot never hits `if not decision.requires_search:` at `pipeline.py:3137`.
2. **`artemis/gateway/pipeline.py:3137-3140`**:
   - If `not decision.requires_search` is reached when an active shopping task has a valid `search_query` or `product_category` and `preference_discovery_completed` is True, proceed with the search instead of returning `"I could not complete that request from the current context. Which listing or requirement do you mean?"`.
   - Do not prepend raw internal `uncertainty_disclosure` strings onto `speech_response` (lines 4129–4131).
3. **`backend/conversation/guidance.py:41-61` & `backend/conversation/task_resolver.py:1134-1175`**:
   - Recognize `"i don't know"`, `"you suggest"`, `"not sure"`, `"anything good"`, `"show me options"` as delegation/continuation replies so `TaskResolver._check_new_category` never creates a new task named `"Don'T Know You Suggest"` or `"options"`.
4. **`backend/memory/store.py:324-355`**:
   - Pass `conversation_id` through `get_or_create_conversation -> create_conversation` so caller-supplied conversation IDs are persisted and found on subsequent turns.
5. **`artemis/ai/relevance_validator.py:535`**:
   - Fix `str(item_aspects_str or "")` -> `str(aspect_text or "")` to eliminate the `NameError` crash during candidate validation, and add office/basic/printing vs. scientific/graphing calculator subtype awareness so `"office work"` prioritizes desktop/office calculators over scientific calculators.

---

## 4. Minimal File-by-File Change Matrix

| File | Exact Functions / Lines to Modify | Purpose of Change |
| :--- | :--- | :--- |
| `backend/conversation/adaptive_interview.py` | `_DIRECTIVE_PATTERNS` (L134-165), `_classify_taxonomy_aspect` (L1045-1077), `discover` (L1320-1395), `select_next_question` (L1871-1893), `InterviewReadinessGate` (L2147-2213), `SearchReadinessGate` (L2315-2359), `RecommendationReadinessGate` (L2446-2459) | Stop hardware schema leakage, stop forcing brand/connectivity questions, align question selector with gate, recognize `"you suggest"` / `"I don't know"`, sanitize disclosures. |
| `artemis/ai/llm_interview_generator.py` | `generate_interview_question` (L53-127), `_is_valid_generated_question` (L140-164) | Keep LLM question aligned with `pending_slot` field and buyer-friendly advisor tone. |
| `artemis/ai/conversational_advisor.py` | `build_turn_consultation` (L1404-1412) | Remove ungrounded `"<Brand> is typically a common choice"` claim. |
| `backend/ebay/category_resolver.py` | `evaluate_category_candidates` (L298-371) | Resolve `"calculator"` to `9972 Calculators` instead of failing as `AMBIGUOUS` against `Vintage Calculators`. |
| `backend/conversation/normalization.py` & `backend/conversation/policy.py` | `normalize_interpretation` (L63-67), `TurnPolicy.decide` (L88-102) | Preserve `changes_discovery=True` / `requires_search=True` on slot answers and requirement updates. |
| `backend/conversation/guidance.py` & `backend/conversation/task_resolver.py` | `preference_status` (L41-61), `_extract_product_objective` (L631-640), `_check_new_category` (L1134-1175) | Prevent `"I don't know. You suggest."` and `"Show me options"` from spawning bogus product tasks. |
| `artemis/gateway/pipeline.py` | `_execute_full_pipeline_inner` (L1348-1376, L3137-3140, L4129-4133) | Prevent context-loss error after interview completion; do not prepend raw internal disclosures to speech. |
| `backend/memory/store.py` | `create_conversation` / `get_or_create_conversation` (L324-355) | Honor caller-provided `conversation_id` when creating a new conversation record. |
| `artemis/ai/relevance_validator.py` | `evaluate_compatibility` (L535) & `_FUNCTIONAL_PROFILES` | Fix `NameError: name 'item_aspects_str' is not defined` and separate office/desktop calculators from scientific/graphing calculators. |

---

## 5. Approval Gate

No production code or database state has been modified.
Reply with **approved** (or let me know if you want any adjustments), and I will immediately apply these surgical fixes and run the calculator + multi-category regression suite to verify all acceptance criteria.
