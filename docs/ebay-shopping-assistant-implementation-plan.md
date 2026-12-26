# Universal eBay Shopping Consultant: complete implementation plan

Status: implementation in progress. Phase 1 policy/contracts and Phase 2 state/result-persistence foundations are integrated; see [implementation status](phase-1-2-implementation-status.md) for verification and remaining gates. Later phases are not complete.
Date: 2026-11-05.
Baseline: [Repository audit](ebay-shopping-assistant-audit.md), findings A01-A50, plus its test, observability and privacy findings.

## 1. Objective and definition of zero hardcoding

Preserve the seven-stage architecture while replacing contradictory routing, example-specific shopping rules and invented facts with shared typed logic, discovered capabilities, explicit state and verified evidence.

**Client outcome:** a conversational shopping consultant that discovers needs, explains relevant choices, helps the user develop preferences, finds actual listings, compares them and assists with the chosen purchase action. Returning a product list is an intermediate outcome, not the complete experience.

**Requirement clarification after client review:** earlier audit wording favored search-first for clear broad categories. The client's latest requirement refines that behavior: a broad undecided request should normally receive useful guidance and one high-value use-case question before a product shortlist. Exact-model, sufficiently specified and explicitly direct-search requests proceed to discovery without a compulsory interview. A04 remains a defect in rigid or repeated interviewing, not a prohibition on helpful guided discovery. The policy below supersedes any interpretation that every clear category must immediately produce listings.

For this project, **zero shopping-behavior hardcoding** means:

- No fixed product/category/brand list determines whether the system understands a request.
- No example-specific substitutions such as a preferred scale, year, GPU, capacity or price floor.
- No invented seller statistics, condition, shipping, returns, stock, specifications or personal preferences.
- No guessed product cards, ordinal targets or screen coordinates.
- No fixed response paragraph determines the answer independently of the user's actual question and evidence.
- No moving those assumptions into JSON, a registry or an LLM prompt and calling the system dynamic.
- No production fallback to demo/mock products or synthetic details.

Explicit, tested contracts remain necessary: API syntax, field types, supported operators, unit definitions, authentication, action authorization, state transitions and confirmation policy. Operational limits and ranking configuration are versioned settings. Fixtures may contain example products, but are test-only. A verified standards-based semantic adapter is allowed; an undocumented product-specific exception is not.

Universal does not mean guessing every ambiguous request or claiming facts absent from a seller's listing. Unknown categories can be discovered, unknown attributes remain explicit, and a meaningful clarification is a valid outcome when evidence is insufficient.

### 1.1 Client-facing conversation policy

The common conversational model is:

```text
Need <-> Guidance <-> Preference <-> Product Discovery
                                <-> Comparison <-> Decision <-> Purchase Assistance
```

These are revisitable activities, not mandatory sequential gates. Users can enter at any point, skip guidance, change a preference, compare existing products or ask an educational question without restarting discovery.

Keep the six message types. Select an adaptive advisory mode within the authoritative TurnDecision, rather than adding another independent router:

| Advisory mode | When it is useful | Expected next behavior |
|---|---|---|
| BROAD_DISCOVERY | User names a category but has not expressed needs or a direct-search preference | Acknowledge the need; ask one useful use-case/priority question, with relevant illustrative choices if helpful |
| GUIDED_DISCOVERY | Need/use case or brand/family is known, but the user wants help choosing | Explain relevant trade-offs; suggest grounded product types/families or soft specification targets; ask at most one useful next question |
| SPECIFIC_SEARCH | Exact model, sufficient requirements, or explicit request to show/search products | Search and present actual matches; clarify only essential identity/compatibility ambiguity |
| RECOMMENDATION_DECISION | User asks for the best, a comparison, or help choosing | Use valid existing evidence or fetch candidates; recommend with reasons, uncertainties and trade-offs |

Mode is recalculated from the actual request and state. It is not a permanent user label or a category-specific script. A beginner can ask for direct search; an expert can ask for guidance.

Examples below describe policy acceptance scenarios, not hardcoded production mappings or verified product recommendations:

| User request | Required response behavior |
|---|---|
| “I want a laptop” | Ask what the user will mainly use it for; do not return a questionnaire or require a GPU/brand immediately |
| “I need a laptop for office work” | Explain relevant productivity trade-offs and suitable options using grounded guidance; ask one useful preference question if needed |
| “I want an HP laptop” | Respect the brand; guide through relevant discovered families/types if the user is undecided, without asking which brand again |
| “I want HP ProBook” | Start from the known family; guide or search based on the requested operation, without returning to broad category onboarding |
| “HP ProBook i5, 16GB, 512GB” | Preserve all stated requirements; search, or ask a materially useful missing preference only if the user is seeking guidance |
| “Find the best one; budget is flexible” | Mark budget as flexible and search/rank; do not require a numerical budget or ask the same question again |
| “Find MacBook Pro M3” | Direct model search; no use-case interview unless essential ambiguity remains |
| “Compare these two” | Resolve the shown products and compare relevant verified facts immediately |
| “Same one in black” | Preserve model/configuration identity; inspect variations or find a matching alternative listing |
| “Buy this one” | Resolve the selected listing, satisfy applicable confirmation/variation requirements and execute with verification |

### 1.2 Next-best-question selection

One response contains useful guidance or a direct answer, plus **zero or one important question**. One sentence bundling brand, budget, size and condition is still multiple questions and is not allowed. Offer a few relevant answer examples only as aids, not as the full list of allowed user responses.

Generate candidate questions from the user's unmet goal, discovered attributes, compatibility/fit constraints, meaningful candidate differences and prior answers. Select a question only when its expected decision benefit outweighs the interruption:

1. An ambiguity blocking the requested action or safe identification takes precedence.
2. For a broad undecided request, the most useful use-case or priority question normally comes next.
3. Later questions address the uncertainty that most changes suitability or the shortlist, rather than following a fixed brand -> RAM -> storage -> budget sequence.
4. Exclude already answered, declined, delegated, flexible or currently irrelevant fields. “You choose” delegates a preference; it is not missing input.
5. If the user asks for search, details, comparison or recommendation and enough context exists, perform it instead of extending an interview.
6. If no candidate question has material benefit, answer/search/recommend with appropriate uncertainty and no forced question.

