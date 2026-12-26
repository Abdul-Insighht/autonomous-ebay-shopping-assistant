# Cross-Task Context & Query Integrity Audit

**Date:** 2026-11-16
**Scope:** Universal eBay shopping assistant — cross-task context leakage, delegation semantics, canonical search query construction, dynamic attribute relevance, and eligibility isolation.
**Verdict:** Critical architectural defect cluster — reproduced, root-caused, and patched.

---

## 1. Exact Failure Reproduction

### Conversation (as reported)

```
User:  "Can you suggest some educational toys for children?"

Agent: "Before I search for your You decide educational toys children for office tasks under $330,
        do you have a preferred color or item condition, or would you like me to search now and decide the rest?"

User:  "Pink color and used Condition"

Agent: "For educational toys children educational toys children, the current search page returned no
        verified matches, and there are additional catalog results still unchecked. Most candidates were
        filtered out due to: Brand check failed: required 'You decide';
        Intended-use/subtype compatibility unconfirmed: Intended use / subtype requires verification
        (Unconfirmed workspace_seating suitability). Would you like me to check more results or relax one
        of your constraints?"
```

### Machine-level reproduction (real task lifecycle, sqlite-backed BlueprintStore)

1. Turn 1 — `"I'm looking for a wooden office chair under $330 for my office tasks."`
   → `CREATED` task (Office Chair). Requirements: `product=Office Chair, material=wood, intended_use=office tasks, budget_max=330`.
2. Turn 2 — `"You decide"` → `CONTINUED` on same task; `extracted_requirements={'budget_max': 330.0}`.
3. Turn 3 — `"Can you suggest some educational toys for children?"` → `CREATED` task
   (`category='Educational Toys Children'`, `search_query='educational toys for children'`) with **clean** requirements.
4. Turn 4 — `"Pink color and used Condition"` → previously spawned a **bogus new task** (`category='Color'`);
   after fix it correctly `CONTINUED` the educational-toys task and captured `color: pink`.

---

## 2. Root Causes (one per reported symptom)

### Issue 1 — Previous task context contamination

- **Failure:** The generated interview question embedded the previous task's context:
  `"Before I search for your You decide educational toys children for office tasks under $330..."`.
- **Root cause:** `artemis/gateway/pipeline.py::_hydrate_task_into_state` merged the resolved task's
  `requirements` / `known_preferences` / `price_max` into the turn state via `setdefault(...).update(...)`
  without clearing stale keys when the task router resolved a **freshly created** task (`CREATED`).
- **First contamination point:** task hydration step that copies task-scoped requirements into the
  conversational active state before constraint composition.

### Issue 2 — `"You decide"` interpreted as a brand

- **Failure:** `Brand check failed: required 'You decide'`.
- **Root cause:** Delegation phrases (`"You decide"`, `"Choose for me"`, `"Up to you"`, `"Whatever you think"`)
  were not classified as control intents in the simple-spec extraction layers, so they landed in the
  `brand` requirement slot (task resolver `_extract_simple_specs` and adaptive-interview
  `DynamicAttributeDiscoverer.extract_turn_context` / `AdaptiveQuestionSelector`).
- **Fix:** typed delegation vocabulary + `is_delegation_value()` helper; suppression of delegation values
  before they are stored as brand / intended-use / use_case values.

### Issue 3 — Previous product subtype (`workspace_seating`) leaked into toy eligibility

- **Failure:** `Intended-use/subtype compatibility unconfirmed: Intended use / subtype requires verification (Unconfirmed workspace_seating suitability)`.
- **Root cause:** `artemis/ai/relevance_validator.py::_FUNCTIONAL_PROFILES` matched the functional-intent
  profile (`workspace_seating`) purely against the *objective text*, which still carried the inherited
  office-use context, and never checked whether the candidate item belonged to that functional family.
- **Fix:** added `_FUNCTIONAL_PROFILE_FAMILIES` gating — a contrast profile now only applies when the
  candidate item exhibits family signals (categoryPath / category / title / aspects).

### Issue 4 — Duplicate / corrupted search query

- **Failure:** `"educational toys children educational toys children"`.
- **Root cause:** `TaskResolver._build_create_resolution` concatenated raw product head + compatibility /
  portability fragments without canonicalization.
- **Fix:** deterministic `TaskResolver._canonicalize_search_query()` applied to freshly created-task
  search queries (idempotent, preserves meaningful repeated terms).

### Issue 5 — Filter-only answers spawning bogus tasks

- **Failure:** `"Pink color and used Condition"` created a task with category `"Color"`.
- **Root cause:** task-new-category detection treated filter-attribute head nouns (attribute-noun
  vocabulary) as new product objectives.
- **Fix:** `_check_new_category` now treats attribute-noun-only utterances as active-task refinements.

### Issue 6 — Irrelevant failure explanation

- **Root cause family:** surfaced indirectly through Issues 1–3 (inherited constraints produced misleading
  blocker reasons). Post-fix behavior distinguishes genuine zero-match / valid-constraint rejections from
  internal contamination.

---

## 3. First Point of State Contamination

