# eBay Shopping Assistant: repository audit and corrective logic

Date: 2026-11-05. Scope: the current working tree, including Python gateway, intent parsing, API discovery/compilation, validation/ranking, persistence, dashboard, Android command router, packaging and existing tests. Application implementation was not edited for this audit.

This is an evidence-backed inventory, not proof that every possible defect has been found. No live eBay account, Android action, Android build, container build or clean wheel installation was exercised in this turn. Source-confirmed findings describe reachable or exposed code paths; helper/exported/legacy paths are distinguished where relevant. Earlier local conversation probes are included, along with new probes and the full existing Python test suite.

Priority: P0 = incorrect facts/actions or access-control boundary; P1 = core shopping correctness; P2 = deployment, observability or robustness. These are remediation priorities, not external severity scores.

## What the seven stages should mean

1. Prompt ingest: bind the authenticated user, stable session, selected device, active intent and pending question; decide the turn operation once.
2. Constraint parser: extract product identity, explicitly changed requirements, operators/units, use case and preferences. Apply a typed patch to existing state. Normalize without losing identity or inventing constraints.
3. Aspect compiler/discovery: obtain marketplace category tree, candidate categories, category aspects, observed refinements and capabilities; compile supported requirements with traceable provenance. Category metadata is not listing evidence.
4. Browse API: execute the compiled search and obtain actual listing summaries; fetch selected/missing item facts as needed. Distinguish failure, partial data and successful empty results.
5. Local validator: evaluate every explicit requirement using its operator and evidence. Produce MATCH, CONTRADICTION or UNKNOWN per requirement. Never turn missing data into confirmation.
6. Decision ranker and response policy: rank by the user's needs, price/known shipping, condition preferences and evidence; select 2-3 useful options, explain real trade-offs and answer the specific question.
7. Mobile execution: execute only a requested, validated action against the current result snapshot, wait for acknowledgement, independently verify the postcondition, then report the outcome.

These are logical stages, not a requirement to run every stage on every turn. Detail, comparison, resume and selection should normally reuse valid state instead of performing fresh discovery. Persist state and evidence at meaningful transitions across all stages.