The interpreter can propose questions and relevance explanations. A deterministic policy validates their scope, previously answered fields, allowed effects, user pace and maximum question count. It does not need fixed product-category question lists.

### 1.3 Category-aware guidance without invented category scripts

Build an advisory context from four distinct inputs:

- User need and explicit priorities.
- Marketplace category hierarchy/aspects and actual inventory/refinements.
- Relevant product-family relationships and technical guidance from traceable product/manufacturer or other approved reference evidence, when necessary.
- Known listing differences, compatibility constraints and remaining uncertainty.

Taxonomy describes categories and attributes; it does not independently prove which brand is best for office work, processor performance, microphone quality, comfort or product-family suitability. Brand/family discovery can use observed listings and trusted product references. The guidance layer must not treat market frequency or attribute presence as proof of quality.

Store guidance evidence separately from seller-listing facts. Label a suggested specification as advisory, with assumptions and rationale, until the user adopts it. Do not silently turn “office work” into mandatory RAM/CPU/storage requirements or make model knowledge a seller-confirmed specification.

Candidate decision dimensions vary by context: fit/size system may dominate footwear, lens compatibility may dominate a camera request, phone compatibility may dominate a watch request, and space/dimensions may dominate furniture. These are evaluation examples, not dispatch branches. The same mechanism must discover meaningful dimensions for an unfamiliar category without a code change.

### 1.4 Conversational quality and purchase progression

- Respond to the user's last answer: acknowledge the new information, explain its decision impact and move forward without repeating known facts as questions.
- Explain suitable choices before asking a preference when the user needs guidance. Do not force them to name technical specifications they do not understand.
- Distinguish a suitable product family from a recommended actual listing. “This family could fit” is not “this seller's item is the best.”
- When asked for the best, obtain actual inventory and compare meaningful evidence; flexible budget does not imply the highest price.
- After listing results, continue to help decide: direct recommendation, relevant trade-offs, missing information, optional deeper comparison or alternatives. Do not conclude every turn with generic refinement language.
- After selection, open the existing listing and verify it. Then offer only the buying options actually available; do not repeatedly ask whether to buy before the user has seen the relevant evidence.
- General buying explanations should be brief and contextual, and adapt to expressed knowledge. Do not infer expertise permanently from one message.

## 2. Non-negotiable invariants

1. Every turn has one authoritative decision; downstream components cannot reclassify it.
2. Every mutation has an authenticated user/session/device and an allowed effect in that decision.
3. Unmentioned requirements remain unchanged; inferred preferences never silently become hard requirements.
4. Product identity, requirement predicates, discovery metadata and listing facts are distinct data.
5. Every factual response claim points to evidence with source, scope and freshness.
6. MATCH, CONTRADICTION and UNKNOWN remain distinct through discovery, validation and presentation.
7. A displayed result index refers to one immutable batch, not whatever list is currently convenient.
8. A listing selection reuses the selected listing; it does not perform a new keyword search.
9. Device acknowledgement means acknowledged, not verified.
10. Consequential unknown outcomes are reconciled before any retry.
11. One device executes one mutation at a time; unrelated devices and sessions remain isolated.
12. API failure, extraction failure, no exact match and successful empty results are different outcomes.
13. Advisory mode and next-question choice belong to the same authoritative decision; they cannot override an explicit direct request.
14. A question is not repeated after an accepted answer, flexible/delegated preference or opt-out unless a material change makes it necessary and the reason is explained.

## 3. Target architecture and boundaries

```text
Authenticated request / voice / dashboard
  -> Stage 1: session context + single TurnDecision
  -> Stage 2: canonical extraction + validated RequirementPatch
  -> Stage 3: capability discovery + SearchPlan compilation, when needed
  -> Stage 4: production Browse requests / item evidence retrieval, when needed
  -> Stage 5: typed predicate evaluation + evidence ledger
  -> Stage 6: consistent ranking + ResponsePlan
  -> Stage 7: authorized device command + independent verification, if requested
  -> final ResponsePlan update + text/cards/TTS + persisted turn outcome
```

The response layer is a cross-cutting presenter, not an eighth search stage. It may emit a truthful progress event before execution and a verified final response afterward. Detail, comparison, selection, resume and preference-only turns can skip discovery/search. Read-only question handling cannot automatically navigate the phone.

Use existing `LiveDiscovery`, native menu graph/control execution and correlated action/screen acknowledgements where they satisfy these contracts. Repair and integrate them; do not replace useful verified behavior with a second competing implementation.

Suggested module boundaries, to be introduced incrementally:

| Boundary | Responsibility |
|---|---|
| `backend/domain/` | Versioned context, requirements, facts, decisions, results and commands; no device/network side effects |
| `backend/conversation/` | Structured interpretation, reference resolution, turn policy and response plans |
| `backend/storage/` | PostgreSQL/local SQLite repositories, migrations, transactions and outbox |
| `backend/ebay/` | One production transport, category/capability discovery, item/variant identity and evidence retrieval |
| `backend/filters/` | Capability-aware compilation and shared predicate semantics |
| `backend/recommendation/` | Preference model, scoring, trade-offs and traceable ranking reasons |
| `backend/actions/` | Authorized command planning, queues, reconciliation and postconditions |
| `artemis/gateway/` | Transport adapters and stage telemetry, not business-policy duplication |
| Android helper | Durable command claim/result ledger and serial mutation execution |

These names are proposed boundaries, not a requirement to create wrappers around all existing functions. Move or adapt each authority once; retire the competing path in the same migration.

## 4. Canonical contracts

Define typed schemas before moving business logic. All externally received objects are validated; timestamps and money are typed rather than parsed repeatedly from display strings.

### RequestContext and ConversationState

- Request/turn ID, authenticated user ID, stable session ID, transient connection ID and explicitly selected device ID.
- Environment, marketplace, locale, buyer destination and currency context; unknown values are nullable.
- Active intent ID, suspended intent references, state version, query version, selected listing/variant and current display batch.
- Pending question with question ID, intent ID, requested field/type, offered choices if applicable and expiry/context revision.
- Explicit preference/knowledge signals, provenance and optional user-approved long-term memory references.
- Advisory mode/reason, current decision activity, answered/declined/delegated/flexible preferences, guidance already delivered and next-question rationale. Unknown budget, flexible budget and declined-to-share budget are different states.

