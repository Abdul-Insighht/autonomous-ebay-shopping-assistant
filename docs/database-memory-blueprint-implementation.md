# Database / Memory Blueprint Implementation

This document describes the additive persistence layer implemented on top of the
existing Artemis shopping pipeline. Legacy tables (`shopping_intents`,
`intent_state`, `display_batches`, `intent_catalog_cache`,
`intent_search_evidence`, `conversation_turns`, `shopping_sessions`) remain in
place. The new layer owns long-term memory, durable conversations and structured
task state.

## Layers

| Layer | Storage | Lifetime |
| --- | --- | --- |
| User identity | `users` | Permanent (soft delete supported) |
| Conversation history | `conversations`, `messages` | Permanent; summaries never delete messages |
| Conversation summary | `conversation_summaries` | Rolling retrieval aid, bounded by `MAX_SUMMARY_CHARS` |
| Shopping task | `shopping_tasks`, `task_constraints` | Task lifetime; versioned optimistic updates |
| Product context | `selected_products` | Task lifetime, normalized fields only |
| Search evidence | `search_runs`, `search_evidence` | Counts/distributions/item IDs only |
| Long-term preferences | `user_preferences` | Permanent until forgotten/expired |
| Temporary session | `active_sessions` | 30 minutes inactivity (24 h max lifetime) |
| TTL caches | `cache_entries`, `taxonomy_cache` | See cache matrix below |

## Cache matrix

| Cache family | Helper | TTL |
| --- | --- | --- |
| Browse candidates | `put_browse_candidates` / `get_browse_candidates` | 30 min |
| Browse refinements | `put_browse_refinements` / `get_browse_refinements` | 15 min |
| Item details | `put_item_details` / `get_item_details` | 60 min |
| Category suggestions | `put_category_suggestions` / `get_category_suggestions` | 6 h |
| Taxonomy | `put_taxonomy` / `get_taxonomy` | 24 h |

Candidates and item details are normalized before caching. Complete raw Browse
API responses are never persisted.

## Key services

- `backend/memory/store.py::BlueprintStore` — repository facade over the schema.
  Bound to a connection factory, so SQLite and PostgreSQL share the same code.
- `backend/memory/normalization.py` — listing normalization, detail
  normalization and search-evidence minimization.
- `backend/memory/user_preferences.py` — public preference API backed by
  `user_preferences` (source, provenance, confidence, timestamps, expiry).
- `backend/memory/context_builder.py::ContextBuilder` — bounded context:
  recent relevant turns, rolling summary, task state, relevant preferences,
  selected products and minimized evidence.
- `artemis/memory/database.py::DatabaseManager` — integration points:
  `get_or_create_conversation_for_session`, `build_context`,
  `refresh_conversation_summary`, `restore_session`,
  `run_memory_maintenance`.

## Behavioral guarantees

1. **Preferences vs. task constraints.** A one-off budget or search query lives
   in `shopping_tasks` / `task_constraints`. It is never promoted to
   `user_preferences`.
2. **Conversation preservation.** Session expiry and summary generation never
   delete `conversations` or `messages`.
3. **Task isolation.** A new product category creates a new task and pauses the
   previous active task. Category-scoped constraints on a task that changes
   category are marked `UNRESOLVED`; task-level constraints (budget, brand,
   condition) survive.
4. **Idempotency.** Messages and search runs accept an idempotency key. Task
   updates use optimistic `version` checks and raise `TaskVersionConflict`.
5. **Normalization.** Selected products are keyed by eBay item ID and store only
   normalized fields. Missing facts stay missing; nothing is invented.
6. **Deletion.** `delete_user(..., purge=False)` soft-deletes users,
   conversations and preferences and cancels tasks. `purge=True` removes the
   user's blueprint rows in dependency order.

## Verification

```text
python -m pytest tests/test_memory_persistence_blueprint.py tests/test_blueprint_database_memory.py -q
# 39 passed

python -m pytest -q
# 434 passed, 2 failed
```

The two failures are pre-existing test-harness issues unrelated to this layer:
`tests/test_live_conversation_script.py` contains unmarked `async def` tests.
`pytest-asyncio` is installed but the project's pytest configuration does not
enable `asyncio_mode`, so pytest reports "async def functions are not natively
supported" before any application code runs. Those tests are also live
pipeline/network scripts, so they are not part of the deterministic suite.
