# Universal Conversational eBay Shopping Assistant

## Purpose

This document defines the correct behavior and implementation plan for a category-aware conversational shopping assistant. It is based on the supplied conversations and the current repository audit. The goal is not to create a separate chatbot for every category. The goal is one typed conversation engine that dynamically combines:

1. User intent and conversation state.
2. A resolved product/category context.
3. A category discovery profile.
4. Live eBay taxonomy and listing evidence.
5. A deterministic response/action policy.

The assistant must behave as a shopping advisor first and as a search box second.

## Executive conclusion

The reported behavior is not primarily a wording problem. It is caused by a broken contract between conversation understanding, state management, taxonomy resolution, search compilation, validation, ranking and response generation.

The current codebase already contains useful building blocks, including `TurnInterpretation`, state versioning, category/aspect discovery, validators, ranking and action verification. However, several paths still make independent decisions or substitute defaults. Those paths allow a response to be generated even when the product context, user requirement, taxonomy value or listing evidence is wrong.

The most important architectural rule is:

> Every turn must produce one canonical, schema-validated decision. Search, response and mobile executors must consume that decision and must not reinterpret the user message independently.

## 1. Required user experience

The assistant should follow this general lifecycle:

```text
User request
  -> classify operation and shopping mode
  -> resolve product/topic and relation to active intent
  -> apply a typed requirement patch to existing state
  -> resolve category/subcategory and discover supported capabilities
  -> decide: guide, ask one question, search, compare, explain or act
  -> search only when justified
  -> validate every result against explicit requirements
  -> rank using user needs and verified evidence
  -> answer the user's actual question
  -> execute purchase/mobile action only after explicit request and postcondition verification
```

This lifecycle is dynamic. A broad laptop request may need guided discovery; an exact model request may search immediately; a request to show all products must not be forced through an interview; a cart request must not start a new search.

## 2. Evidence-based failure analysis

### 2.1 Monitor for home office

Observed:

```text
I need a monitor for my home office.
-> random 19-inch LCD and 15.6-inch portable monitor results
```

Why it fails:

- The use case `home office` is discarded before ranking.
- Portable and small displays are presented as if they are suitable defaults.
- No distinction is made between guidance mode and direct search mode.
- No monitor profile is used for screen size, resolution, ergonomic stand or connectivity.

Correct behavior:

```text
For home-office work, a 24–27 inch productivity monitor is a useful starting point.
Do you mainly work with documents, spreadsheets, programming or multitasking?
```

After the user answers, the assistant should ask at most one high-value next question, then search once the result set can be meaningfully ranked. If the user says “show all available monitors,” that explicit request overrides guided discovery and triggers a direct search.

### 2.2 Printer follow-up

Observed:

```text
I want a printer for home use.
-> What will you mainly print?
documents
-> Which requirement would you like to update?
```

Why it fails:

- `documents` is not bound to the pending question that requested the printing use case.
- The answer is incorrectly routed as a modification.
- The pending slot is not cleared and the next printer-specific question is not selected.

Correct behavior:

```text
For home document printing, I would compare monochrome laser and color inkjet printers.
Do you need black-and-white printing only, or color as well?
```

The answer must be handled as `ANSWER_SLOT` only if it validates against the pending slot type. A free-text answer must not be considered a match merely because it is non-empty.

### 2.3 Microwave options

Observed:

```text
show the available options for microwave
-> Top Rated, Best Sellers, Popular Options as brands
```

Why it fails:

- UI/ranking concepts are inserted into the brand field.
- Taxonomy aspects, aspect values, seller badges and sort labels are not typed separately.
- The user asked for listings, but the assistant converted the request into a fake brand selection.

Correct behavior:

```text
I’ll show the available microwave listings. If you want to narrow them later,
we can use type (countertop, over-the-range or built-in), capacity, wattage,
brand, condition and price.
```