### ProductIdentity and RequirementPatch

- Original wording and source spans; canonical product identity separate from a possible taxonomy category.
- Optional model/product identifiers and requested variation identity.
- Requirements expressed as predicates with field, qualifier, operator, typed value, unit/system, AND/OR structure and source.
- Hard requirement versus soft preference, explicit versus inferred, active versus removed.
- Patch operation: UNCHANGED, SET, ADD_ALTERNATIVE or REMOVE; absence is not false.
- Use cases retained as ranking signals unless the user explicitly authorizes a specification requirement.
- Cross-field conflicts and ambiguity remain structured issues, not silent rewrites.

### TurnDecision

Retain the six message types as a compatible classification field, but add an explicit operation:

`NEW_SEARCH`, `ANSWER_SLOT`, `MODIFY_REQUIREMENTS`, `ANSWER_DETAIL`, `COMPARE`, `RECOMMEND`, `EXPLAIN_RANKING`, `MORE_RESULTS`, `RESUME_INTENT`, `CLOSE_INTENT`, `FIND_ALTERNATIVE_SELLERS`, `SELECT_EXISTING_LISTING`, `DEVICE_NAVIGATION`, `LISTING_ACTION`, `CLARIFY`, `CONFIRM_ACTION`.

Include resolved/unresolved target references, intent/batch/version IDs, changed fields, requested comparison dimensions, required evidence, whether search is required, allowed effects, confirmation requirement and reason codes. A message can contain multiple ordered operations only when explicitly interpreted and validated as a compound request.

Include advisory mode, requested pace (guided/direct/delegated/unspecified), guidance objective and optional next-question plan. These fields do not form a second classifier. “Enough information” is operation-specific: guidance can proceed without listings, a useful search can proceed without every preference, and a listing recommendation needs actual candidate evidence.

### DiscoverySnapshot and SearchPlan

- Environment/marketplace/locale, category tree/version and selected suggestion with its own ancestors.
- User-selected category versus inferred candidate versus validated category.
- Observed taxonomy definitions, search refinement values and dependencies, each with source and expiry.
- Per-requirement resolution, supported channel and compilation outcome.
- Compiled keyword/filter/sort/page parameters and retained local predicates.
- Search fingerprint derived from normalized discovery requirements; preference-only changes have a separate ranking revision.

### ListingSnapshot, Fact and ValidationResult

- Actual listing REST/legacy/group IDs and URLs; product/model identity is separate from seller listing identity.
- Money as decimal amount plus currency; base price, shipping, known payable components and unknown components remain distinct.
- Variant, seller, condition, availability and supported buying actions with observed evidence.
- Fact records contain field/value/unit, source kind/reference, observed time, valid scope, freshness and extraction confidence.
- Per-predicate verdict MATCH, CONTRADICTION or UNKNOWN, source fact references and stable reason code.
- No seller-supplied claim is promoted into independent hardware certification; wording reflects the evidence scope.

### DisplayBatch, MobileCommand and ResponsePlan

- DisplayBatch is immutable: intent/query/ranking revision, ordered listing references, spoken/card order, cursor, seen IDs and screen observation links.
- MobileCommand includes stable ID, payload hash, target user/session/device/listing/variant, batch/version, confirmation reference and lifecycle/evidence.
- ResponsePlan includes the actual question/operation, answer facts, selected products, recommendation/reasons, missing facts, mandatory caveats, available actions and presentation depth.
- ResponsePlan also separates educational guidance claims from listing claims, names the current decision trade-off, and contains at most one next-question object with its target field and rationale.

## 5. Implementation phases and reviewable deliverables

### Phase 0 — Evidence containment and baseline

Primary files: `backend/ebay/browse_client.py`, `artemis/ai/conversational_advisor.py`, `artemis/gateway/server.py`, `dashboard.py`, `session.py`, Android `MessageRouter.java`.

- Preserve the current audit and test results; record current working-tree state without reverting user changes.
- Disable production mock fallbacks and fabricated detail/legacy/group responses. Introduce explicit test-only providers with provenance that cannot enter production validation.
- Remove unknown-to-confirmed defaults and synthetic ordinal products. Missing identity yields unresolved, not a fake card.
- Preserve the original failure outcome for duplicate commands; do not acknowledge previous failures as success.
- Stop premature opened/cart/checkout success messages; return pending/unknown until verification.
- Protect all HTTP/WebSocket observation and control routes; remove public token disclosure, restrict origins, validate target URLs and escape listing content in dashboard rendering.
- Guard checkout transitions according to the supplied explicit-confirmation specification across conversational and direct routes.

Exit gate: production failure paths produce no synthetic products/facts; unauthorized control fails; invalid indices cannot tap; no completion claim is generated solely from dispatch. These repairs precede the larger refactor.

### Phase 1 — Canonical schemas and one policy authority

Primary files: proposed `backend/domain/`, `turn_classifier.py`, `multi_turn_merger.py`, `pipeline.py`, `backend/intent/`.

- Implement the contracts in section 4 with versioned serialization and stable reason codes.
- Define a pure turn-policy function: interpretation + current context -> validated TurnDecision.
- Define the effect authorization matrix: a detail/comparison question permits reads, not opening/variant/cart actions; explicit selection permits opening only; checkout needs the applicable confirmation.
- Separate semantic interpretation from deterministic execution policy. LLM output is schema-constrained, grounded in the utterance and context, and never itself an executable command.
- Replace the three independent routing authorities with compatibility adapters to this policy. Do not keep a later heuristic that can override the decision.

Exit gate: a turn has exactly one decision record; incompatible effects are rejected before dispatch; old router outputs cannot override policy.

### Phase 2 — Transactional state, storage and migrations

Primary files: `artemis/memory/database.py`, `supermemory.py`, `backend/filters/registry_store.py`, proposed repositories/migrations.