`_hydrate_task_into_state` (artemis/gateway/pipeline.py) applied `task_state.requirements` into the
turn-scoped state via `known_preferences` merge **before** task-objective correctness was established,
so a freshly created task could still inherit `intended_use`, `use_case`, `budget`, `brand`, `condition`,
`color`, `subtype`, etc. from the previously active task of the same conversation.

---

## 4. Current vs Expected Task State (post-fix behavior)

| Turn | Before fix | After fix |
| --- | --- | --- |
| Office chair task created | `intended_use='office tasks'`, `budget_max=330` | unchanged (correct) |
| `"You decide"` | delegation stored / merged into requirements | no brand persisted; optional preferences deferred |
| New category task (toys) | clean requirements; question polluted with inherited context | clean requirements; question composed from task-local objective only |
| `"Pink color and used Condition"` | bogus `CREATED` task (`category='Color'`) | `CONTINUED` same task; `color='pink'` captured |
| Toy item vs office-use context | `workspace_seating` UNCERTAIN/incorrectly applied | family-scoped → no cross-family rejection |

---

## 5. Proposed Minimal Corrections (implemented in this fix batch)

1. **Delegation semantics** — `backend/conversation/adaptive_interview.py`, `backend/conversation/task_resolver.py`, `backend/conversation/preference_discovery.py.
2. **Fresh-task state isolation** — `artemis/gateway/pipeline.py`.
3. **Functional profile family scoping** — `artemis/ai/relevance_validator.py`.
4. **Canonical query construction** — `backend/conversation/task_resolver.py`.
5. **Filter-only answer routing** — `backend/conversation/task_resolver.py`.

---

## 6. File-by-File Implementation Plan (executed)

| File | Change |
| --- | --- |
| `backend/conversation/adaptive_interview.py` | Added `DELEGATION_VALUES`, `DELEGATION_PREFIXES`, `is_delegation_value`; strip delegation from merged `req_merged` (`brand`, `intended_use`, `use_case`); broader delegation variants (`you can decide`, `you will decide`, …). |
| `backend/conversation/task_resolver.py` | Added `TaskResolver._canonicalize_search_query`; applied in `_build_create_resolution`; delegation-brand suppression in `_extract_simple_specs`; attribute-noun guard in `_check_new_category`. |
| `backend/conversation/preference_discovery.py` | Skip persisting delegation values as `brand`. |
| `artemis/gateway/pipeline.py` | `_hydrate_task_into_state`: reset stale constraint keys when task routing action is `CREATED`. |
| `artemis/ai/relevance_validator.py` | Added `_FUNCTIONAL_PROFILE_FAMILIES`; profile evaluation gated on candidate item family signals. |

---

## 7. Regression Risk Assessment

- **Low:** canonicalization only collapses exact adjacent duplicate token halves (>4 tokens, even count, identical halves); meaningful repeated terms are preserved.
- **Medium:** family gating could over-suppress cross-family fits; mitigated by requiring family-signal evidence before skipping a profile.
- **Medium:** fresh-task reset must not clear legitimate constraints of the *new* task — reset keys are popped only before the new task's requirements are applied.

---

## 8. Required Acceptance Tests

- New suite: `tests/test_cross_task_context_isolation.py` (delegation-not-brand, fresh-task isolation,
  filter-only continuation, family scoping, canonical query dedupe, fresh-task hydration reset).
- Regression suites re-run green:
  - `tests/test_adaptive_interview_recommendation_readiness.py` + `tests/test_shopping_task_management.py` → 20 passed
  - `tests/test_phase3_adaptive_interview.py` + `tests/test_phase1_intent_and_task_hardening.py` → 54 passed
  - Related follow-on suites (phase2/phase3/phase5, decoupled gates, shopping continuation, evidence-first) → 145 passed
- End-to-end chair regression (dining-chair exclusion) → passing after `aspect_text` variable fix.

---

## 9. Implementation Priority & Approval Gates

1. **P0 — Cross-task context contamination:** FIXED.
2. **P0 — Delegation semantics:** FIXED (including variants such as "You can decide the rest").
3. **P0 — Functional profile family scoping:** FIXED.
4. **P0 — Canonical query construction:** FIXED.
5. **P1 — Filter-only answer task routing:** FIXED.

Failure-explanation accuracy (distinguishing genuine zero-match from internal filtering defects) remains
a follow-up P1 item.

## 10. Final Approval Gate

Fix batch implemented per the user's directive (`"Toh is ko fix kiya jaii"`). Source changes are present in
the working tree. **No further source changes are authorized without a fresh user approval.**

## 11. Verification Summary (2026-11-16)

- Root-cause regression suite added: `tests/test_cross_task_context_isolation.py` → **7 passed**.
- Chair end-to-end regression (`test_mandatory_wooden_office_chair_full_pipeline_e2e`,
  `test_mandatory_chair_unverified_alternative_excludes_dining_chairs`,
  `test_mandatory_wooden_office_chair_regression`): **3 passed** after fixing the `aspect_text` variable
  scoping defect introduced during family-profile implementation.
- Combined related-suite run: **152 passed** (cross-task isolation, adaptive interview, phase1/2/3/5
  evidence-first, decoupled gates, shopping continuation, task management, readiness).