If the user explicitly asks for brands, only real brands observed from taxonomy or listing evidence may be shown. `Top Rated`, `Best Sellers` and `Popular Options` can only be typed as ranking/filter controls, never as brands.

### 2.4 Exercise bike category drift

Observed:

```text
Show me exercise bikes for home use.
-> upright, recumbent or studio spin?
recumbent bike
-> mountain, road, hybrid or BMX?
```

Why it fails:

- The child answer is resolved as the generic noun `bike`.
- The active category `exercise_bikes` is not locked.
- Category resolution is rerun without the parent context.

Correct behavior:

```text
Recumbent exercise bikes provide supported seating for indoor workouts.
Would you prefer a basic model or one with adjustable resistance and workout tracking?
```

The resolver must store both `active_category=exercise_bikes` and `active_subcategory=recumbent_exercise_bike`. A later resolver call must inherit this context unless the user explicitly starts a new product intent.

### 2.5 Programming books

Observed:

```text
I want programming books.
-> Arduino book and Programming For Dummies listings
```

Why it fails:

- “Programming” is treated as a sufficient search query even though language and level materially change relevance.
- No book discovery profile is used.
- Cheap or keyword-matching books are treated as recommendations.

Correct behavior:

```text
Are you learning a language such as Python, Java or C++, or looking for
web development, AI/machine learning or another advanced topic?
```

If the user asks “show all programming books,” search immediately and say that the result set is broad. Do not force the user into an interview after an explicit inventory request.

### 2.6 Affordable gaming consoles

Observed:

```text
Show me some affordable gaming consoles.
-> Please restate the product or requirement you want to change.
```

Why it fails:

- A new product request is incorrectly interpreted as a modification of a previous intent.
- The classifier gives active-intent continuity more weight than the new product noun.
- A price preference is not extracted as a ranking constraint.

Correct behavior:

```text
I’ll search affordable gaming consoles. Do you prefer a home console,
Nintendo, or a portable handheld, or should I compare all of them?
```

“Show me some affordable gaming consoles” is `NEW_INTENT`, `product_category=gaming_consoles`, `price_preference=lower_price`, and `BROAD_DISCOVERY` or `DIRECT_SEARCH` depending on the product ambiguity policy.

### 2.7 Bookshelves

Observed:

```text
Can you suggest bookshelves for my home?
-> Would you like help choosing, a product search, or details?
```

Why it fails:

- The user already requested suggestions.
- A generic menu replaces category guidance.
- The response policy does not map “suggest” to recommendation/guided discovery.

Correct behavior:

```text
For a home bookshelf, you could choose a compact shelf, a tall multi-tier shelf
or a decorative unit. Do you prefer wood or metal, and how much storage do you need?
```

### 2.8 Ambiguous gaming-laptop condition

Observed:

```text
Find a gaming laptop in 10 by 10 condition
-> Open Box is typically the most popular choice
```

Why it fails:

- “10 by 10” is ambiguous and is silently interpreted.
- “Open Box is popular” is fabricated or unsupported preference.
- Cosmetic condition, refurbishment and marketplace condition values are conflated.

Correct behavior:

```text
Do you mean 10/10 cosmetic condition, meaning excellent or like-new condition?
I can prioritize listings whose actual condition supports that requirement.
```

Until the user confirms the meaning, the requirement is unresolved and must not be compiled as a hard eBay condition filter.

### 2.9 Canon mirrorless camera

Observed:

```text
Find Canon mirrorless cameras in like new condition
-> look across different brands or conditions
```

Why it fails:

- Explicit brand and condition constraints are treated as optional.
- Zero/low-result fallback broadens the query without permission.

Correct behavior:

```text
I’ll search Canon mirrorless cameras in Like New condition first.
If exact results are limited, I’ll tell you before offering other Canon conditions.
```

The original constraints remain in state even when an alternative search is approved.

### 2.10 ASUS RTX 4070 laptop

Observed:

```text
Find ASUS gaming laptops with RTX 4070 graphics
-> Dedicated/Integrated/Hybrid; recommends RTX 3060
```