- Support PostgreSQL as the configured server authority and SQLite as local mode through the same repository contracts. Do not dual-write independent sources of truth.
- Add schema migrations for sessions, intents, predicates, questions, discovery snapshots, listing facts, display batches, decisions, commands and final outcomes.
- Create a stable authenticated session independent of socket connection. Bind/rebind connection and device, then restore only that session's state.
- Apply RequirementPatch with optimistic state-version checks. Compute search fingerprints; increment query_version and supersede result batches only for search-defining changes. Preference-only updates rerank existing valid candidates.
- Atomically commit decision/state transition and any command outbox entry. Perform network work outside long-running transactions; conditionally attach returned results only if their intent/version remains current.
- Preserve previous intents as suspended; resume/close by stable ID or an unambiguous contextual reference, retaining unrelated intents.
- Add expiry/retention and deletion handling. Quarantine old untrusted caches and fabricated/default-derived facts; do not migrate them as verified evidence.
- Keep long-term memory optional and consent/provenance-based. Remove manufactured default brand/condition/size preferences. Store preferences separately from listing truth.

Exit gate: restart/reconnect restores the right intent and batch; stale writes cannot replace current results; budget-only updates preserve every unrelated filter; both stores pass the same contract scenarios.

### Phase 3 — Universal query interpretation and normalization

Primary files: `constraint_parser.py`, `query_requirements.py`, `turn_classifier.py`, `category_interviewer.py`, mergers and `backend/intent/`.

- Interpret against pending question, active/suspended intents, current display batch and selected product. Do not classify a short slot answer independently as a new product.
- Extract arbitrary product identities and field predicates using structured interpretation; validate source spans and reject unsupported invented requirements.
- Associate quantities with field/unit/system; prevent storage/RAM, year/price, diameter/screen-size and size-system confusion.
- Preserve cosmetic condition, refurbishment, certification and exclusions separately.
- Apply one shared normalization step to LLM and non-LLM paths. Rebuild search keywords from canonical product/model identity after modifications, rather than stripping words with overlapping category regexes.
- Fallback behavior preserves source text and uncertainty; it does not invent missing structured facts. Clear product identity may still permit a broad search with undiscovered predicates retained.
- Replace mandatory category interviews with the adaptive advisory-mode and next-best-question policy in section 1. For broad undecided requests, discover the most useful need first; for explicit direct searches or sufficiently specified requests, proceed without a compulsory interview. Optional preferences never become permanent search gates.
- Persist guided conversation progression and answered/delegated/flexible preferences. “Office work” must advance the conversation; “budget is flexible” must close a pending budget question rather than trigger it again.
- Implement same-family refinement, new intent, same-model color request, dissatisfaction, recommendation and generic guidance operations.
- Support Roman Urdu/mixed-language interpretation through the same schema; preserve listing identifiers and user-facing language preference. Do not make English-only keyword lists the supported-language boundary.

Exit gate: all audited wording failures have correct decisions; unseen categories take the same pipeline; follow-ups patch only mentioned fields; broad requests receive useful progressive guidance and at most one relevant question, while specific/direct requests skip unnecessary interviewing.

### Phase 4 — Live capability discovery and safe compilation

Primary files: `live_discovery.py`, `search_resolver.py`, `category_resolver.py`, taxonomy/aspect clients, compilers and capability registry.

- Obtain category trees by environment/marketplace; distinguish inferred suggestions from explicitly selected categories. Validate ambiguous candidates using query identity, hierarchy and observed results.
- Carry the chosen suggestion and its own ancestry together. Remove product-specific category guards as authorities.
- Keep taxonomy possible values distinct from observed search refinements and listing facts. Treat partially available metadata explicitly.
- Remove offline examples as live evidence. An expired/previously observed cache may be used only with truthful provenance and a documented degraded policy, never fabricated freshness.
- Resolve arbitrary field names against discovered definitions; use typed units/qualifiers and schema-aware semantic matching with ambiguity checks.
- Implement generic eq/neq/in/not_in/range predicates, Boolean grouping and safe unit conversions. Compile only operators supported by the target channel; retain the rest for local validation or clarification.
- Preserve aspect dependencies and cardinality. Remove literal scale/year/GPU/capacity substitutions, broad numeric substring matches, hidden price floors and global obsolete-value exclusions.
- Compile Browse-supported fields using verified protocol contracts. Native-only capabilities remain native-only; an endpoint registry entry is not proof that a filter exists or is accepted.
- Produce a per-requirement ledger: resolved, compiled, pending local evidence, unsupported or ambiguous. Conflicting requirements cannot silently disappear.

Exit gate: all compiled values have traceable capability support; no offline fact gets LIVE provenance; unsupported predicates remain visible; arbitrary valid scales, years and dimensions work without new branches.

### Phase 5 — One production Browse service and retrieval policy

Primary files: both Browse clients, `auth.py`, `item_details.py`, API executor and location compilation.

- Consolidate search, details, legacy-ID resolution, groups and compatibility calls behind one transport/context. Convert alternate clients into adapters, then retire them.
- Apply environment/marketplace/locale/destination consistently. Do not assume US postal code, currency or seller location.
- Return typed SUCCESS, EMPTY, PARTIAL, UNAVAILABLE and ERROR outcomes; preserve warnings and rejected-filter information.
- Cache by operation/context/identifier/fieldgroups with bounded lifetime; refresh volatile item price, shipping, availability and variant state before consequential use.
- Handle authentication expiry, rate limits and transient failures with bounded read retries. Do not retry consequential actions just because a transport failed.
- Persist API total/next/page information and immutable display batches; deduplicate seen listing IDs for more-results requests.
- Fetch missing details on demand for the requested question/comparison and highest-value candidates, with configurable lookup/time budgets. Do not request every endpoint on every turn.

Exit gate: offline/errors never create listings; sandbox details cannot use production endpoints; cache entries cannot cross contexts; successful empty results and failed searches remain distinguishable.

### Phase 6 — Authoritative predicates and evidence enrichment

Primary files: `artemis/ebay/validator.py`, `backend/filters/result_verifier.py`, evidence/spec extraction and item-details service.

- Replace legacy-first validation with one predicate evaluator shared by API, cached listings and screen evidence.
- Enforce exact operator semantics; remove implicit RAM minima and storage tolerances for equality. Any domain equivalence must be explicit, typed and traceable.
- Evaluate all alternatives and AND/OR groups, including exclusions, seller location, destination shipping, condition, certification and requested seller constraints.
- Merge detail facts for all requested fields, not only localized aspects. Revalidate and reclassify contradictions into rejected, not unconfirmed.
- Use explicit aspect facts first; title extraction is permitted only with field attribution and source/confidence. Never infer model specifications as seller-confirmed listing facts.
- Missing required evidence is UNKNOWN; optional missing evidence is shown as missing, not a reason to invent defaults.
- Preserve unconfirmed candidates as labelled alternatives when useful; present verified matches first. Never call an unconfirmed candidate an exact match.
- Compute known cost components as Decimal/currency values. Unknown shipping/tax/import charges remain disclosed unknowns.

