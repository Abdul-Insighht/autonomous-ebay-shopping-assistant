# Technical Audit Review & Architectural Corrections

**Document:** `docs/TECHNICAL_AUDIT_REVIEW.md`  
**Date:** 2026-11-11  
**Auditor & Engineering Agent:** Antigravity  
**Target Repository:** `Version2_autonomous`  
**Purpose:** Resolve architectural questions, reconcile test discrepancies, eliminate ambiguous rules, empirically verify database schemas and existing modules, and establish an evidence-driven foundation prior to Phase 1 implementation.

---

## 1. Reconciliation of Test Counts & Pytest Verification

### Discrepancy Explanation
In the previous audit draft, the executive summary stated "45 passed, 1 failed" while the detailed list cited "48 passed, 1 failed". 

This discrepancy arose because the preliminary summary counted test functions from a combined 3-file pytest command (`test_user_identity_and_spec_hydration.py`, `test_shopping_task_management.py`, `test_memory_persistence_blueprint.py`), whereas the individual breakdown erroneously quoted sub-scenario assertions from documentation strings.

### Empirical Pytest Terminal Verification
To establish verified ground truth, each test suite was executed in isolation via `pytest -v`. Here are the exact pytest terminal summaries:

#### Suite 1: `tests/test_user_identity_and_spec_hydration.py`
- **Collected:** 8 items
- **Passed:** 8
- **Failed:** 0
- **Items:**
  - `test_explicit_authenticated_user_identity` PASSED
  - `test_dev_user_id_override_workflow` PASSED
  - `test_anonymous_client_uuid_separation` PASSED
  - `test_task_products_lightweight_candidate_storage` PASSED
  - `test_selected_products_detailed_snapshot_storage` PASSED
  - `test_missing_spec_dynamic_hydration` PASSED
  - `test_verified_cached_spec_reuse_without_api_call` PASSED
  - `test_session_expiry_preserves_conversation_and_tasks` PASSED

#### Suite 2: `tests/test_shopping_task_management.py`
- **Collected:** 7 items
- **Passed:** 6
- **Failed:** 1
- **Items:**
  - `test_scenario_1_multi_product_switching` PASSED
  - `test_scenario_2_exploration_to_purchase_upgrade` PASSED
  - `test_scenario_3_single_product_multi_turn_lifecycle` PASSED
  - `test_canonical_task_state_structure` PASSED
  - `test_session_expiry_preserves_conversation_and_tasks` PASSED
  - `test_scenario_three_categories_interleaved` **FAILED** (Line 281: `AssertionError: assert t_cam != t_laptop and t_cam != t_mouse`)
  - `test_task_version_increments_on_every_state_change` PASSED

#### Suite 3: `tests/test_memory_persistence_blueprint.py`
- **Collected:** 31 items
- **Passed:** 31
- **Failed:** 0
- **Items:** All 31 relational persistence, idempotency, context-bounding, and user-isolation tests passed.

#### Suite 4: `tests/test_universal_filter_engine.py`
- **Collected:** 4 items
- **Passed:** 4
- **Failed:** 0
- **Items:**
  - `test_filter_merger_wooden_dining_table_taxonomy_and_browse` PASSED
  - `test_filter_recommender_mathematical_scoring_and_groups` PASSED
  - `test_filter_validator_separates_native_from_unsupported_ui_toggles` PASSED
  - `test_aspect_pill_generator_dynamic_recommendations` PASSED

### Reconciled Totals Across Core Suites
| Test File | Collected | Passed | Failed | Skipped | Errored |
|---|---|---|---|---|---|
| `test_user_identity_and_spec_hydration.py` | 8 | 8 | 0 | 0 | 0 |
| `test_shopping_task_management.py` | 7 | 6 | 1 | 0 | 0 |
| `test_memory_persistence_blueprint.py` | 31 | 31 | 0 | 0 | 0 |
| `test_universal_filter_engine.py` | 4 | 4 | 0 | 0 | 0 |
| **Combined Total** | **50** | **49** | **1** | **0** | **0** |

*Verified Fact: There are exactly 50 collected test functions across these 4 files; 49 pass and exactly 1 fails (`test_scenario_three_categories_interleaved`).*