Why it fails:

- `GPU model` is confused with `graphics processing type`.
- The requested value is replaced by an inventory/popularity value.
- A hard requirement is silently relaxed.

Correct behavior:

```text
I’ll focus on ASUS gaming laptops with NVIDIA GeForce RTX 4070 graphics.
If exact matches are limited, I’ll ask before showing alternatives such as RTX 4060.
```

The canonical state must contain both, if supported:

```json
{
  "brand": {"value": "ASUS", "strength": "hard"},
  "gpu_model": {"value": "NVIDIA GeForce RTX 4070", "strength": "hard"},
  "graphics_processing_type": {"value": "Dedicated Graphics", "strength": "derived"}
}
```

The derived type must never overwrite the requested model.

### 2.11 Office storage cabinets

Observed:

```text
office storage cabinets
-> bathroom PVC cabinet and dentist office cabinet
```

Why it fails:

- Keyword overlap is used as relevance.
- The office use case is not applied in category resolution or ranking.
- Search results are not rejected when semantic/category evidence contradicts the requested context.

Correct behavior:

```text
For an office, would you prefer a filing cabinet for documents, a drawer cabinet
for supplies or a larger storage cabinet for equipment and files?
```

The result validator must mark bathroom-only or medical/dentist-specific listings as contradictory or irrelevant unless the user explicitly requests them.

## 3. Root causes confirmed in the current repository

The existing audit identifies the following implementation-level causes:

### 3.1 Competing turn routers

The classifier, fast action planner, new-search heuristics and merger can all reinterpret a turn. This allows one path to classify a message as a follow-up while another path treats it as a new search or action. The fix is a single canonical `TurnDecision` created once and consumed by all downstream stages.

### 3.2 Pending-slot matching is not sufficiently typed

The current logic can treat an answer as matched without validating its meaning against the pending slot. The fix is to persist a question ID, slot name, slot type, accepted value grammar and originating intent revision.

### 3.3 State patches are not strictly additive

Unmentioned defaults can overwrite previous filters, shallow copies can share nested structures, and old query text can retain stale brand/model tokens. The fix is a typed patch with `UNCHANGED`, `SET` and `REMOVE`, applied only to explicitly mentioned fields.

### 3.4 Category candidates, explicit categories and resolved categories are mixed

A parser guess can be promoted to an explicit category. Category ancestry can also come from a different candidate than the selected leaf. The fix is to store parser candidates, user-selected category and validated resolved category separately.

### 3.5 Metadata and listing evidence are mixed

Offline metadata can be labelled as live, and category/aspect discovery can be treated as evidence that an item has a property. The fix is per-fact provenance: `USER`, `LIVE_TAXONOMY`, `LIVE_LISTING`, `DETAIL_LOOKUP`, `OFFLINE_REFERENCE`, `DERIVED`.

### 3.6 Fallback/mock products leak into production paths

The audit identifies a Browse client that can return synthetic products/details on failure. This is a P0 correctness defect. Mocks must be isolated behind an explicit test/demo provider; production search failure must return a typed error, not a product.

### 3.7 Validation is not predicate-complete

Required fields can be missing and still pass. Numeric equality/ranges, condition and seller fields have defaults or tolerances that alter the request. The validator must return `MATCH`, `CONTRADICTION` or `UNKNOWN` for every requirement and never convert unknown into match.

### 3.8 Ranking is not category/use-case aware

Price, seller and condition are scored, but the user's use case and hard constraints are not consistently represented. Ranking must happen after hard-filter validation and use the category profile's soft scoring fields.

### 3.9 Multiple response builders overwrite each other

Several pipeline/advisor branches can replace a useful answer with generic discovery text. Response generation must happen once from the final decision and verified execution result.

### 3.10 Mobile/action success is reported too early

Cart/open/action paths must not claim success before a postcondition is independently verified. This is especially important for `add to cart`, `open listing`, checkout and any Android action.