Exit gate: every hard predicate has a verdict/evidence reference; all audited fabricated-RAM/returns/condition failures disappear; enrichment cannot upgrade a contradiction to a verified match.

### Phase 7 — Recommendation and conversational response engine

Primary files: `ranker.py`, `conversational_advisor.py`, speech generation, comparison/detail routes and response rendering.

- Build one ranking pipeline after hard constraints, using user preferences, known cost, listing evidence and relevant discovered attributes.
- Separate feasibility, preference fit, seller-risk signals, evidence completeness and diversity. Do not equate expensive with premium or missing shipping with free shipping.
- Generate a traceable ComparisonPlan for the actual requested products and dimension. Retrieve necessary missing evidence before claiming a winner.
- For unfamiliar use cases, interpret soft goals against available attributes, expose uncertainties and ask a focused question if needed; do not invent a hardware-performance order from model names.
- Implement a traceable guidance provider for product types/families and technical trade-offs, separate from listing verification. Use approved source evidence where taxonomy/inventory cannot establish the advice; when guidance is ungrounded, offer honest decision dimensions instead of confident brand/specification claims.
- Implement the four adaptive modes and next-best-question utility policy through the single TurnDecision/ResponsePlan contracts, including zero-question direct responses and flexible/delegated preferences.
- Save score components and factual reasons for “why this?” and recommendation explanations. Response wording cannot manufacture reasons absent from the ranking record.
- Build a ResponsePlan for every operation; generate natural language from that plan and its approved facts. The LLM may paraphrase and guide, but cannot change constraints, facts, results or allowed effects.
- Require structured claim/evidence references for factual generation. Validate numeric values, item identities, mandatory caveats and unsupported claims before rendering. On validation/generation failure, use a concise evidence-only rendering, not a fabricated generic recommendation.
- Search output: 2-3 distinct useful options when available, fit/trade-offs, available condition/seller/shipping facts and a direct justified recommendation. One result is honestly one result.
- Detail output: direct factual answer; comparison: supported winner first; modification: exact changes; action: progress then verified outcome; failure: actual limitation and relevant next step.
- Show only confirmed buying options. Explain auction versus fixed-price, seller condition, variations and known costs when relevant to the user's knowledge/question. Do not give every user a tutorial or end every answer with a question.
- Render text, cards and TTS from the same plan and result order. Store a response-language preference without a separate shopping logic for each language.

Exit gate: every factual clause is evidence-backed in evaluated outputs; recommendation reasons match ranking; questions are answered directly; mandatory uncertainty cannot be overwritten by later templates. Client review confirms progressive need -> guidance -> preference -> discovery -> decision conversations across held-out categories, with no fixed question sequence and no repeated known questions.

### Phase 8 — Product reference resolution and exact displayed identity

Primary files: `UnifiedContextResolver`, `TargetResolver`, selection/detail/comparison routes, dashboard selection handlers.

- Replace duplicate resolvers with one context-aware resolver shared by all turn types.
- Priority uses actual IDs/URLs, explicit batch/index, unique model/title fragment and selected conversational focus. Semantic/fuzzy matching returns candidates/confidence, never an unverified automatic winner.
- Match partial names without requiring full titles, while detecting collisions, negation and references to a different product.
- Resolve ordinals against the shown/spoken batch; explicit “on my screen” references use a linked fresh screen observation. If these orders differ, clarify the intended scope rather than silently swapping them.
- Reject out-of-range/stale targets. A bare “this one” with no clear focus and several products requires clarification.
- Persist selected listing identity without reordering the original display batch. Do not deduplicate different listings merely because they share a title/model.
- For a screen item without a listing ID, resolve a supported link or grounded native item identity before consequential action. Do not manufacture an itemId, URL or coordinates.

Exit gate: unique partial names open the existing listing with zero new keyword search; ambiguity and stale indices cannot dispatch; detail/comparison and mobile selection resolve the same references.

### Phase 9 — Durable mobile command execution

Primary files: gateway/session command handling, mobile executor, reconciliation/verifier, native controls and Android MessageRouter/SafetyPolicy integration.

- Route every mutation, including direct HTTP actions, through the same authorization/confirmation/planning boundary.
- Use a persistent per-device FIFO queue and atomic command claim. Independent devices can run concurrently; effects on the same device cannot race.
- Command lifecycle: CREATED -> AWAITING_CONFIRMATION where required -> QUEUED -> CLAIMED -> DISPATCHED -> ACKNOWLEDGED -> VERIFYING -> VERIFIED/FAILED/UNKNOWN. CANCELED applies only where no unresolved dispatch remains; keep reconciliation state separately.
- Android stores payload hash, original result/status and relevant evidence durably using its local database. Duplicate ID+same payload returns the original outcome; ID+different payload is rejected. In-flight duplicates do not execute twice.
- Bind commands to intent/batch/selection versions and allowed package/action. Reject stale targets; observe and re-plan only within the authorized action.
- Resolve accessibility elements dynamically. Coordinate fallback comes only from a fresh uniquely identified target and current screen bounds; reobserve after transitions. No layout formulas or synthetic cards.
- Verify product identity and screen type after open. Verify cart target/variant/quantity or correlated cart change after add; a generic cart button is insufficient.
- Verify watchlist, offer and checkout transitions with action-specific evidence/blockers. Derive available actions from observed controls and trusted listing capabilities.
- Bind explicit checkout confirmation to item/variant/quantity and known cost context; expire it on material changes. Do not interpret unrelated “yes” as blanket authorization.
- Integrate or retire the unused safety helper so the actual execution path enforces the policy. Keep final purchase commitment separate from merely opening review screens.
- On timeout/reconnect/restart, reconcile durable pending commands before replay. Do not promise exactly-once physical effects when the external app provides no such transaction boundary.
- Make stop/cancel task-scoped across the turn/queue. Stop safe pending work, reconcile dispatched unknown effects, and report the true stopping outcome.

