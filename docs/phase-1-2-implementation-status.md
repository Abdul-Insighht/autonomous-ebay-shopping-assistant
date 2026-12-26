# Phase 1-2 implementation status

## Phase 3-11 continuation (2026-11-05)

- Phase 5: `MORE_RESULTS` now uses the persisted compiled Browse parameters, a bounded next offset, query/intent version, and seen listing IDs. It fetches without keyword rediscovery, validates the next page with the same requirement context, and persists a new immutable display batch only for confirmed additional listings. Missing/invalid cursors, screen items without listing IDs and retrieval failures preserve the prior batch. The same-model alternative-seller operation remains unavailable. The existing route checks pass, but they do not exercise the new successful pagination path; no live eBay page rehearsal was possible.
- Phase 5: malformed Browse refinement containers and entries no longer crash the compatibility parser; they yield only well-formed observed distributions. This does not establish that all real eBay schema variants have been exercised.
- Phases 7-8: comparison turns now resolve two actual displayed listings or ask for clarification. Detail turns use shared displayed-batch reference resolution and pass marketplace context to item detail lookup; they no longer select the first result by default when several exist. Comparison wording does not infer RAM/storage from unlabeled title capacities, compare unlike currencies, or claim an overall winner without sufficient evidence. Full comparison dimensions, detail enrichment, and response-plan unification remain open.
- Phase 9: the Android router now serializes `execute_action` messages through one executor and returns an unknown duplicate outcome instead of manufacturing success from an ID-only cache. This does **not** provide the required durable payload-hash/original-result ledger or reconciliation across restarts, and it was not compiled or tested on a device.
- Phase 11: the current source built into an offline wheel and was installed without dependencies into an isolated scratch target. With an explicit writable `ARTEMIS_DATA_DIR`, an isolated Python import loaded `artemis.gateway.server` and `backend.conversation.references` from that installed target. This is an import check, not a clean dependency install, server startup, PostgreSQL rehearsal or container deployment. The Docker daemon is unavailable and the PostgreSQL driver is absent here.

The current full backend run is **239 passed, 2 failed**. Both failures are the previously recorded generic cart-label expectations; there were no new failures. No mobile or live eBay behavior has been claimed as verified.

## Audit follow-up (2026-11-05)

The Browse GET transport now refreshes a rejected application token once after HTTP 401 while leaving POST calls without automatic replay (A20/Phase 5 partial). The conversational advisor no longer invents seller feedback, condition, free shipping from a missing cost, or a 30-day return period in its active deal/detail paths (A21/A27/A30 partial). Its title fallback requires a RAM or storage label before attributing a capacity. These repairs do not establish complete currency-aware ranking, universal detail answers, or live API behavior.

After these changes, the full backend suite is **239 passed, 2 failed**. The failures are the same cart-label assertions described below; no new failures appeared. Python compilation passed for the changed modules. Live eBay, PostgreSQL, Android and container exit gates remain unverified.

The 50 findings in `ebay-shopping-assistant-audit.md` are **not all resolved**. A47's active screen-item renderer now creates text nodes for listing fields and binds the tap handler without interpolating listing data into HTML. The constraint report and search-error display also escape or use text nodes. A48's screen badge no longer calls a nonempty observation "100% verified" or equates an empty observation with zero matches. This is a scoped dashboard repair, not a full security or certainty audit of every rendering path.

The focused backend suites passed **43 tests** after this change. The latest full suite remains **239 passed, 2 failed**: both old cart-verification assertions treat a generic "Added to cart" label as target-specific success, while the verifier correctly returns UNKNOWN. ARTEMIS MCP device tools are unavailable and `adb devices -l` lists no device, so those device-behavior assertions were not rewritten without exploration. A01-A46 and A49-A50 retain the open limitations below; no phase exit gate is certified by this follow-up.

## Phase 4-11 continuation (2026-11-05)

This is an incremental continuation, not phase completion or release approval:

- **Phase 4:** The strict Browse compiler preserves the canonical query, no longer introduces a price floor, and omits price compilation when currency is unknown. The price constraint remains subject to local validation.
- **Phase 5:** Malformed Browse item collections return an error, and warning-bearing responses are not cached as clean results.
- **Phase 6:** Missing seller feedback is no longer manufactured; a requested seller threshold with missing evidence is unknown. Price constraints with missing or mismatched currency remain unknown.
- **Phase 7:** The API ranker preserves marketplace order by default and orders comparable known prices only on an explicit price preference. It does not treat missing shipping as free or fabricate seller/condition scores. Other response/ranking authorities remain to be migrated.
- **Phase 8:** Reference resolution retains positions for untitled batch entries, gives exact identities precedence over ordinals and refuses negated references instead of guessing. Full resolver consolidation remains open.
- **Phase 9:** Generic cart labels no longer prove a target-specific cart addition. Direct device-mutation HTTP routes are temporarily unavailable pending a durable authorized execution path. This is containment, not an implementation of the command lifecycle. No live device work was performed.
- **Phase 10:** API and WebSocket connections require a configured gateway token, token disclosure and logging were removed, CORS no longer permits arbitrary origins, and the dashboard requests the token locally. Raw request fields are redacted in diagnostic/trace records. This shared token is not a completed tenant authorization model; other logging/retention and secure transport still need review. Direct mutation controls are temporarily unavailable. Search request price and category inputs now reject malformed values.
- **Phase 11:** An offline wheel build succeeded after approval to access the existing uv cache, before the final source changes; it is not a release artifact. A clean installed-wheel import, container and PostgreSQL rehearsal remain unverified. ARTEMIS MCP tools remain absent, `adb devices -l` returned no device, and `uv run artemis doctor` could not find the executable.

The latest full backend run before the final request-validation change was **238 passed, 2 failed**. Both failures assert that a generic “Added to cart” label proves target-specific success; the implementation now correctly returns UNKNOWN. Those existing device-behavior assertions were not edited without the required ARTEMIS exploration. No claim is made that the plan's release gates have passed.

## Phase 4 continuation (2026-11-05)

Detail enrichment preserves prior `aspects` dictionary observations when a refreshed dictionary replaces them, so conflicting stable aspect evidence remains unconfirmed. Volatile price and shipping retain the refreshed value. Malformed detail aspect containers leave the original candidate unmodified and unconfirmed. This is a scoped observation history, not the complete persistent evidence ledger required in later phases.

Legacy aspect validation now keeps separate observations instead of overwriting earlier values; conflicting observations are unknown regardless of order. Typed listing facts also include explicitly supplied `aspects` dictionary values with source references. This does not yet establish a complete historical evidence ledger across all enrichment fields.

Listing validation now distinguishes multiple values in one explicit fact from conflicting separate facts: positive predicates can match one value, while exclusions reject an observed excluded value. The legacy aspect projection also accepts an explicitly multi-valued listing field without turning the list into a single string. This covers list-valued facts only; complete marketplace evidence and cardinality handling remain open.

Multiple requirements on the same aspect are no longer intersected when cardinality is multi-valued or unknown unless their allowed sets are identical; they remain for listing-level evaluation. A conflict is reported for disjoint values only when metadata declares the aspect single-valued. Dependent aspect compilation now requires every selected parent alternative to be supported. These conservative checks can broaden retrieval and do not complete the end-to-end evidence gate.

Malformed category subtree, aspect and refinement structures are handled as unavailable or partial metadata. Invalid aspect dependencies are not silently ignored, and partial metadata cannot produce a complete resolution status even when no predicates are present. Mocked malformed-response checks cover these paths; full live schema coverage remains open.