## 4. Canonical data model

### 4.1 Turn decision

```json
{
  "decision_id": "uuid",
  "session_id": "session-id",
  "intent_id": "intent-id",
  "expected_state_version": 12,
  "message_type": "FOLLOWUP_ANSWER",
  "interaction_mode": "USE_CASE_DISCOVERY",
  "operation": "ANSWER_PENDING_SLOT",
  "topic_relation": "same",
  "active_category": "laptops",
  "active_subcategory": "programming_laptop",
  "requirements_patch": {},
  "preference_patch": {},
  "answered_question": {
    "question_id": "q-123",
    "slot": "use_case",
    "value": "programming",
    "confidence": 0.99
  },
  "next_action": "GUIDE_AND_ASK",
  "requires_search": false,
  "requires_comparison": false,
  "requires_mobile_action": false,
  "clarification": null,
  "allowed_effects": ["READ_STATE", "WRITE_STATE"]
}
```

### 4.2 Requirement record

Every requirement needs a typed identity and evidence trail:

```json
{
  "field": "gpu_model",
  "value": "NVIDIA GeForce RTX 4070",
  "operator": "eq",
  "strength": "hard",
  "source_text": "RTX 4070",
  "source_span": [43, 51],
  "normalized": true,
  "taxonomy_binding": null,
  "status": "REQUESTED",
  "evidence": []
}
```

Allowed strength values:

- `hard`: must match or be declared unavailable/contradicted.
- `preferred`: ranking preference, not a silent hard filter.
- `optional`: useful ranking signal.
- `unknown`: not supplied; may be asked only if valuable.
- `relaxed_by_user`: an explicitly approved alternative.

### 4.3 Pending question

```json
{
  "question_id": "q-123",
  "intent_id": "intent-id",
  "state_version": 12,
  "slot": "printer_output_type",
  "slot_type": "enum",
  "category": "printers",
  "question": "Do you need black-and-white printing only, or color as well?",
  "accepted_values": ["black_and_white", "color", "either"],
  "required_to_search": false,
  "expires_on_new_intent": true
}
```

### 4.4 Taxonomy binding

Keep these fields separate:

```json
{
  "user_field": "gpu_model",
  "taxonomy_aspect_name": "GPU",
  "taxonomy_value": "NVIDIA GeForce RTX 4070",
  "category_id": "177",
  "source": "LIVE_TAXONOMY",
  "confidence": 0.96,
  "alternatives": ["NVIDIA GeForce RTX 4060"]
}
```

`Brand`, `GPU`, `Graphics Processing Type`, `Condition`, seller badges and sort/ranking controls must be distinct types. No free-text label should be inserted into an aspect merely because it was returned by a UI/filter helper.

## 5. Universal decision policy

The policy should evaluate turns in this order:

1. Explicit mobile/purchase action.
2. Product detail question about an existing listing.
3. Comparison or “which is best?” question.
4. Explicit refinement of the current intent.
5. New product/topic request.
6. Valid answer to the current pending question.
7. Direct search with sufficient product identity/specifications.
8. Broad discovery or guided recommendation.
9. Clarification only when ambiguity prevents a useful and truthful next step.

The ordering must include a topic-change check before treating a message as a refinement. A new product noun such as “gaming consoles” or “sewing machine” starts a new intent even when an old laptop intent is active.

### Search decision

Search immediately when:

- the user gives an exact model or enough hard constraints;
- the user explicitly says show/list/find available options;
- guided discovery has reached a useful search state;
- the user asks for cheaper/more/alternative listings under the same intent.

Ask one question before search when:

- the product type is materially ambiguous;
- a hard requirement has two incompatible meanings;
- the answer changes the category or the search scope;
- the requested action cannot safely identify a listing.

Guide first when:

- the user says suggest, recommend, help me choose or best;
- the product is broad and the use case materially changes the suitable type;
- the user likely needs product-family education.