Official references: [Taxonomy](https://developer.ebay.com/develop/api/sell/taxonomy_api) describes category/aspect discovery; [Browse](https://developer.ebay.com/develop/api/buy/browse_api) distinguishes listing search from item details. Neither justifies treating all possible seller facts as present after metadata discovery.

## Stage 1: conversation routing and state

### A01 — P0: competing turn routers

Evidence: `artemis/gateway/turn_classifier.py:242`, `artemis/gateway/pipeline.py:467`, `artemis/memory/multi_turn_merger.py:1618`. The classifier, fast action plan and new-search heuristics independently decide behavior. Local probe: “Which laptop is faster?” becomes FOLLOWUP_ANSWER with SEARCH and new-search=true. A RAM question about the second laptop yields SELECT_ITEM/SELECT_VARIANT in the action plan.

Correct logic: emit one validated decision containing operation, intent, targets, changed fields, required evidence and allowed effects. Executors must not reinterpret that operation. Read-only questions cannot silently become device mutations.

### A02 — P1: category and intent recognition depends on finite product lists

Evidence: `artemis/gateway/turn_classifier.py:20`, `artemis/memory/multi_turn_merger.py` COMMON_PRODUCT_NOUNS/KNOWN_ENTITIES. “I also need a sewing machine” under a laptop intent was classified as a follow-up. Laptop and gaming-laptop labels can also create a topic shift for the same broad product family.

Correct logic: resolve product identity and topic relationship semantically, validate category candidates against marketplace taxonomy, and distinguish a refinement from a genuinely new shopping intent. Lists may assist interpretation, not define supported products.

### A03 — P1: pending-slot matching is not slot-specific

Evidence: `artemis/gateway/turn_classifier.py:214`; `slot_matched` has no application consumer in the inspected pipeline. A pending Color question accepted “Programming and university projects” as a matched answer.

Correct logic: bind a response to question ID, slot type and intent. Validate the answer against that slot, preserve other constraints, clear the answered question and search only when discovery requirements change.

### A04 — P1: clear broad requests are routed into interviews

Evidence: `artemis/ai/category_interviewer.py:400`, `artemis/gateway/pipeline.py:590`. Probes returned brand/budget or GPU questions for university/gaming laptops and an over-ear question for Sony wireless headphones. The interview return contains no product results.

Correct logic: search when product identity is sufficient; treat optional preferences as optional. Ask one focused question only for ambiguity that prevents useful results. Do not automatically impose use-case recommendations as hard constraints.

### A05 — P1: conversational operations are incomplete

Evidence: classifier and pipeline branches. “Show me more” and “Forget the laptop search” tested as fresh-search candidates. No complete dedicated close-intent, paginated more-results, dissatisfaction, same-model seller-alternative and recommendation lifecycle was found.

Correct logic: add explicit operations for MORE_RESULTS, CLOSE_INTENT, RESUME_INTENT, RECOMMEND, EXPLAIN_RANKING, REFINE_PREFERENCE and FIND_ALTERNATIVE_SELLERS. Preserve model identity for “same one”; use seen listing IDs for pagination.

## Stage 2: parsing, normalization and requirement updates

### A06 — P1: unrelated follow-ups erase existing filters

Evidence: `artemis/memory/multi_turn_merger.py:1178`, parser fallback defaults. Reproduced: merging “under $500” into returns-accepted=true changes it to false and clears delivery_options. The merger copies every non-null toggle, including defaults representing unmentioned fields. Its shallow copy also shares nested aspect dictionaries.

Correct logic: use a typed patch with UNCHANGED, SET and REMOVE. Only explicitly mentioned changes update state. Deep-copy/version nested state; represent removals separately from missing values and false.

### A07 — P1: normalization differs between LLM/fallback and later sanitizers

Evidence: `artemis/ai/constraint_parser.py:90,908`, `backend/filters/declarative_engine.py:276`. Reproduced fallback query: “I want to buy a Hp laptop that are cheaper” -> “Hp Laptop That Are”. Existing camera query normalization test fails.

Correct logic: one normalization contract after every extraction path. Preserve core product/model descriptors and ensure each removed requirement survives in a structured field or deliberate keyword clause. Record original input separately.

### A08 — P1: number extraction confuses attributes

Evidence: `artemis/ai/constraint_parser.py` RAM/storage fallback rules. Reproduced “a phone with 64GB storage” produces both RAM Size=64 GB and Storage Capacity=64 GB.

Correct logic: associate numbers with semantic fields, units and source spans. Unqualified capacities require context or uncertainty, not simultaneous RAM/storage assertions. Support arbitrary valid values rather than enumerated capacities.

### A09 — P1: condition semantics are changed

Evidence: `backend/filters/runtime_policy.py:92`, `backend/filters/search_resolver.py:421`, parser condition rules. Reproduced “excellent condition” -> Excellent - Refurbished; “no refurbished laptops” -> New/Open Box. Like-new/mint can map to Open Box or refurbished.

Correct logic: cosmetic grade, refurbishment, certification and exclusion are distinct requirements. Preserve exactly requested meaning; use category-supported values without upgrading or silently narrowing it.

### A10 — P1: old brand/model keywords can conflict with changed filters

Evidence: `artemis/memory/multi_turn_merger.py:1178`, entity-based query preservation and variant routes. The query string and aspect constraints are separate mutable representations; a modified Brand does not inherently remove the previous brand token. “Find the same one in black” routes as a variant without a complete same-model discovery decision.

Correct logic: regenerate search keywords from canonical product identity plus retained model descriptors after each patch. Decide whether color is an available variation or requires a same-model alternative listing search.

## Stage 3: metadata discovery and compilation

### A11 — P1: parser guesses are promoted to explicit categories

Evidence: `artemis/gateway/pipeline.py:2355`, `backend/filters/search_resolver.py:128`. The pipeline copies an existing parsed category into explicit_category_id; discovery then treats it as explicitly chosen instead of selecting from live suggestions.

Correct logic: keep user-selected category, parser candidate and validated resolved category separate. Only a user/application-authorized category selection is explicit. Validate inferred categories against query, hierarchy and marketplace.

### A12 — P0: offline metadata can be labelled LIVE

Evidence: `backend/filters/search_resolver.py:134,325,365,465`. When live discovery has no category, offline category/aspect data can be inserted, while downstream results use LIVE_EBAY / LIVE_TAXONOMY_OR_BROWSE. Condition fallback IDs can similarly acquire live-condition provenance.

Correct logic: provenance must follow each fact. Offline examples cannot become live capability evidence. Mark degraded discovery explicitly; search without unsupported filters if appropriate, with local validation and honest limitations.

### A13 — P1: value matching contains product/example-specific substitutions

Evidence: `backend/filters/search_resolver.py:231-270`. The scale branch accepts literal 1:64/1/64 even for another requested scale. Power/diameter matching uses numeric substring containment, then takes the first match. Year/time-period fallback privileges 2020/“now”.

Correct logic: generic typed value parsers, exact units, explicit equivalence rules and operator evaluation. Ambiguity must remain ambiguity; never choose the first candidate merely because a substring matches.

### A14 — P1: category selection and category ancestry can disagree

Evidence: `backend/ebay/live_discovery.py:105-135`. Specialized guards can choose a suggestion other than index zero, but ancestors still come from categorySuggestions[0].

Correct logic: retain the selected suggestion object, including its ancestors/source/rank. Assess ambiguity across candidate categories instead of relying on special laptop/microwave/bike exceptions.

### A15 — P1: aspect systems and dimensions are collapsed

Evidence: `backend/filters/search_resolver.py:12,38`, `backend/filters/runtime_policy.py:30`. US/EU/UK sizes map into a shared size concept and can match multiple size aspects. Several categories rename generic storage, size or resolution fields using fixed IDs.

Correct logic: preserve measurement system and qualifier in the requirement, then bind to one discovered aspect. Do not equate SSD/HDD, shoe systems, still-image resolution and video resolution without evidence.

### A16 — P1: exclusion and numeric operators do not have complete generic handling

Evidence: `backend/filters/search_resolver.py:171-310,408`. Aspect resolution implements eq/in and selected unit-bearing ranges; neq/not_in and other unresolved requirements do not receive equivalent enforcement. Supported range enumeration requires the same unit string.

Correct logic: implement typed predicates for every supported operator, safe unit conversion and explicit unsupported states. Retain unresolved hard constraints for local checking or clarification, rather than weakening the request.

### A17 — P1: discovery completion is not end-to-end verification

Evidence: `backend/filters/search_resolver.py:365-405`, `artemis/ebay/client.py:73-88`, `artemis/gateway/pipeline.py:2394`. Resolution reports and original legacy constraints are used differently by compilation, validation and response. In particular, an unresolved requested condition can leave resolved condition_ids empty before validation.

Correct logic: carry an immutable per-requirement ledger through requested, resolved, compiled, API-observed, item-verified and UI-verified states. Missing capability resolution is not permission to drop a hard requirement or call all returned items verified.

### A18 — P1: hidden minimum prices change cheap searches

Evidence: `artemis/ebay/aspect_compiler.py:272`, `artemis/ai/relevance_validator.py` min_price entries. Cheap/ascending searches inject category-specific minimums or a generic floor even if the user never requested one.

Correct logic: identify accessories, parts and unrelated results from listing/category evidence. Price heuristics may affect ranking with explanation, but must not silently exclude valid inexpensive products, collectibles or intentionally requested parts.

## Stage 4: Browse transport and item data

### A19 — P0: a second API client fabricates fallback products and details

Evidence: `backend/ebay/browse_client.py:80-105,140-217`. Failure/empty search returns generated products; failed get_item returns fixed ASUS/16GB/1TB/RTX4070 details and a made-up seller/returns policy. Detail-query and unknown-item validation paths call this client. By contrast `artemis/ebay/client.py` search correctly returns an error without mock listings.

Correct logic: one production transport with typed success/failure/empty outcomes. Mock providers must be explicitly isolated to tests/demo mode and labelled all the way to the UI. Never use synthetic details as validation evidence.

### A20 — P1: environment/context and detail caches are inconsistent

Evidence: `artemis/ebay/client.py:112-177`, `backend/ebay/browse_client.py:27,140`. Search supports configured sandbox while detail/group URLs are hardcoded production in these paths. Detail caches have no TTL and key only by item ID, ignoring environment/marketplace/locale/fieldgroups.

Correct logic: one request context for all endpoints, context-keyed expiring caches, and fresh price/availability/selected variation checks before cart/checkout actions.

### A21 — P1: shipping destination and currency are assumed

Evidence: `artemis/ebay/client.py:45`, `backend/ebay/browse_client.py:56`, `artemis/ebay/ranker.py`, `conversational_advisor.py` dollar formatting. Requests use a fixed US/94043 contextual location and multiple response paths format every price as dollars.

Correct logic: separate marketplace, buyer destination, seller location and currency. Use known destination-specific shipping and explicit currency amounts. Unknown shipping/total remains unknown; never compare different currencies as plain numbers.

### A22 — P1: production search does not expose a complete pagination contract

Evidence: `artemis/ebay/aspect_compiler.py:375`, `artemis/ebay/client.py:86-108`, classifier more-results behavior. Main compilation sets a limit but does not forward an offset; main result drops API total/next metadata.

Correct logic: persist cursor/offset, query version, seen IDs and batch order. “More” retrieves the next valid batch under the same intent without repeating products or resetting requirements.

## Stage 5: validation and factual answers

### A23 — P0: validator does not evaluate the full canonical predicate

Evidence: `artemis/ebay/validator.py:179,306`. Validation reads legacy aspects, not the complete requested requirement/operator structure. RAM equality behaves like minimum; storage permits an implicit 7% downgrade. Reproduced 32 GB against 16 GB -> PASS; 960 GB against 1 TB -> PASS.

Correct logic: evaluate eq/gte/lte/between/neq/in/not_in as requested. Make any domain tolerance explicit and defensible. A candidate can be a labelled alternative without being falsely called an exact match.

### A24 — P0: missing condition/seller information can pass as verified

Evidence: `artemis/ebay/validator.py:375-400`. Missing conditionId does not mark a requested condition unknown. Missing seller statistics default to 100%/100. Reproduced missing condition with New requested -> overall pass.

Correct logic: unknown required facts produce UNKNOWN and optionally trigger detail lookup. Seller-risk preferences are separate from verified product requirements; never manufacture feedback.

### A25 — P1: alternative values and combined requirements are mis-evaluated

Evidence: `artemis/ebay/validator.py:455`. Only the first aspect value is checked. Certification handling treats an intersection as sufficient without knowing whether the user requested AND or OR. Generic “capacity” logic spans unrelated product fields.

Correct logic: retain Boolean structure and field type. OR alternatives accept any allowed value; AND requirements must all pass. Certification, dimensions and capacities need typed evidence, not shared substring rules.

### A26 — P1: detail enrichment can misclassify evidence after lookup

Evidence: `artemis/ebay/validator.py:556`. Lookup only merges localizedAspects; missing shipping/condition/seller evidence is not fully merged. A detail-confirmed contradiction is appended to remaining_unconfirmed rather than a rejected bucket.

Correct logic: merge source-labelled detail facts for all requested fields, reclassify into verified/unconfirmed/rejected, and preserve distinct rejection reasons. Use an explicit lookup budget with useful candidate prioritization.

### A27 — P0: detail answers invent facts or miss general questions

Evidence: `artemis/ai/conversational_advisor.py:1384`, pipeline detail target routing at `:545`. Reproduced storage 256GB reported as RAM; missing return terms answered as 30-day returns; missing condition answered Pre-owned. 4K/waterproof questions are not universally routed/answered. Target handling is limited to first/second/third or selected/first fallback.

Correct logic: shared product-reference resolution, cache-or-fetch policy and field-specific evidence extraction. Answer the actual requested attribute, state unknowns directly and do not launch a fresh search for a detail question.

## Stage 6: ranking, response policy and guidance

### A28 — P1: comparisons ignore requested products and dimension

Evidence: `artemis/ai/conversational_advisor.py:1330`. Always compares items[:2], irrespective of “first and third” or requested use case. It does not fetch missing comparison evidence. Reproduced cheaper answer ignores shipping.

Correct logic: resolve requested targets, obtain necessary facts, compare only relevant dimensions and recommend directly when justified. State an evidence limitation when a winner cannot be established.

### A29 — P1: ranking is not a use-case-aware consultant

Evidence: `artemis/ebay/ranker.py:15`, advisor deal selection `:790-900`. Main score uses price/seller/condition/shipping rather than the user's explicit use case/performance needs. With no max price, the proportional price score is effectively equal across ordinary nonzero prices. Advisor then chooses cheaper/trust alternatives separately.

Correct logic: enforce hard constraints first, then use one consistent ranking with explicit user preferences, known total cost, evidence quality and relevant attributes. Preserve the exact reasons for later “Why this?” answers. Expensive is not evidence of better quality.

### A30 — P0: defaults contaminate recommendations and detail introductions

Evidence: `artemis/ai/conversational_advisor.py:843,1101,1246`; `artemis/ebay/ranker.py:29,51`. Unknown condition becomes Verified, seller may become 99%/top-rated, missing shipping earns free-shipping-like ranking credit, and detail introductions assume tracked shipping/returns.

Correct logic: maintain nullable fields and fact provenance. Rank missing evidence transparently; render only supported claims and label estimates as estimates. Verification status is separate from item condition.

### A31 — P1: responses come from multiple templates rather than one policy

Evidence: `artemis/gateway/pipeline.py:2422-2720`, `artemis/ai/conversational_advisor.py:920,1184,1208`. Several branches write/overwrite speech, including after mobile warnings. The async builder delegates to deterministic templates. This can replace a useful caveat with generic discovery text.

Correct logic: construct a single response plan after execution results are known. Render a natural response for that operation with mandatory caveats and verified evidence. Search results need 2-3 distinct options, actual fit/trade-offs, available seller/condition/shipping facts and a justified recommendation.

### A32 — P1: buying choices and beginner guidance are not capability-aware

Evidence: `artemis/ai/conversational_advisor.py:1300-1325`. Buy Now, Cart, Watchlist and Make Offer are suggested for every item regardless of actual controls/buying formats. Title cleanup can hide invalid extraction behind “Item”.

Correct logic: after verified product opening, offer only observed/supported actions and explain relevant auction/variation/returns constraints in simple language. Adapt explanation depth to the user's question and prior knowledge; avoid a compulsory question after every answer.

## Persistence and session integrity

### A33 — P1: storage implementation does not match multi-store claims

Evidence: `artemis/memory/database.py:21`, `backend/filters/registry_store.py:47,67`, `artemis/memory/supermemory.py:7`. Both shown stores use sqlite3; SuperMemory is a local persona wrapper, not a demonstrated external Supermemory integration. The default persona includes shoe size 10.5, which can become a filter.

Correct logic: choose an authoritative transactional store. Add a real configured PostgreSQL adapter if required; SQLite may be a supported local mode. Optional long-term preference retrieval must never invent user preferences or replace current listing evidence. Multiple databases are not intrinsically required for universality.

### A34 — P1: intent/query versions and canonical state are not persisted coherently

Evidence: `artemis/memory/database.py:373,527`, `artemis/gateway/pipeline.py:2350,2394,2750`. Atomic update/invalidation helpers have no production callers in the inspected code. Initial parsed constraints can replace state without carrying intent_id/category metadata. The database intent is not consistently updated with current requirements/use case/pending question.

Correct logic: persist one atomic intent transition with revision, search fingerprint, query version and changed fields. Never replace the conversation object with a parser dictionary. Only search-defining changes invalidate result caches.

### A35 — P0: cached catalog is not the exact displayed snapshot

Evidence: `artemis/gateway/pipeline.py:2394,2515,2559`, `artemis/memory/database.py:345-390`, `artemis/gateway/session.py:661`. API candidates are saved before screen reconciliation; one visible item can be mixed with API candidates; positions/candidates may differ. UI items commonly have no itemId and are skipped by cache persistence. Upserts retain prior active rows; restore can omit query_version.

Correct logic: persist an immutable ordered display batch separately from the larger catalog. Include item/legacy/group IDs, URL, model, positions, screen revision, query version, observed facts and expiration. Save unresolved screen identity explicitly and resolve it before consequential actions.

### A36 — P1: reconnect/resume lifecycle is not wired end to end

Evidence: `artemis/gateway/session.py:26,199`, `artemis/memory/database.py:318,458`. Every connection creates a new session_id, then tries restoring that new ID. Binding/disconnection and interrupted-command recovery helpers have no callers. Resume restores only selected state fields and uses category substring matching.

Correct logic: authenticate a stable session independently of connection ID; restore intent, requirements, exact displayed batch and selection. Reconcile pending commands and current screen before continuing. Resume by stable intent identity or unambiguous contextual match.

### A37 — P0: global state and all-device dispatch break isolation

Evidence: `artemis/gateway/pipeline.py:310-323`, `artemis/gateway/server.py:166-218`, `artemis/memory/database.py:176`. State can fall back to the globally latest session. Web requests commonly dispatch to every active phone; dashboards receive global broadcasts.

Correct logic: scope state, results, events and actions by authenticated user/session/device. Require an unambiguous selected device. A user on one device must not inherit another shopper's intent or control unrelated phones.

## Stage 7: mobile execution and command lifecycle

### A38 — P1: locking is global for turns and inconsistent for direct actions

Evidence: `artemis/gateway/pipeline.py:2771`, direct action REST handlers. One global turn lock serializes independent devices, while direct device endpoints bypass the conversational lock and can interleave actions.

Correct logic: one FIFO execution queue per device, with per-intent state version checks. Independent devices may proceed concurrently; all mutation routes use the same execution boundary.

### A39 — P0: product open is claimed before postcondition verification

Evidence: `artemis/gateway/pipeline.py:1389-1500`, `artemis/gateway/session.py:2287,3415`. Selection sets open-state and speaks “I've opened” before verifying the actual product screen. Safe-command helper has no callers; non-cart/buy commands can be VERIFIED merely because no exception occurred.

Correct logic: requested -> dispatched -> acknowledged -> observed -> verified/failed/unknown. Match the selected listing identity and screen type. Update selected/open flags and report completion only after successful verification.

### A40 — P0: resolver fabricates selections and uses unverified coordinates

Evidence: `artemis/memory/multi_turn_merger.py:1455-1490`, `artemis/gateway/pipeline.py:1460`, `artemis/gateway/server.py:239`. Reproduced “open the tenth one” -> synthetic Option #10 with calculated coordinates. “This one” may default to the first item; direct invalid indices can also fall back to the first item.

Correct logic: resolve only actual members of the current display batch. Validate index, identity and frame freshness. Use uniquely matched partial names; ask one question for ambiguity. Coordinate fallback must be grounded in a fresh matching accessibility element.

### A41 — P0: checkout confirmation is not a consistent pre-dispatch gate

Evidence: `artemis/gateway/pipeline.py:2052-2225`, `artemis/gateway/server.py:315`, Android `safety/SafetyPolicy.java`. The pipeline can tap Buy It Now before the later confirmation-required message. Direct endpoints bypass that policy. SafetyPolicy has no callers found outside its definition.

Correct logic: represent pending high-risk action with exact item/variant/quantity/cost context and require explicit confirmation before the specified checkout transition. Revalidate if context changes; keep final order submission separately authorized. All entry points enforce the same policy.

### A42 — P0: cart success evidence is too broad

Evidence: `backend/actions/postcondition_verifier.py:50`, `artemis/gateway/session.py:3494`. General “view cart”, “go to cart” or checkout text can count as success without proving that the selected listing/variant/quantity was added. A pre-existing cart can satisfy these terms.

Correct logic: verify action-specific change and target identity using correlated fresh observations, quantity/cart delta or exact cart contents. Detect blockers before generic positive navigation labels. ACK alone is not a cart update.

### A43 — P0: Android deduplication converts previous failures into success

Evidence: Android `network/MessageRouter.java:158-170,610-616`. IDs are recorded after failed as well as successful actions. A duplicate ID returns success=true without replaying the original outcome. The ledger is memory-only and bounded to 256 IDs.

Correct logic: store command ID, immutable payload hash, original status/outcome and evidence durably for meaningful mutations. Return the original outcome on duplicate; interrupted/unknown actions require reconciliation, not blind retry or fabricated success.

### A44 — P1: Android action deduplication and execution are not atomic

Evidence: Android `network/MessageRouter.java:40,158,610`. Four executor threads can independently check an unseen ID and execute it before either records completion. Screen-version checks do not form an atomic device action queue.

Correct logic: atomically claim commands in one per-device mutation queue, with separate in-flight/completed states. Observations may be concurrent only where consistency is preserved; snapshot revision is not itself proof of an unchanged UI.

### A45 — P1: stop handling does not stop the full active shopping task

Evidence: `artemis/gateway/server.py:620-650`, `artemis/gateway/session.py:2305`. stop_task stops filter discovery and clears flags, but tracked general prompt execution is not canceled by this branch. It announces a stopped/ready state while other work can continue.

Correct logic: cancellation token/task ownership across the turn and device queue; stop pending safe work, reconcile already dispatched mutations, and report stopped only when the task has actually stopped. Do not cancel an unknown financial action and assume it never happened.

## Gateway, dashboard and deployment

### A46 — P0: HTTP/dashboard access is not protected like phone WebSocket access

Evidence: `artemis/gateway/server.py:32,118,166,315,500,542`, `artemis/core/config.py:17`. Phone WebSocket checks a token; inspected HTTP mutation/observation endpoints and dashboard socket do not use a comparable auth dependency. Connection-info returns the gateway token; CORS is unrestricted; default bind is all interfaces. Open-item URLs are not constrained to current listing membership.

Correct logic: authenticate all control/observation channels, authorize user/session/device and constrain listing URLs/actions. Use restricted origins and secure transport for remote use; explicitly scoped local pairing must not become unrestricted credential disclosure. Do not log submitted invalid tokens.

### A47 — P0: listing fields are inserted as unescaped dashboard HTML

Evidence: `artemis/gateway/dashboard.py:1798-1825`. renderScreenItems interpolates title, condition, shipping and rating into innerHTML without the existing escapeHtml helper. This is an injection sink; no exploitation was attempted.

Correct logic: construct DOM nodes with textContent or context-appropriate escaping, validate URLs and avoid inline event construction from listing data. Treat API and device text as untrusted display content.

### A48 — P1: dashboard badges overstate certainty

Evidence: `artemis/gateway/dashboard.py:1770-1794`. A nonempty phone-items list gets “100% Phone Screen Verified”; an empty list becomes “0 Matches ... Relax Filters” even if extraction/observation failed. Direct fetch handlers frequently do not check resp.ok.

Correct logic: display separate observation, identity, constraint and action statuses. UNKNOWN observation is not zero results. Show server failures and preserve the previous valid batch instead of implying success.

### A49 — P2: wheel/package and dependency declarations are incomplete

Evidence: `setup.py:7`, `pyproject.toml:8`, `backend/filters/registry_store.py:19`. find_packages() probe omits artemis.gateway, artemis.ai, artemis.ebay, artemis.memory and artemis.core. jsonschema is imported but absent from declared runtime dependencies. Config/schema files used by runtime paths are not explicitly declared as packaged resources.

Correct logic: restore package markers or use deliberate namespace discovery; declare actual runtime dependencies and package resources. Verify an isolated wheel install can import the gateway and locate config/schema assets without relying on the source checkout.

### A50 — P2: container recipes reference absent components and a wrong health route

Evidence: `Dockerfile:18-38,67`, `Dockerfile.mobile:33-40`, `docker-compose.mobile.yml:24`. Path checks found missing apps/showcase_ui/package.json, apps/admin_console/server.py, mcp_server and packages/artemis-client. Mobile healthcheck targets /health while the gateway defines /api/health. Mobile image recipe also omits the backend source tree from its build inputs; compose forwards only the Google key, not a complete eBay/gateway configuration.

Correct logic: build the actual current application tree and declared assets; use the real gateway entrypoint/health route; pass environment configuration explicitly and mount persistent state where intended. A successful source-tree run is not a verified container deployment.

## Existing tests, observability and limits

Executed: `python -m pytest tests -q -p no:cacheprovider`.

Result: **149 passed, 5 failed, 47.25 seconds**. No new mobile tests were authored.

| Failure | What the evidence means | Correct remediation |
|---|---|---|
| test_taxonomy_client_all_endpoints | tree-ID method returns tuple ('0', 'v1.0'); test expects string '0' | Decide and type the tree ID/version contract; update all consumers and tests consistently. This failure alone does not prove the API failed. |
| test_stage2_to_stage5_pakistan | ItemValidator.validate_item_location does not exist | Add/integrate actual listing location predicate in the authoritative validator; migrate obsolete test API only after equivalent coverage exists. |
| test_find_cameras_available_through_auction_or_buy_it_now | fallback query retains format/conversation text | Unify normalization and preserve buying formats separately. |
| test_phase3_location_browse_api_and_mobile_url | US Only produces no country filter in this path | Canonicalize country aliases through one location model used by all compilers. |
| test_phase3_validator_storage_capacity_downgrade_detection | candidate is correctly rejected, but expected message substring differs | Use stable structured reason codes; distinguish wording regressions from behavior failures. |

Additional source-confirmed observability gaps: TraceLogger/QualityMetrics are process-global/in-memory; telemetry is recorded before later mobile reconciliation (`pipeline.py:2490-2500`), so it is not necessarily the final outcome. Diagnostic redaction is key-based, while raw queries/log text can contain personal data (`backend/observability/diagnostic_run.py:8`, pipeline logs). Correct logic: tenant-scoped final trace events, stable reason codes, bounded retention, source-aware redaction and lifecycle metrics that distinguish compiled, accepted and verified.

Existing tests primarily prove component/example behavior. They do not certify every category, multi-turn request, production API response or phone outcome. Future device-dependent test authoring must follow the supplied ARTEMIS exploration requirement before coding interactions. This audit did not claim those live checks occurred.

## Correct state/data design

Use one authoritative transactional store (PostgreSQL for server deployment or SQLite for local mode), rather than copying unsynchronized truth into several systems. Optional long-term memory contains user-approved preferences and history, not authoritative current prices or action outcomes.

Persist these distinct entities:

- User/session/device binding and current turn ID.
- ShoppingIntent: stable intent ID, lifecycle, product identity, use case, state version, query version, search fingerprint and pending question.
- Requirement: field, operator, typed value/unit/system, hard/soft status, explicit/inferred origin, source span, active/removed state and verification requirements.
- DiscoverySnapshot: marketplace, environment, locale, category tree/version, selected suggestion/path, aspects/refinements, per-fact source and expiry.
- ListingSnapshot: listing/legacy/group IDs, URL, variant/model identity, currency, price, shipping, condition, seller, availability and timestamped fact provenance.
- DisplayBatch: intent/query version, immutable ordered listing references, spoken recommendation order, screen revision, cursor and seen IDs.
- MobileCommand: stable command ID, payload hash, intent/display version, selected listing/variant/quantity, confirmation state, execution/verification status and evidence.
- TurnDecision/ResponsePlan: operation, target references, changed fields, required effects, evidence, caveats, response style and actual ranking reasons.

## Acceptance logic for a universal shopping consultant

1. New clear product request: create a new intent, suspend prior intent, search immediately, show 2-3 justified options; one question only if useful discovery is blocked.
2. Pending answer: validate against that slot, patch only intended fields, preserve constraints and avoid repeating the question.
3. Modification: apply an explicit typed delta; version/invalidate only for search-defining changes. Explain exactly what changed.
4. Detail: resolve the intended displayed/selected listing, use fresh-enough cached facts or fetch details; answer directly and mark unknowns.
5. Comparison/recommendation: resolve the actual requested products; fetch missing relevant evidence, compare known total cost and needs; winner first only when evidence supports it.
6. Partial product name: unique match opens that existing listing; multiple matches trigger a focused clarification; no match is not permission to invent a product or silently search.
7. This/first/second: resolve against the immutable display batch and explicit conversational focus. Reject stale/out-of-range references.
8. Selected item actions: verify the product page, inspect available buying actions/variants, then offer relevant next steps with short beginner explanations if useful.
9. More/cheaper/better/same model: preserve intent, distinguish preference changes from hard constraints, avoid repeated items and preserve model/variant identity where required.
10. API/device failures: retain useful prior context, report the actual failure/uncertainty, do not substitute synthetic evidence and do not claim success.

Universal behavior means shared typed reasoning and capability discovery across categories. It does not mean every seller supplies every fact, every category supports the same filters, every request is unambiguous or every action can proceed without a user decision. Standards-based mappings and verified domain adapters are appropriate; example-specific substitutions and hidden assumptions are not.

## Remediation order

1. Stop fabricated evidence, missing-fact defaults, premature success claims, synthetic targets and unscoped control access (A12, A19, A24, A27, A30, A35, A37, A39-A43, A46-A47).
2. Establish one canonical turn decision, typed requirement patching, stable session binding, transactional versions and immutable display snapshots (A01-A06, A10-A11, A33-A38).
3. Unify production API clients/context, metadata provenance, general operators/units and authoritative validation (A07-A09, A13-A18, A20-A26).
4. Build consistent use-case ranking and evidence-constrained conversational responses, including dedicated more/resume/close/seller-alternative flows (A05, A22, A28-A32).
5. Repair packaging/deployment, finalize outcome observability, and verify real multi-turn/category/device behavior (A44-A45, A48-A50 and the test inventory).