An inferred taxonomy suggestion is no longer applied as a Browse category restriction or used to compile category aspects before category validation; it remains visible as suggested context. Suggestion records retain their own reported ancestors, and paths are explicitly marked incomplete. This conservative behavior can produce broader searches until a safe category validation mechanism is implemented. Mocked tests cover the request compilation and ancestry; live taxonomy behavior remains unverified.

Discovery no longer suppresses a legacy aspect or condition candidate merely because another predicate has a related field name. It suppresses only an equivalent hard equality projection with matching values and no qualifier or system. Different values, exclusions, ranges and soft preferences remain separate in the ledger. Legacy candidates still require the broader migration and provenance audit described below.

Aspect matching no longer maps one shoe-size system to another, assumes an unspecified size system, treats generic size as diameter or driver size, or equates a year with a manufacturing time period. These cases remain unresolved unless the relevant aspect can be matched without that substitution. This is a conservative improvement; the broader alias registry and qualified-field evaluation remain incomplete.

Legacy `requested_intent` predicates are now carried into the typed listing evaluator with their original operators, units and qualifiers. Invalid predicates and unparsed fragments prevent a verified classification rather than disappearing. Missing or malformed prices also remain unknown when a price constraint is present. Regression checks cover range matches, contradictions, missing evidence and malformed inputs. Field aliases, full legacy-path migration and all downstream response claims still require further work.

Retrieval validation now retains an unresolved condition as unknown instead of dropping it when no Browse condition ID was resolved; missing listing condition IDs and absent or malformed shipping costs likewise remain unknown. Screen-only results no longer replace predicate-checked API results for turns with typed requirements. The typed listing evaluator remains the existing validation path, but legacy-only requirements, response generation and other screen paths still need a complete end-to-end audit. No live device or marketplace verification was performed for these changes.

Aspect ranges are now retained for local evidence evaluation rather than enumerated from potentially incomplete taxonomy or Browse values, which could exclude valid listings. Per-value resolution records distinguish taxonomy values from observed Browse refinements; unavailable category resolution no longer labels the resolved result as live evidence. These records do not by themselves establish that every downstream presentation applies local predicates; that end-to-end gate remains open.

Search discovery no longer treats the parser's `category_id` as an explicit user category. An explicit category is accepted only if the returned leaf has the requested ID. Condition filters now require matching observed Browse refinement labels and IDs; missing metadata and approximate condition synonyms remain unresolved instead of receiving fabricated live provenance. Multiple resolved condition requirements are intersected, with incompatible requirements recorded as conflicts. The original requirements remain in the resolution ledger for later evidence evaluation. Focused mocked discovery tests cover these cases; they do not establish live eBay behavior. Phase 4 remains open: category ambiguity, complete predicate and dependency semantics, metadata provenance and removal of remaining legacy discovery authorities still require work.

## Phase 3 continuation (2026-11-05)

Semantic normalization now rejects categorical requirement/patch values absent from their cited source text and rejects a new ungrounded legacy `product_text`; an existing product identity can still be carried forward. This deliberately favors clarification when a semantic synonym cannot be grounded literally. Attribute inquiries no longer answer with brand values when the requested attribute cannot be identified among current listing facts. These changes close specific grounding gaps, not the Phase 3 exit gate. The focused conversation suites pass 39 tests and the full available `tests` suite passes 193. ARTEMIS MCP tools remain unavailable, `adb devices -l` lists no devices, and `uv run artemis doctor` cannot find the `artemis` executable; no device tests were authored or run.

The local, category-independent interpreter now recognizes explicit recommendation requests, dissatisfaction with current options, and same-model alternative seller requests while retaining the active product identity. The structured interpreter prompt also separates the physical-action grounding rule from the patch version rule. Focused backend conversation checks pass (35 tests across the new operation checks and shopping continuation suite). These additions do not complete Phase 3: the gateway still has legacy parsing/interview paths, and mixed-language/advisory acceptance remains unverified.