---

## 2. Redesign of the Evidence Sufficiency Checker

### Architectural Flaw in Initial Proposal
The initial proposal used a naive heuristic: `SUFFICIENT = len(verified_candidates) >= 3`. This was flawed:
- Three products with missing specifications are **not** sufficient to answer a specific technical question (e.g., "does this have an OLED screen?").
- A single verified product is **entirely sufficient** if the user asks: "What is the cheapest option among these?"
- Storing stale prices from 4 hours ago and presenting them as current violates marketplace reliability.

### The Evidence-Driven Evaluator Design
The redesigned `EvidenceSufficiencyChecker` is strictly **evidence-driven**, not candidate-count-driven. It evaluates eight discrete dimensions before deciding whether local evidence is sufficient or external API interaction is needed:

1. **User Objective & Topic Relation**: Did the user change the product category or intent?
2. **Candidate Availability**: Do any candidates exist in PostgreSQL/Redis for this task?
3. **Hard Constraint Satisfaction**: When existing candidates are re-evaluated against the latest merged constraints via `backend/filters/predicates.py`, how many candidates evaluate to `MATCH`?
4. **Information Completeness**: Does the user's current query seek specific attributes (e.g. warranty, GPU, battery health) that are missing from the candidates' localized aspects?
5. **Field-Level Freshness**: Are volatile fields (price, stock status, discount) fresh or expired based on field-level timestamps (`price_checked_at`, `spec_hydrated_at`)?
6. **Task Context**: Does the user query ask to compare, rank, or select from existing options?
7. **Local Answerability**: Can the query be resolved completely through local ranking or LLM summarization of cached facts?
8. **Selective Action Feasibility**: If facts are missing or stale, can targeted hydration (`getItem`) resolve the gap without issuing a full Browse search?

### Discrete States & Decision Precedence
The evaluator applies strict waterfall precedence:

```
[ Incoming Query & Merged Constraints ]
                   │
                   ▼
       [ 1. Check Objective Change ] ── (Category / Root intent changed) ──► NEW_OBJECTIVE
                   │ (Same objective)
                   ▼
       [ 2. Candidate Presence & Hard Constraints ]
                   ├── Zero candidates in storage ─────────────────────────► INSUFFICIENT
                   └── 0 candidates satisfy active hard constraints ───────► INSUFFICIENT
                   │ (At least 1 candidate matches hard constraints)
                   ▼
       [ 3. Field-Level Freshness Check ]
                   └── Volatile query (price/stock) & price_checked_at > TTL ──► STALE
                   │ (Volatile fields fresh or static query)
                   ▼
       [ 4. Evidence Completeness Check ]
                   └── Query asks for missing spec & item lacks that spec ────► PARTIALLY_SUFFICIENT
                   │ (All queried attributes present in candidate facts)
                   ▼
       [ 5. Local Answerability Confirmed ] ──────────────────────────────────► SUFFICIENT
```

### State Definitions & Prescribed System Actions

| State | Definition | Prescribed System Action |
|---|---|---|
| `NEW_OBJECTIVE` | User switches category or launches an unrelated shopping intent. | Branch or create task. Run full Category Resolution & Stage 1-7 Pipeline. |
| `INSUFFICIENT` | Zero candidates exist, or 0 existing candidates satisfy the active hard constraints (e.g. user added `32GB RAM`, but all cached laptops are `16GB`). | Compile Browse API parameters with new constraints and execute Stage 4 live search. |
| `STALE` | User asks about price, cost, or availability, and candidate `price_checked_at` exceeds `DEFAULT_PRICE_FRESHNESS_TTL_SECONDS` (15 min). | Execute targeted `getItem` refresh on candidate volatile fields. Update DB. Do NOT run Browse search. |
| `PARTIALLY_SUFFICIENT` | Candidate satisfies hard constraints, but user query asks about a specific attribute (e.g. warranty, ports) not present in summary payload. | Execute targeted `getItem` spec hydration on top candidates. Do NOT run Browse search. |
| `SUFFICIENT` | At least 1 matching candidate exists (for comparative/best queries) or sufficient candidates exist (for browsing), all queried specs are present, and volatile fields are fresh. | **Short-circuit:** Bypass Stages 3 & 4 (Browse API). Re-evaluate local predicates, execute Stage 6 (Ranking), and generate advice. |