Never ask a question merely because a category profile contains an optional slot. Never delay an explicit “show all” request for a full interview.

## 6. Category-aware profile system

Profiles are data, not separate chatbot implementations. Each profile should contain:

```json
{
  "category_key": "laptops",
  "taxonomy_candidates": [],
  "primary_use_cases": ["office", "programming", "gaming", "university"],
  "discovery_slots": [
    {"slot": "use_case", "priority": 1, "required_for_guidance": true},
    {"slot": "brand", "priority": 2},
    {"slot": "processor", "priority": 3},
    {"slot": "ram", "priority": 3},
    {"slot": "storage", "priority": 3},
    {"slot": "gpu_model", "priority": 3},
    {"slot": "condition", "priority": 4},
    {"slot": "budget", "priority": 4}
  ],
  "taxonomy_bindings": {},
  "ranking_features": ["fit_for_use_case", "verified_specs", "total_price", "condition", "seller"],
  "disallowed_inferences": ["gpu_model_from_graphics_type"]
}
```

Use three sources:

1. Curated guidance: human-friendly explanations and meaningful questions.
2. Live taxonomy: category IDs, leaf status, aspects and valid values.
3. Live inventory: observed refinements and listing evidence.

Curated guidance may explain that programming benefits from RAM and SSD. It must not claim that a value is available on eBay until taxonomy/listing evidence supports it.

Initial profile examples:

- Laptop: use case, brand, model family, processor, RAM, storage, GPU model/type, display, condition, budget.
- Monitor: use case, size, resolution, refresh rate, panel type, stand, connectivity, condition, budget.
- Printer: print purpose, black/color, laser/inkjet, all-in-one, duplex, connectivity, condition, budget.
- Camera: use case, camera type, brand, mount, sensor, body/kit, resolution/video, condition, budget.
- Furniture: room, product type, dimensions, material, style, capacity, color, condition, budget.
- Books: language/topic, programming language or subject, level, format, edition, condition, budget.
- Exercise bike: subtype, workout intensity, resistance, capacity, tracking, condition, budget.

Profiles should be extended from observed taxonomy/inventory rather than copied into hardcoded category-specific branches.

## 7. Correct flow for the laptop example

### Turn 1

User: `I want to buy a laptop.`

Decision:

```json
{
  "message_type": "NEW_INTENT",
  "interaction_mode": "BROAD_DISCOVERY",
  "active_category": "laptops",
  "next_action": "ASK_GUIDED_QUESTION",
  "pending_slot": "use_case",
  "requires_search": false
}
```

Response:

```text
What will you mainly use it for—office work, university, programming, gaming or everyday use?
```

### Turn 2

User: `Programming.`

Apply an answer patch, clear the use-case question, preserve the laptop intent, and ask the next useful question:

```text
For programming, I would prioritize a capable processor, at least 16GB RAM and fast SSD storage.
If you work with AI or GPU-heavy development, dedicated graphics may help.
Do you prefer a brand such as Apple, Dell, Lenovo or HP, or should I compare all brands?
```

### Turn 3

User: `I want a MacBook with 16GB RAM, 4GB GPU and 2TB SSD. Suggest some good and cheaper products.`

The parser must preserve `Apple/MacBook`, `16GB RAM`, `2TB storage`, lower-price ranking and the GPU statement. It must detect that `4GB GPU` may mean dedicated VRAM and may not map directly to Apple unified-memory specifications.

Correct response:

```text
I’ll focus on MacBooks with 16GB memory and 2TB storage and rank the lower-priced options with verified specifications and good seller evidence.

One point needs clarification: MacBooks may use integrated Apple graphics and unified memory rather than a separate 4GB GPU-memory field. Do you need good graphics performance, or is 4GB dedicated GPU memory a strict requirement?
```

If the user says good graphics performance, normalize the requirement to `graphics_performance=preferred` and search. Do not pretend that a 4GB dedicated GPU filter was applied.

### Search response