Exit gate: failed duplicates never become success, concurrent duplicate commands cannot both execute, no success comes from ACK alone, reconnect cannot duplicate a cart mutation, and stop prevents new queued effects.

### Phase 10 — Gateway, dashboard, observability and deployability

Primary files: `server.py`, `dashboard.py`, trace/metrics/diagnostic modules, package metadata, Docker/compose and launcher scripts.

- Finalize user/device authorization and scoped dashboard subscriptions. Require explicit device selection when ambiguous instead of broadcasting control.
- Validate all request payloads, quantities, URLs and finite numeric bounds; errors return structured reasons rather than defaulting to first item/default coordinates.
- Use safe DOM rendering, URL validation and safe event binding; check HTTP response status before reporting or updating state.
- Replace “100% verified” with evidence-derived identity/constraint/action statuses. Distinguish no-results from failed observation/extraction.
- Persist final trace events after API/mobile reconciliation, with one turn/intent/query/batch/command lineage. Keep latency and success metrics scoped and honest.
- Redact sensitive values in raw prompts, diagnostics and device observations where stored; set retention/access boundaries. Do not rely solely on matching secret-like JSON keys.
- Repair namespace/package discovery, declare actual runtime dependencies and include schema/config resources. Use configured writable runtime paths rather than a writable installed-package assumption.
- Replace obsolete Docker source inputs/entrypoints, include backend/resources, correct health routes, pass required configuration and persist database state outside ephemeral image layers.
- Verify the same app starts from the source launcher, a clean installed wheel and the supported container. Document PostgreSQL versus SQLite deployment modes.

Exit gate: scoped authenticated UI/API behavior, no untrusted HTML rendering, accurate final telemetry, successful clean wheel/container startup and healthy persistent configuration.

### Phase 11 — Integration, migration completion and release

- Fix the five baseline failures with correct contracts/coverage; do not weaken behavioral assertions to get green tests.
- Run the validation matrix below and inspect evidence for every audit finding.
- Delete production dependencies on retired category/brand registries, routers, mock fallbacks and legacy mutable state. Test-only fixtures stay isolated.
- Execute PostgreSQL and SQLite migration rehearsals on copies, verify restart/resume/rollback and preserve unrelated shopping histories.
- Roll out the new policy behind a controlled feature flag. Shadow evaluation is read-only: it must never duplicate phone actions or cart/checkout effects.
- Canary with explicit monitored sessions; compare actual outcomes, user-facing claims and failure handling. Broaden only after completion criteria pass.
- Rollback uses the latest safe version with mock/unsafe paths still disabled. Do not roll back into fabricated evidence or unsafe checkout behavior.

Exit gate: each finding has evidence of resolution, all required checks pass, migration and recovery are exercised, and remaining limitations are explicitly documented.

## 6. Dependencies and delivery order

```text
0 Containment
  -> 1 Canonical contracts
  -> 2 Storage/session state
  -> 3 Interpretation/patching
  -> 4 Discovery/compilation
  -> 5 API retrieval
  -> 6 Evidence validation
  -> 7 Recommendation/response
  -> 8 Shared reference resolution
  -> 9 Durable device execution
  -> 10 Production integration/deployment
  -> 11 Full verification/release
```

This is a safe integration order, not an instruction to defer all device or security work until late. Phase 0 addresses immediate risks. Reference contracts and command schemas are designed in Phase 1; implementation work may proceed independently after contracts stabilize, but dependent behavior is not enabled before its gates pass. No delivery-time estimate is asserted before implementation/environment constraints are measured.

Each phase is a reviewable change set with: problem, final behavior, changed authorities, migration impact, tests/evidence, feature-flag state and rollback. Avoid a single monolithic rewrite and avoid merging a new authoritative service while old callers still bypass it.

## 7. Requirement and command transaction logic

For each turn:

1. Authenticate and load only the bound user/session/device context.
2. Interpret and validate references against current pending question/display/selection.
3. Produce one TurnDecision and RequirementPatch.
4. In a short transaction, check expected state version, apply the patch, set question/intent lifecycle, update fingerprints/versions, supersede batches if needed and store decision/outbox.
5. Execute authorized reads outside the transaction. Attach outcomes only to their original revision; discard stale results from active presentation while retaining diagnostics.
6. Validate all required facts and produce rankings/response plans.
7. Persist the display batch before offering ordinal/name selection. Cards and speech use the same order.
8. For an authorized action, validate target and confirmation; claim the device queue entry, dispatch once and independently observe the result.
9. Commit final evidence/state/outcome and render the final response from the approved plan.

Do not hold a database transaction while waiting for an LLM, eBay response, phone action or confirmation. Use optimistic revision checks and a transactional outbox to prevent stale work from mutating current context.

## 8. Cache and memory rules

| Data | Authority and refresh policy |
|---|---|
| Intent/requirements | Transactional store; explicit versioned patches only |
| Taxonomy/capabilities | Source-labelled cache keyed by environment/marketplace/tree version/category/locale; refresh on expiry/version change |
| Browse search | Search fingerprint and pagination context; immutable batches, not one mutable catalog list |
| Listing details | Context/ID/fieldgroups keyed; refresh volatile price/availability before consequential action |
| Shipping | Destination/quantity/variant dependent; unknown cost cannot be free |
| Screen elements/coordinates | Bound to a fresh observation and target; no reuse after unverified layout changes |
| Pending confirmation | Exact action/context-bound; invalidated by material changes |
| Long-term preferences | Explicit/provenance-labelled, optional, user-scoped; never override current explicit request |
| Command history | Durable original result/payload hash and reconciliation state; no automatic promotion to verified |

Operational TTLs, lookup limits and confidence thresholds are configuration with measured justification, not product rules. Changing settings cannot manufacture evidence.

## 9. Verification plan

Planning test scenarios does not authorize assuming Android interactions. Before authoring new device-dependent tests, follow the supplied ARTEMIS rules: discover available tools, inspect `adb devices -l`, ask for device choice when ambiguous, explore the app with ARTEMIS and record actual transitions/locators. On ARTEMIS failures use its diagnosis workflow; if unavailable, document the limitation and complete independent non-device work. Do not silently substitute mocked screen tests for live exploration.