### Concrete Evaluation Scenarios
- **Scenario A**: *"Which of the existing laptops is cheapest?"*  
  $\to$ Candidates exist, prices fresh, query is comparative over current set $\to$ `SUFFICIENT`.
- **Scenario B**: *"Must have 32GB RAM"*, but stored candidates only have 8GB or 16GB.  
  $\to$ Local predicate evaluation returns 0 `MATCH` candidates $\to$ `INSUFFICIENT`. Live search executes.
- **Scenario C**: *"What is the price right now?"* asked 4 hours after initial search.  
  $\to$ `price_checked_at` > 900s $\to$ `STALE`. Calls `getItem` for live price. Browse search bypassed.
- **Scenario D**: *"What is the warranty period on the HP?"*  
  $\to$ Candidate lacks `warranty` aspect in local facts $\to$ `PARTIALLY_SUFFICIENT`. Calls `getItem` to hydrate warranty. Browse search bypassed.
- **Scenario E**: *"Also show me a digital camera."*  
  $\to$ Category diverged from Laptop to Camera $\to$ `NEW_OBJECTIVE`. New task spawned.

---

## 3. Database-First Retrieval: Controlled Short-Circuit Architecture

### Core Principle: Database-First is NEVER Database-Only
A critical requirement from the technical review is:
> *A new local filter must still be evaluated against existing products. The system must never return previously stored candidates without rechecking the updated constraints.*

### Stage Execution Matrix
When `EvidenceSufficiencyChecker` evaluates the state, the pipeline selectively executes only the strictly necessary stages:

| Pipeline Stage | Full Search (`INSUFFICIENT` / `NEW_OBJECTIVE`) | Targeted Refresh (`STALE` / `PARTIALLY_SUFFICIENT`) | Local Fast-Path (`SUFFICIENT`) |
|---|---|---|---|
| **Stage 1: Intent & Category** | Always Executes | Always Executes | Always Executes (Verifies objective) |
| **Stage 2: Taxonomy & Aspects** | Executes (Fetches aspects) | Cached Check (Reuses cached tree) | Cached Check (Reuses cached tree) |
| **Stage 3: Browse Param Compiler** | Executes | **SKIPPED** | **SKIPPED** |
| **Stage 4: Live Browse API Search** | Executes (HTTP Call) | **SKIPPED** | **SKIPPED** |
| **Stage 4b: Targeted `getItem`** | Skipped | **Executes for top 1-3 items** | **SKIPPED** |
| **Stage 5: Local Predicate Evaluator**| **ALWAYS EXECUTES** | **ALWAYS EXECUTES** | **ALWAYS EXECUTES (Re-checks constraints)** |
| **Stage 6: Decision Ranker & Pills** | **ALWAYS EXECUTES** | **ALWAYS EXECUTES** | **ALWAYS EXECUTES** |
| **Stage 7: LLM Conversational Advisor**| **ALWAYS EXECUTES** | **ALWAYS EXECUTES** | **ALWAYS EXECUTES** |

### Safety Guarantees
1. **Zero Blind Pass-Through**: Even if 50 products are loaded from PostgreSQL, Stage 5 (`backend/filters/predicates.py`) evaluates them against the updated active constraints before Stage 6 can score them.
2. **Field-Level Staleness Isolation**: Stale price evidence marks only the price attribute as stale. Static attributes (screen size, CPU model, release year) remain valid and are not discarded.

---

## 4. Generic Filter AST: Inspection, Grammar, & Code Reuse

