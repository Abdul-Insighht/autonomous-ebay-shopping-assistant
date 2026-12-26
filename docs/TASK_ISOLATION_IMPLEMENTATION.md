# Task isolation correction

The observed jacket and shoes intents shared one blueprint task. The shoes
snapshot retained jacket material, color, size and an obsolete price. Removing
relational constraints did not remove the independent JSON preference snapshot.

## Changes

- Task transitions use a transaction, conversation ownership validation and
  optimistic snapshot verification. Taxonomy resolution precedes the write lock.
- Intent creation validates an explicitly supplied task before suspending the
  previous intent. Intent creation and binding share a transaction.
- Intent commits reject mismatched task IDs, unrelated product identities and
  inactive tasks. Canonical constraint synchronization shares the intent
  transaction; synchronization errors propagate and roll back the write.
- Canonical requirements come from active task constraints. JSON preference
  snapshots are no longer read as a separate authority. Legacy intent snapshots
  receive the canonical projection after persistence.
- Task switches construct a fresh runtime state, preserving only conversation
  cart/watchlist/bundle collections. Continuations rebuild requirement projections.
- Restoring an intent uses the resolver's exact task ID and canonical hydration.
- The live task router checks for conflicting historical intent identities. An
  explicit new search gets a clean task; ambiguous continuation/restoration asks
  for fresh requirements instead of silently applying the mixed history.
- Conversation-wide prose summaries are excluded from task context; scoped
  messages, requirements and category-relevant preferences remain available.
- Brand extraction requires taxonomy evidence or an explicit `brand:` declaration,
  rather than guessing from a leading product adjective.
- Apparel letter sizes cannot satisfy a shoe-size taxonomy question. Product
  display identities strip embedded numeric price constraints.
- Existing constraint provenance is preserved on unchanged-value writes; incoming
  source-message references are passed through the persistence boundary.

## Verification

The 34 automated regression tests pass with an isolated SQLite database. The context-builder
test assumes an owner named `test-user-isolation` exists; that fixture was seeded
in the scratch database. No production database repair was executed.

Direct backend exercises verified separate jacket/shoes task IDs, clean shoes
requirements, rejection of late jacket writes, rejection of a jacket product on
the shoes intent, restoration of the original jacket requirements, and proper
task creation when direct noun phrases (e.g. "Brown leather trail running shoes under $120")
are sent while a previous product interview is active.

ARTEMIS MCP tools are unavailable in this session and `uv run artemis doctor`
reports a missing executable. No new device tests were authored and no device
validation or live PostgreSQL validation is claimed.

## Existing history and rollout

Restart the application process to load the changed Python modules. A corrected
runtime does not retrospectively establish ownership of ambiguous historical
messages or listings. Review these records before reassignment; retain original
messages and constraints as audit evidence.

Read-only audit (SQLite, including a production export):

```powershell
.venv\Scripts\python.exe -B scripts/audit_task_ownership.py ebay_assistant.db --task-id task-52069873121d46f19bbe77eb0a69b730
```

The audit identifies conflicting intent identities and snapshot keys absent from
active canonical constraints. Snapshot keys alone are review candidates, not proof
that a user requirement is invalid. It never changes records or caches.

This patch does not introduce a historical message-reassignment migration, a new
Redis protocol, or a universal domain-qualified attribute schema. Those require
separate migration/compatibility work; existing per-intent version and cache
mechanisms remain in place.