### Existing baseline

Current recorded Python baseline: 149 passed, 5 failed. Failures:

- Taxonomy tree-ID/version return-contract mismatch.
- Missing `validate_item_location` method/coverage.
- Camera buying-format query normalization.
- `US Only` location alias compilation.
- Storage rejection reason wording mismatch; the existing candidate rejection itself succeeds.

Repair contracts with stable reason codes; do not preserve an obsolete function signature solely to satisfy a stale test, and do not remove equivalent behavioral coverage.

### Required validation matrix

| Area | Meaningful scenarios and required outcome |
|---|---|
| Routing | Six core types, all additional operations, compound requests, mixed-language input; one decision and no unauthorized effects |
| Patching | Budget/brand/color/condition/negative constraints; absent/false/remove distinguished; all unchanged fields preserved |
| Generalization | Held-out categories, unfamiliar brands, arbitrary valid capacities/scales/years and paraphrases; no new category-specific branch needed |
| Predicate semantics | eq/neq/lt/lte/gt/gte/in/not_in/between, AND/OR, unit conversions and size systems; exact verdicts and reason codes |
| Evidence | Missing condition/seller/returns/shipping, title/aspect contradictions, null/malformed API values; no fabricated confirmation |
| Discovery | Alternative category chosen, mismatched ancestry, partial metadata, unavailable live data, stale cache; truthful provenance and no dropped predicates |
| Transport | Successful empty, warnings, auth expiry, rate limits, timeout, malformed JSON, sandbox/production separation; no synthetic results |
| Pagination | Repeated more requests, changed filters, stale cursor, duplicate listing IDs; preserve scope and avoid repeats |
| Details | Any supported requested field, selected/name/index targets, cache hit/miss/stale; direct answer or explicit unknown, no search/navigation side effect |
| Comparison | First-and-third, named products, faster/battery/cheaper-total, missing shipping/currencies; correct targets and supported recommendation |
| Recommendations | Needs/price/condition trade-offs, why-this, dislike/cheaper/better; actual ranking reasons and at most one necessary clarification |
| Advisory modes | Broad/guided/specific/recommendation entry points and mid-conversation mode switches; adapt without restarting or forcing the same sequence |
| Next question | Already answered, flexible budget, delegated choice, opt-out and low-benefit missing fields; zero/one useful question, no disguised multi-field questionnaire |
| Guidance evidence | Product-family suitability and technical advice separated from taxonomy and seller facts; advisory specs never silently become hard filters |
| Reference resolution | Half title/model, colliding names, this-one without focus, invalid ordinal, stale batch, screen/spoken ordering differences; no guessed selection |
| Persistence | Restart, reconnect, concurrent revision conflicts, suspended/resumed/closed intents, PostgreSQL/SQLite parity; correct scoped restoration |
| Command lifecycle | Duplicate success/failure/in-flight, payload mismatch, ACK timeout, crash before/after action, reconnect; original result/reconciliation, no blind replay |
| Device verification | Exact listing open, variant/quantity, cart delta, sign-in/blockers, watchlist/offer/checkout, stale coordinates; truthful final states |
| Cancellation | Stop queued turn, stop during reads, stop after unknown dispatch; no continued queued mutation or invented rollback |
| Isolation/access | Two users/devices, unauthorized requests, arbitrary URLs, dashboard subscriptions; no state/action/evidence crossover |
| Rendering | Untrusted listing HTML, malformed URLs, API errors, observation failure; safe text and accurate statuses |
| Packaging/deploy | Clean wheel imports/resources, container build/start/health, persistent DB/config; source checkout is not a hidden dependency |

Property-based/metamorphic tests should cover preservation of unchanged requirements, operator boundaries, equivalent units, forbidden synthetic identities and consistent reference order. Semantic behavior needs held-out examples and evidence review, not only tests mirroring the implementation. Device waits are explicit state predicates with bounded deadlines derived from verified exploration, not arbitrary sleeps.

### Required end-to-end conversation journeys

1. Affordable brand-specific product -> filtered results -> partial title -> exact open -> supported actions -> verified cart addition.
2. Broad unfamiliar category -> immediate useful search -> comparison -> direct evidence-based recommendation.
3. New product -> suspend old intent -> answer follow-up -> resume old intent with requirements/batch intact -> close only that intent.
4. Change one requirement -> new query version -> reject stale selection -> open current result.
5. Same model in another color -> choose existing variation or same-model alternative discovery, preserving model identity.
6. Cheaper seller -> same product identity, seller/condition/shipping distinctions, no unrelated cheap substitute.
7. API failure -> truthful limitation with previous valid context; phone observation failure is not zero results.
8. Device reconnect after uncertain cart action -> reconcile before retry; no duplicate addition.
9. Checkout request -> explicit context-bound confirmation -> verified review transition; final order outcome remains separately evidenced/authorized.
10. New shopper asks what condition/auction means -> concise relevant guidance, then resume the same shopping context.
11. Broad laptop request -> one use-case question -> office-work answer -> useful grounded family/spec guidance -> user chooses a family/configuration and asks for the best -> actual inventory recommendation without a redundant budget gate.
12. Repeat the same advisory policy with a camera, footwear, headphones, furniture and a held-out category: relevant decision dimensions change dynamically; no production category script is added.
13. Mid-guidance “just show me options” -> immediate discovery using known requirements; later “help me understand the differences” -> relevant explanation without resetting the search.
14. Exact model in the opening message -> direct discovery; educational questions answered if later requested, rather than mandatory beginner onboarding.

## 10. Audit-to-delivery coverage

Every finding has a primary phase and must be marked resolved only with code change plus appropriate verification evidence. Supporting phases can touch the same code; the table assigns the main acceptance owner.