The deterministic legacy extraction path now attributes numeric capacities only when an adjacent RAM or storage label is present, supports values outside its former enumerated set, and leaves unqualified capacities unresolved. Regression checks cover phone storage versus RAM and arbitrary laptop RAM/SSD values. The current backend suite is **190 passed**. Remaining Phase 3 work includes shared normalization across both extraction paths, removal of the gateway's legacy category-interviewer and parser authorities, and the full mixed-language/advisory matrix.

The gateway's aspect-inquiry route no longer calls the category interviewer's hardcoded popular-brand catalog. It answers from the current displayed listings' brand/aspect facts, or states that those values are unconfirmed. It no longer injects a mandatory brand/budget follow-up or mutates the pending slot. The current backend suite is **191 passed**. The legacy constraint parser remains in the gateway, so Phase 3 is still open.

Pending question replies are now checked against offered choices or the declared numeric/boolean answer type, and a pending question tied to another intent is rejected before guidance state can consume it. An unrelated use-case reply therefore cannot answer an offered Color choice. Delegated, declined and flexible replies still close optional questions. The current backend suite is **192 passed**. Free-text slot validation and the full advisory/mixed-language matrix remain open.

The gateway now returns an explicit capability-unavailable response for more-results and same-model seller requests until cursor pagination and identity-verified seller discovery are implemented. Previously those operations could fall into a fresh keyword search and overwrite the active search state. The focused conversation suite passes **38 tests**; this does not complete either operation or the Phase 3 exit gate.

Backend continuation now keeps typed predicates and legacy projections aligned when filters are removed or cleared, limits typed replacement to the same field/qualifier/system/strength, and rejects numeric patch operands absent from the user's source text. A pending guidance question followed by an explicit request to show options now keeps the current product, records the preference as delegated, and proceeds to discovery without treating "options" as a new product or parsing the opt-out as a filter. Semantic patch-only turns use the structured interpretation path. The current backend suite is **185 passed**; this supersedes the earlier baseline count below for the current workspace.

One-sided price REMOVE/SET patches now preserve the opposite price bound and its typed predicate. The current full backend suite passes **186 tests**.

Short filter names now remove a uniquely matching longer typed aspect (for example, a visible `RAM` filter with a `RAM Size` predicate), while preserving unrelated dimensions. The current full backend suite passes **187 tests**.

Phase 3 is still open: the legacy parser and category-interviewer paths remain in the gateway, broader mixed-language/advisory behavior has not passed the full acceptance matrix, and no device exploration was possible (ARTEMIS executable unavailable; `adb devices -l` showed no device).

The plan contains 12 phases, numbered 0-11. Work started at Phase 1 as requested, then continued into Phase 2 and the specifically requested saved-result/partial-name selection path. This is not completion of all phases or of Phase 0's broader security work.

## Integrated changes