Only after actual Browse results are returned and validated:

```text
I found these matching options. The first is my best-value recommendation because its 16GB memory and 2TB storage are verified, while its total price and seller evidence are stronger than the alternatives. I could not verify a separate 4GB GPU-memory field for MacBooks, so I ranked graphics performance using the available model/specification evidence.
```

Every recommendation needs a reason tied to verified fields. “Best,” “cheapest,” “good reviews” and “popular” must not be asserted without the corresponding evidence.

### Details

Resolve “the first laptop” against the immutable display batch, then answer only from listing/detail evidence:

```text
Verified details: model, processor, memory, storage, display, condition, seller, shipping and return information. The listing does not specify [field], so I cannot verify that detail.
```

### Cart

The assistant may issue a cart action only after explicit user instruction, a current unexpired listing reference and capability checks. It must report success only after the cart postcondition is independently observed:

```text
The listing was added to the cart and I verified it in the current cart view. You can continue through eBay’s secure checkout for address and payment details.
```

If verification fails, report failure/unknown; do not claim success.

## 8. Search, validation and ranking contract

### Search compiler

- Compile only taxonomy-supported filters.
- Preserve unresolved hard requirements in the ledger.
- Do not broaden hard requirements automatically.
- Use user destination, marketplace and currency context.
- Persist query version, cursor/offset and seen listing IDs.
- Return typed `SUCCESS`, `EMPTY`, `PARTIAL` or `ERROR` outcomes.

### Result validator

For each item and requirement, return:

```text
MATCH | CONTRADICTION | UNKNOWN
```

Examples:

- RTX 4070 requested; listing says RTX 4070: `MATCH`.
- RTX 4070 requested; listing says RTX 3060: `CONTRADICTION`.
- GPU absent from listing: `UNKNOWN`.
- Canon requested; listing brand missing: `UNKNOWN`, not `MATCH`.

Items with a contradicted hard requirement cannot be exact matches. Items with unknown hard fields may be shown only under an explicit “unverified” or “possible match” label, never as confirmed matches.

### Ranker

Rank only after hard-constraint validation. Use category profile features and verified evidence:

```text
score = hard_match_gate
      + use_case_fit
      + verified_spec_coverage
      + user_preference_fit
      + total_price_value
      + condition_fit
      + seller/shipping evidence
```

Unknown facts receive no positive credit. Missing shipping cannot earn free-shipping credit. An item with a lower price but a contradicted hard requirement cannot outrank an exact match.

## 9. Implementation plan for the current repository

### Phase 0: freeze correctness boundaries

1. Disable production synthetic products/details.
2. Make all mock providers explicit test/demo dependencies.
3. Ensure every response/action includes a decision ID and state version.
4. Remove generic fallback claims such as “typically most popular” unless evidence exists.

### Phase 1: canonical turn decision and state

1. Create one `TurnDecision` schema.
2. Make `interpret_turn` the only semantic router.
3. Convert existing fast planner/new-search heuristics into inputs or validators, not competing decisions.
4. Add `topic_relation`: `new`, `same`, `related`, `unknown`.
5. Add question ID and slot type to pending state.
6. Apply typed patches with explicit `SET`/`REMOVE`; never merge fallback defaults as user changes.
7. Persist state, decision, outcome and display snapshot atomically.

### Phase 2: category and discovery

1. Add a profile registry keyed by normalized product family.
2. Store `product_candidate`, `resolved_category`, `resolved_subcategory` and `category_path` separately.
3. Lock the active category after a valid selection; only an explicit new product intent can replace it.
4. Use one useful profile question at a time.
5. Support direct inventory requests that bypass optional interviews.

### Phase 3: taxonomy/aspect correctness

1. Add typed taxonomy bindings.
2. Separate aspect name, aspect value, brand, seller badge, sort and ranking controls.
3. Carry selected category ancestry from the same candidate object.
4. Preserve live/offline provenance per fact.
5. Keep condition, cosmetic grade, refurbishment and certification distinct.
6. Implement generic typed operators and unit handling.