### Empirical Inspection of Existing Filter Representations
Before designing a new AST, we audited the repository's existing filter representations:
1. `backend/domain/contracts.py`:
   - Already defines `class Requirement(Contract)`:
     - `field`: string
     - `operator`: Literal["eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "between"]
     - `value`: Any
     - `unit`: str | None
     - `strength`: Literal["hard", "soft"]
     - `origin`: Literal["explicit", "inferred"]
   - Already defines `class PredicateGroup(Contract)`:
     - `operator`: Literal["AND", "OR"]
     - `members`: tuple[Requirement | PredicateGroup, ...]
2. `backend/filters/predicates.py`:
   - Contains recursive `evaluate(requirement, facts)` supporting `Requirement` and `PredicateGroup`.
   - Dimensioned unit conversion is already implemented for length (`mm`, `cm`, `inch`), mass (`g`, `kg`), bytes (`mb`, `gb`, `tb`, `mib`, `gib`, `tib`), and currencies (`USD`, `EUR`, `GBP`, etc.).

### AST Grammar Design (Extending Existing Contracts)
We avoid creating a disconnected `filter_ast.py`. Instead, we extend `backend/domain/contracts.py` and `backend/filters/predicates.py`:
- Extend `PredicateGroup.operator` to support `Literal["AND", "OR", "NOT"]`.
  - For `NOT`: requires exactly one member. If member verdict is `MATCH` $\to$ `CONTRADICTION`; if `CONTRADICTION` $\to$ `MATCH`; if `UNKNOWN` $\to$ `UNKNOWN`.
- Support inclusive and exclusive ranges via `Requirement(operator="between", value=[min, max], qualifier="inclusive"|"exclusive")`.
- Retain existing Pydantic serialization: models inherit from `Contract`, providing `.model_dump()` and `.model_dump_json()` out of the box.

### Split Compiler: eBay API Compilation vs. Local Evaluation
The compiler takes the AST and partitions it into:
1. **API-Compilable Parameters**: Single-value aspect constraints (`aspect_filter=RAM:{16GB}`), simple price ranges (`filter=price:[..300]`), and condition toggles (`filter=conditions:{NEW|USED}`).
2. **Residual AST**: Complex nested groups, disjunctions across distinct fields (`(SSD >= 512GB OR NVMe)`), negations (`NOT refurbished`), and custom dimensioned units.

### Semantic Preservation Rules
- **Rule 1 (Conjunction Preservation)**: In an `AND` group, any compilable child can safely be sent to the eBay API. If child $A$ is sent to API, child $B$ is retained in the `residual_ast`. The intersection of results preserves exact `AND` semantics.
- **Rule 2 (Disjunction Protection)**: In an `OR` group, if any child *cannot* be compiled by the eBay API, the **entire OR group must remain in the `residual_ast`**. Compiling only half of an OR expression to the API would prematurely exclude valid candidate products from the initial fetch.
- **Rule 3 (Negation Safety)**: eBay Browse API does not support general arbitrary field negations. All `NOT` groups remain in the `residual_ast` and are evaluated deterministically in Stage 5.

---

## 5. Correct `TaskResolver` Category Divergence Architecture

### Root Cause of Interleaved Task Defect
In `tests/test_shopping_task_management.py::test_scenario_three_categories_interleaved`:
1. Turn 1: `"Find me an HP laptop under $800"` $\to$ Task 1 (Laptop).
2. Turn 2: `"Now I want to buy a wireless mouse"` $\to$ Task 2 (Mouse).
3. Turn 3: `"Also show me a digital camera"` $\to$ Expected: Task 3 (Camera). **Actual: Merged into Task 2 (Mouse)!**

**Code Inspection Discovery:**
In `backend/conversation/task_resolver.py`:
```python
def _is_spec_refinement(cls, text: str) -> bool:
    tokens = set(re.findall(r"[a-z0-9]+", low))
    spec_tokens = {
        "ram", "ssd", "memory", "storage", ...
        "condition", "refurbished", "size", "color", "camera", # <--- BUG: "camera" listed here!
        "dimension", "material", "wood", ...
    }
    # NOTE: "camera" is intentionally NOT in spec_tokens. When used as a
    # standalone product category ("digital camera", "camera"), it must be
    # detectable as a new category switch, not suppressed as a spec refinement.
    if tokens & spec_tokens:
        return True
```
Despite an explicit developer comment noting that `"camera"` should NOT be in `spec_tokens`, `"camera"` was inadvertently included in the set! Consequently, `_is_spec_refinement("Also show me a digital camera")` returned `True`, immediately aborting category detection and treating the camera as a mouse refinement.

### Redesigned Multi-Signal Task Resolution Strategy
Relying solely on keywords or static token blacklists is fundamentally brittle. The redesigned resolution strategy uses a **4-stage composite evaluation**:

1. **Discourse Marker Classification**:
   - *Task Switching Markers*: `"now show me"`, `"also show me"`, `"switch to"`, `"i also need"`.
   - *Continuation Markers*: `"what about"`, `"filter by"`, `"only show"`, `"with"`, `"make sure"`.
2. **Entity & Category Extraction**:
   - Extract the core candidate noun phrase and resolve its eBay category ID and taxonomy path via `CategoryResolver.resolve_category_sync`.
3. **Objective & Category Comparison**:
   - Compare resolved category against `active_task.resolved_category_id`.
   - If resolved category is distinct and not a known sub-accessory of the active category, it is an **objective category divergence**.
4. **Resolution Decision**:
   - If category diverges $\to$ `CREATE_TASK` (pause current task, spawn new task).
   - If category matches active task $\to$ `CONTINUE_TASK` (spec refinement).
   - If no category is detected and query modifies attributes $\to$ `CONTINUE_TASK`.
   - If query references a previously paused task $\to$ `RESTORE_TASK`.

### Validation Against Test Cases

| Input Message | Discourse Signal | Resolved Category | Active Task Category | Outcome |
|---|---|---|---|---|
| *"Also show me a digital camera"* | Switching (`also show me`) | `31388` (Digital Cameras) | `232` (Mice) | **`CREATE_TASK`** (New camera task) |
| *"Also show me laptops with 16GB RAM"* | Switching marker, but laptop entity | `175672` (Laptops) | `175672` (Laptops) | **`CONTINUE_TASK`** (Same task refinement) |
| *"What about refurbished ones?"* | Continuation (`what about`) | None (Condition modifier) | `175672` (Laptops) | **`CONTINUE_TASK`** (Same task refinement) |
| *"Now show me a gaming monitor"* | Switching (`now show me`) | `80053` (Monitors) | `175672` (Laptops) | **`CREATE_TASK`** (New monitor task) |
| *"Compare the previous laptop and camera tasks"*| Cross-task reference | Multi-task match | Laptop & Camera | **`COMPARE_TASKS`** |

---

## 6. Three-Valued Eligibility Gate Design

### Reusing `ItemValidator` with Strict Semantic Boundaries
Inspection of `artemis/ebay/validator.py` confirms that `ItemValidator.audit_and_classify` already classifies listings into `verified`, `unconfirmed`, and `rejected`.

The new `EligibilityGate` formally bridges `ItemValidator` and `Ranker`:

```
                             [ Raw/Hydrated Listings ]
                                         │
                                         ▼
                     [ artemis/ebay/validator.py: ItemValidator ]
                         Evaluates against Hard Constraints
                                         │
                ┌────────────────────────┼────────────────────────┐
                ▼                        ▼                        ▼
         [ PASS / Verified ]   [ UNKNOWN / Unconfirmed ]   [ FAIL / Rejected ]
                │                        │                        │
                │                        ▼                        ▼
                │             [ Check User Policy ]         [ Hard Drop ]
                │             ├── Strict: Drop              Score = 0.0
                │             └── Permissive: Allow with    Never recommended
                │                 Uncertainty Disclosure    Preserved in audit
                │                        │
                └────────────────────────┬────────────────────────┘
                                         ▼
                           [ Eligible Candidate Set ]
                                         │
                                         ▼
                        [ artemis/ebay/ranker.py: Ranker ]
                           Multi-criteria Composite Value
```

### Three-Valued Verdict Semantics
1. **`FAIL` (Rejected)**:
   - *Condition*: Candidate directly contradicts an explicit hard requirement (e.g. user requested `RAM >= 16GB` and listing specifies `8GB RAM`, or condition is `Parts Only`).
   - *Action*: Strictly excluded from recommendation ranking. Score set to `0.0`. Never displayed as an active suggestion.
2. **`PASS` (Verified)**:
   - *Condition*: Candidate explicitly satisfies all hard requirements with attributed evidence.
   - *Action*: Fully eligible for recommendation ranking.
3. **`UNKNOWN` (Unconfirmed)**:
   - *Condition*: Candidate listing does not state the required attribute (e.g. title/aspects do not mention GPU or RAM).
   - *Action*: **A missing attribute never automatically becomes PASS.**
     - In **strict mode**: excluded from recommendations until hydrated.
     - In **permissive mode**: eligible for secondary ranking only if insufficient `PASS` candidates exist. If recommended, the system MUST attach an explicit disclosure: *"Note: This seller does not specify the RAM capacity."*

---

## 7. Empirical Database & Attribute Registry Verification

### PostgreSQL & SQLite Schema Audit: `task_constraints.ast_json`
We inspected the live Neon PostgreSQL database and `backend/storage/blueprint_schema.py`:
- **Finding 1**: The column `task_constraints.ast_json` **does not exist** in either PostgreSQL or SQLite schemas.
- **Finding 2**: Table `task_constraints` contains:
  `id`, `task_id`, `requirement_key`, `operator`, `value_json`, `source_text`, `source_message_id`, `confidence`, `is_hard_constraint`, `status`, `scope`, `created_at`, `updated_at`.
- **Finding 3**: Table `shopping_tasks` contains:
  `id`, `conversation_id`, `user_id`, `task_type`, `status`, `search_query`, `resolved_category_id`, `resolved_category_name`, `budget_min`, `budget_max`, `version`, `intent`, `purchase_stage`, `selected_product_id`, `active_product_ids_json`, `comparison_product_ids_json`, **`state_json`**, `created_at`, `updated_at`.

### Decision on AST Persistence
**No database migration is required.**
- The serialized Generic Filter AST will be stored in `shopping_tasks.state_json["filter_ast"]`.
- Leaf constraints will continue to be synchronized into `task_constraints` rows for indexed SQL querying (`requirement_key`, `operator`, `value_json`).
- This completely avoids schema breakage, preserves backward compatibility with existing task records, and ensures identical behavior across PostgreSQL and SQLite.

### Dynamic Attribute Registry Verification
Inspection of `backend/ebay/taxonomy_client.py` and `backend/filters/capability_registry.py`:
- `TaxonomyClient` already fetches the full aspect hierarchy dynamically from eBay's Taxonomy API (`/commerce/taxonomy/v1/category_tree/{tree_id}/get_item_aspects_for_category`).
- Aspect metadata (cardinality, data type, allowed values, importance) is cached in PostgreSQL table `taxonomy_cache` and Redis namespace `ebay:taxonomy:{tree_id}:{cat_id}` with a 24-hour TTL.
- **Conclusion**: A new dynamic attribute registry module is **unnecessary**. The existing `TaxonomyClient` and `taxonomy_cache` already provide dynamic attribute registration across all eBay categories.

---

## 8. Distinction of Facts vs. Assumptions

| Item | Classification | Verification Source / Evidence |
|---|---|---|
| Neon PostgreSQL 18.6 Connection | **Verified Fact** | Connected to live Neon host; 29 tables verified in `public` schema. |
| Core Test Suite Status | **Verified Fact** | 50 tests collected: 49 passed, 1 failed (`test_scenario_three_categories_interleaved`). |
| Root Cause of Task Failure | **Verified Fact** | `"camera"` was present in `spec_tokens` in `task_resolver.py`. |
| Lack of `ast_json` column | **Verified Fact** | `information_schema.columns` query confirms absence in PostgreSQL. |
| Existing AST contracts | **Verified Fact** | `Requirement` and `PredicateGroup` exist in `backend/domain/contracts.py`. |
| 3-Valued logic implementation | **Verified Fact** | Unit conversions and 3-valued evaluation exist in `backend/filters/predicates.py`. |
| Browse API latency savings | **Architectural Recommendation** | Bypassing HTTP search for follow-up turns eliminates network latency, but exact savings depend on server geography. |
| Permissive mode for UNKNOWN | **Decision Requiring Approval** | Whether unconfirmed items should ever be shown when < 3 verified items exist. |

