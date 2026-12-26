# Phase 1: Complete Hardcoding AST & Runtime Dependency Audit Report

**Document Version**: 1.0.0-AUDIT  
**Status**: Phase 1 Complete — Baseline Frozen & Dependency Graph Mapped  
**Target Milestone**: Phase 2 TaskContext Foundation & Zero-Leakage Concurrency  

---

## 1. Baseline Test Execution Results

Prior to any code refactoring, the complete test suite was executed to establish an immutable baseline.

- **Total Pytest Unit Tests**: **42 / 42 Passed (100%)**
  - `tests/test_aspect_discovery_lifecycle.py`: 3 passed
  - `tests/test_aspect_engine.py`: 6 passed
  - `tests/test_generic_task_orchestration.py`: 3 passed
  - `tests/test_task_isolation.py`: 18 passed
  - `tests/test_universal_facet_stripping.py`: 12 passed
- **Pre-Migration Test Baseline Artifact**: Created and signed at `docs/PRE_MIGRATION_TEST_BASELINE.json`.

### Pre-Existing Integration Script Anomalies Isolated:
1. **`scripts/verify_all_issues_and_logics.py`**:
   - *Failure*: `AttributeError: 'NoneType' object has no attribute 'value'` on line 332.
   - *Root Cause*: Deprecated constraint accessor `get_constraint('shoe_size').value` expecting legacy schema when constraint is absent.
2. **`scripts/test_autonomous_ebay_shopping_assistant.py`**:
   - *Failure*: `backend.storage.shopping_state.StateConflict: A different product requires a separate shopping task`.
   - *Root Cause*: In `artemis/gateway/pipeline.py` (L723–735), when a new shopping task was created, fresh intent creation caught and logged an exception silently without atomically unbinding or aborting the turn. Consequently, downstream pipeline code at L3649 attempted to commit the new product state (`Lenovo ThinkPad`) into the previous session intent attached to the prior task (`blueprint_task_id`), triggering `validate_task_identity` rejection.
   - *Validation*: This directly confirms the architecture review's finding: **TaskContext and transactional task switching must be made foundational (Phase 2) before proceeding with semantic or filter rewrites.**

---

## 2. AST Caller & Consumer Dependency Graph

The following table documents the complete dependency tracing across all targeted production modules:

| Target Module | Function / Component | Direct Callers (Upstream) | Downstream Consumers | Critical Dependency Risks |
| :--- | :--- | :--- | :--- | :--- |
| **`backend/conversation/task_resolver.py`** | `normalize_word()` (L274) | `TaskResolver.extract_product_identity()`, `is_distinct_product_objective()` | `task_integrity.py`, `pipeline.py` L711, `turn_classifier.py` | Modifying lemmatization must preserve core noun roots (`mouse`, `foot`, `shelf`) without breaking plural identification. |
| **`backend/conversation/task_resolver.py`** | `resolve_task_switch()` | `pipeline.py` (Stage 1 turn routing) | `shopping_state.py`, `tasks` table | Must return explicit `task_id` and action (`CREATED`, `RESTORED`, `CONTINUATION`) without relying on mandatory search verbs. |
| **`backend/storage/shopping_state.py`** | `create_shopping_intent()` | `pipeline.py` L724 | `shopping_intents` table, `intent_state` | Must atomically suspend prior active intent for the session and bind the new `task_id` in a single transaction; must not fail silently. |
| **`backend/storage/shopping_state.py`** | `commit_intent_state()` | `pipeline.py` L793, L946, L994, L1095, L1404, L3649 | `validate_task_identity()`, outbox event, SQLite/PostgreSQL | Checks `task_version` and `expected_version`. Must strictly verify `current_task_id == task['id']`. |
| **`backend/conversation/adaptive_interview.py`** | `is_taxonomy_noise_aspect()` (L144) | `DynamicAttributeDiscoverer.extract_turn_context()`, `_classify_taxonomy_aspect()` | `FilterValidator`, `stage_controller.py`, `llm_interview_generator.py` | Global blacklist currently rejects dimensions; must be updated in Phase 5 to receive category metadata. |
| **`backend/filters/runtime_policy.py`** | `canonicalize_aspects_for_runtime()` (L35) | `FilterGrounder`, `AspectDiscovery`, `pipeline.py` L3630 | `FilterAST`, eBay Browse API query compiler | Hardcoded `is_phone_like` / `is_laptop_like` branches must be replaced in Phase 6 with dynamic taxonomy aspect matching. |
| **`backend/filters/registry_store.py`** | `seed_default_matrix()` (L1486) | `RegistryStore.__init__()`, database migrations | `FilterValidator.validate_constraints()` | In Phase 4, `RegistryStore` will become a write-through cache backed by `TaxonomyClient` instead of an immutable static authority. |

---

## 3. Implementation Contract for Phase 2: Full-Stack TaskContext Foundation

To eliminate state conflicts and ensure 100% concurrency safety across turns, Phase 2 will deliver:

1. **`TaskContext` Dataclass**:
   - `conversation_id: str`
   - `task_id: str`
   - `task_version: int`
   - `idempotency_key: Optional[str]`
   - `product_identity: str`
   - `status: Literal["ACTIVE", "SUSPENDED", "COMPLETED"]`
2. **Atomic Task Switch Guarantee in `shopping_state.py`**:
   - `create_shopping_intent` and task transitions must execute in an isolated database transaction (`BEGIN IMMEDIATE` in SQLite, `FOR UPDATE` in PostgreSQL).
   - If a new product is detected, the old intent is explicitly transitioned to `SUSPENDED` and the new intent is immediately registered with the new `task_id`.
   - Remove silent `try...except` exception swallowing in `pipeline.py` L723–735; transitions must either succeed atomically or return a well-typed conflict error.
3. **Automated Verification Gate**:
   - Re-running `scripts/test_autonomous_ebay_shopping_assistant.py` must pass Step 1 without triggering `StateConflict`.
   - 100% of the 42 existing unit tests must remain green.