### Phase 4: search/result correctness

1. Rebuild queries from canonical state after every patch.
2. Preserve hard requirements and ask permission before relaxation.
3. Add category/use-case relevance gates.
4. Return real API errors and empty results without synthetic listings.
5. Add pagination with cursor/offset, query version and seen IDs.

### Phase 5: evidence-constrained advisor

1. Use one response policy after search/validation/ranking.
2. Answer detail questions from the selected listing/evidence ledger.
3. Mark unknown fields as unknown.
4. Resolve comparison references against the immutable display batch.
5. Explain recommendation reasons using verified fields.

### Phase 6: action safety

1. Require explicit user action intent.
2. Validate current listing reference and capability.
3. Dispatch through the transactional outbox.
4. Verify the postcondition independently.
5. Report success, failure or unknown honestly.

## 10. Acceptance test matrix

Each test must assert both the response text and the structured decision/state.

| Scenario | Required assertion |
|---|---|
| `I want a laptop` | New laptop intent; one use-case question; no search |
| `Laptop for programming` | Programming guidance; laptop context retained |
| `documents` after printer question | `ANSWER_PENDING_SLOT`; pending question cleared; printer context retained |
| `Show all microwave options` | Direct listing search; no fake brands |
| `recumbent bike` after exercise-bike question | Exercise-bike subcategory retained; no bicycle taxonomy |
| `I want programming books` | Ask language/topic/level or honor explicit show-all request |
| `Affordable gaming consoles` | New console intent; lower-price preference; no modification error |
| `Suggest bookshelves` | Guidance/recommendation response; no generic menu |
| `10 by 10 condition` | Clarification; no Open Box assertion |
| `Canon mirrorless, Like New` | Canon and Like New remain hard constraints |
| `ASUS RTX 4070` | GPU model preserved; no RTX 3060 substitution |
| Office storage cabinets | Office-relevant category/results; bathroom/medical mismatch rejected |
| Show cheaper ones | Same category and hard filters; price ranking changed only |
| Which is best? | Comparison/recommendation against selected batch and evidence |
| Tell me more | Detail lookup, no unrelated new search, no invented facts |
| Add this to cart | Explicit action, current item, verified postcondition |

Required invariants for every test:

- correct message type and interaction mode;
- correct active category/subcategory;
- previous hard constraints preserved;
- pending slot answered only when slot-compatible;
- taxonomy binding correct;
- search decision justified;
- result evidence classified as match/contradiction/unknown;
- no fabricated brand, condition, popularity, seller or specification;
- response answers the current user question;
- actions are verified before success is reported.

## 11. Definition of done

The system is ready for wider category rollout only when:

1. There is exactly one canonical turn decision per user message.
2. New intent, follow-up answer and modification are distinguishable by tests.
3. Pending questions are ID/slot/type bound.
4. Active category context survives subcategory answers.
5. Hard requirements cannot be silently broadened or replaced.
6. Taxonomy metadata cannot become listing evidence.
7. Production paths cannot return synthetic products/details.
8. Missing evidence is `UNKNOWN`, not a default match.
9. Ranking is category/use-case aware and evidence-based.
10. Details, comparison and mobile actions resolve against immutable current results.
11. Cart/action success is reported only after postcondition verification.
12. The acceptance matrix passes for all supplied failure cases and representative new categories.

## Final recommendation

Retain the existing seven logical stages, but add a mandatory conversational policy layer and make the data contracts between stages strict. Do not create one hardcoded conversation flow for every eBay category. Do create category profiles that define useful discovery slots, taxonomy bindings, relevance rules and ranking features.

The first implementation priority is not better wording. It is the canonical decision/state contract, followed by category locking and taxonomy typing. Once those are correct, response templates become much easier to make natural because the assistant will finally know what the user asked for, what remains unknown, which listing facts are verified and what action is actually permitted.