- Added versioned Pydantic contracts for requests, requirements/patches, predicates, questions, facts, discovery/search/listing snapshots, display batches, decisions, responses and commands.
- Introduced one pure TurnPolicy; semantic interpretation cannot supply allowed effects. The old classifier and fast-action router are compatibility facades; pipeline new-search and action branches no longer independently override the decision.
- Detail/comparison turns carry no device effects. Session mutation helpers also check applicable effects when called inside a policy-controlled turn. Awaiting high-risk confirmation grants no device effect. Full durable confirmation completion remains Phase 9 work.
- Added schema-constrained semantic interpretation using the existing configured LLM, with a conservative category-free operation-grammar fallback. Old category/interview/search parsing helpers still exist for later Phase 3 replacement; this is not yet a claim of zero hardcoding across the entire repo.
- Added additive shopping-state migration, optimistic state versions, search fingerprints/query versions, immutable ordered result batches, decision/outcome records, evidence storage schema and a transactional command-outbox interface.
- Added a PostgreSQL connection adapter and optional dependency, while retaining SQLite local mode. Selecting PostgreSQL never silently falls back to SQLite. Database connections close at transaction exit.
- Changed ingest to restore only the bound session and current batch, rather than the globally latest shopper state. Device sessions survive reconnect; HTTP headless sessions use an opaque cookie. Ambiguous multi-device searches request device selection. Complete per-user authentication/authorization remains a separate Phase 0/10 requirement.
- Preserved unrelated requirements during refinement, stopped parser false/empty defaults from wiping existing filters, and separated stored preferences from hard constraints. Legacy personas without user-update provenance are not automatically adopted.
- Added scoped resume/close handling; historical unverified catalogs are not imported as current display evidence. Search-defining changes supersede old batches and clear stale selection.
- Persisted the ordered narrated/displayed products, including screen records lacking an eBay item ID. Local snapshot IDs are explicitly different from eBay listing IDs. Native positions remain separate from conversational result positions.
- Unique partial names and actual ordinals resolve from that batch. Ambiguity, missing/expired batches and out-of-range indices do not trigger a replacement keyword search or synthetic card.
- Removed guessed coordinate fallback from the saved-result opening path. Opening attempts require fresh product-page/title evidence before success. Suggested purchase actions come from enabled, visible observed controls; the selected-item introduction no longer fabricates seller/condition/returns/shipping defaults.

## Verification performed

- Python compilation/import checks passed for changed modules and the FastAPI app.
- Full existing suite: **149 passed, 5 failed**. These are the same five failures recorded before this implementation: Taxonomy return contract, missing location-validator method, camera-query normalization, US Only location compilation, and storage rejection wording. No assertions were weakened and no tests were removed.
- Focused existing action/intent/follow-up suite: **10 passed, 1 existing normalization failure**.
- Manual backend checks confirmed read-only decision/effect rejection, partial-name and ordinal resolution, ambiguous demonstrative handling, SQLite migration/reopen, ordered batch restoration, query-version invalidation, stale-write rejection, cross-session isolation, resume/close and stable device-session rebinding.
- A budget-only extraction preserved existing returns/delivery requirements and did not mutate its input dictionary.

No new mobile test scripts were authored. ARTEMIS tools are unavailable in this session, `adb devices -l` returned no connected devices, and `uv run artemis doctor` reported that the artemis executable is missing. Therefore actual UI transitions, controls and live mobile opening have not been validated. The newly guarded opening path may honestly return UNKNOWN until real screen evidence matches; it must not be described as phone-tested.

The PostgreSQL driver/server are unavailable in this environment. Its adapter is implemented, but migrations, transaction behavior and parity against a real PostgreSQL instance remain unverified. Do not mark the entire Phase 2 exit gate complete until those checks and the applicable live recovery checks pass.

## Configuration

- Default: existing local SQLite shopping database.
- Optional: set `SHOPPING_DATABASE_URL` to a PostgreSQL URL and install the project's `postgres` extra in the deployment environment. Configure credentials outside chat and restart the gateway after configuration changes.
- Optional semantic interpreter model: `SHOPPING_INTENT_MODEL`; it uses the existing Gemini key configuration. This is operational model configuration, not a product/category rule.
- Old stores and histories are retained. No destructive database migration, reset or deletion was performed. New batch records become active only through the new scoped transaction path.

## Remaining work

Phase 3 must complete universal extraction, normalization and adaptive broad/guided conversation; the five existing failures remain tracked in their applicable phases. Phase 4-7 still own live metadata provenance, the remaining mock-client paths, complete predicate semantics, comparison/ranking and the full natural response engine. Phase 8-9 must complete reference coverage, durable device command/confirmation/reconciliation and verified cart/watchlist/offer/checkout workflows. The outbox schema/interface introduced here is not yet a running command dispatcher. Phase 0/10 security, complete packaging and deployment fixes also remain open.

The saved-result path now has the required backend persistence and routing foundations; the full cheap-HP-search -> live filtered listing -> verified open -> buying action journey is not yet certified end to end.