| Finding | Primary phase | Required resolution evidence |
|---|---|---|
| A01 | 1 | Single decision/effect authority; competing routers retired |
| A02 | 3 | Held-out product identities and same-family refinements |
| A03 | 3 | Typed pending-slot binding and consumption |
| A04 | 3 | Adaptive broad guidance/direct search; no rigid, repeated or unnecessary interview |
| A05 | 3 | Dedicated conversation operations; integrated journeys in Phase 11 |
| A06 | 2 | Patch preservation, false/remove semantics and immutable nested state |
| A07 | 3 | Shared normalization across extraction paths |
| A08 | 3 | Numeric field attribution and arbitrary valid values |
| A09 | 3 | Condition/exclusion/certification semantics preserved |
| A10 | 3 | Canonical keyword regeneration and same-model identity |
| A11 | 4 | Parser candidate separated from explicit/validated category |
| A12 | 4 | Per-fact provenance; no offline-to-live promotion |
| A13 | 4 | Generic typed matching with no literal example substitutions |
| A14 | 4 | Selected category and its own ancestor path |
| A15 | 4 | Qualifier/system-aware aspect resolution |
| A16 | 4 | Generic operator handling and retained local predicates |
| A17 | 6 | End-to-end requirement ledger; no dropped hard requirements |
| A18 | 4 | No unrequested minimum price or obsolete-value exclusions |
| A19 | 0 | No production synthetic listing/detail fallbacks; unified client in Phase 5 |
| A20 | 5 | Environment/context-keyed caches and volatile refresh |
| A21 | 5 | Explicit destination/currency context and unknown totals |
| A22 | 5 | Cursor/seen-ID pagination and immutable batches |
| A23 | 6 | Exact typed predicate semantics |
| A24 | 6 | Missing condition/seller facts remain unknown |
| A25 | 6 | Correct OR/AND and all alternatives |
| A26 | 6 | Full enrichment and rejected/unconfirmed reclassification |
| A27 | 7 | Direct field-specific detail answers backed by evidence |
| A28 | 7 | Correct comparison targets/dimensions/known total cost |
| A29 | 7 | One preference-aware ranking and saved reasons |
| A30 | 0 | Artificial defaults removed; evidence-only ranking/response in Phase 7 |
| A31 | 7 | One ResponsePlan; mandatory caveats cannot be overwritten |
| A32 | 7 | Capability-aware actions and contextual beginner guidance |
| A33 | 2 | Real PostgreSQL/local SQLite adapters; truthful optional memory |
| A34 | 2 | Atomic version/fingerprint updates and complete state preservation |
| A35 | 8 | Immutable ordered batch and exact listing identity; storage in Phase 2 |
| A36 | 2 | Stable session reconnect/resume; command recovery in Phase 9 |
| A37 | 2 | Tenant/session/device-scoped state and selected-device dispatch |
| A38 | 9 | Shared per-device queue across every mutation entry point |
| A39 | 9 | Fresh product/postcondition verification before completion claim |
| A40 | 8 | No synthetic ordinal targets or guessed coordinates |
| A41 | 9 | Context-bound pre-dispatch confirmation on every route |
| A42 | 9 | Target-specific cart/variant/quantity verification |
| A43 | 9 | Durable original duplicate outcome; containment in Phase 0 |
| A44 | 9 | Atomic command claim and serial per-device execution |
| A45 | 9 | Full-turn cancellation with unknown-effect reconciliation |
| A46 | 0 | Authenticated/authorized control and observation; finalized in Phase 10 |
| A47 | 0 | Safe dashboard text/URL/event rendering |
| A48 | 10 | Evidence-derived badges and checked HTTP errors |
| A49 | 10 | Clean wheel import/resource/dependency verification |
| A50 | 10 | Current-source container, correct health/config/persistence |
| Audit observability/privacy gaps | 10 | Final scoped outcome traces, raw-text redaction and retention |
| Five baseline failures / missing integration proof | 11 | Contract repairs plus required non-device/live-device evidence |

## 11. Removal checklist

Remove or make non-authoritative in production, with caller migration verified:

- Product-category and brand keyword lists that decide supported conversation behavior.
- Product-specific category overrides, scale/year literals and hidden minimum prices.
- Manufactured shopper persona defaults and unrequested condition/specification injection.
- Production mock listing/detail/group/cart success fallbacks; exported legacy helpers cannot bypass policy.
- Parallel Browse clients with different failure semantics, hardcoded environment URLs and unlimited unscoped caches.
- Duplicate classifiers/mergers/resolvers and post-classification new-search overrides.
- Legacy validators that ignore operator/Boolean semantics and fabricated seller/default facts.
- Mutable mixed API/screen catalogs used as displayed-result authority.
- Success claims from dispatch, generic cart labels or absence of exceptions.
- Synthetic ordinal cards, screen-layout coordinate formulas and invalid-index-to-first fallbacks.
- Direct action routes bypassing authentication, selected device, confirmation, queue or verifier.
- Process-global conversation/catalog/cart state and all-user dashboard broadcasts.
- Template branches that invent product facts, omit required caveats or always suggest the same buying choices.
- Obsolete Docker/package/resource assumptions and tests that certify only exported helper structures.

Do not replace these with equally product-specific rules in an LLM system prompt. Preserve standard schemas, discovered evidence and verified native UI support where useful.

## 12. Completion criteria

The implementation is complete only when:

- All A01-A50 and additional audit gaps have a recorded disposition, code location and verification evidence; unresolved blockers remain explicitly open.
- Every request uses the same canonical decision/state/evidence contracts; no legacy route bypasses them.
- Existing relevant tests and the new matrix pass with meaningful assertions; required ARTEMIS/live-device exploration and verification are documented.
- Held-out categories and paraphrases use shared logic without adding product-specific branches; unsupported/unknown requests are handled honestly.
- Evaluated responses contain no unsupported factual claims or invented actions, and required uncertainty is preserved.
- Same-batch partial-name/ordinal selection, modifications, more-results, resume/close and same-model seller/color journeys work end to end.
- The client-facing advisory contract in sections 1.1-1.4 passes review: progressive broad discovery, grounded category-aware guidance, specific-query fast paths, zero/one useful question and no repeated answered/delegated/flexible preferences.
- Authentication, multi-user/device isolation, restart, cancellation, uncertain-action reconciliation and duplicate handling pass.
- PostgreSQL and local SQLite behavior, clean wheel installation and supported container startup are exercised.
- Final documentation accurately states supported capabilities and limitations. Passing a sampled evaluation is not a promise of zero future bugs or universal seller-data availability.

This plan authorizes no production deployment or account purchase by itself. It describes implementation and validation work; actual device/account actions remain governed by the user's task authorization and the specified confirmation policy.
