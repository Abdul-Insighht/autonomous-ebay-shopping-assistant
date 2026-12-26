# Revised Forensic Runtime Audit: Dynamic Category Aspect Discovery, Evidence-First Adaptive Interview, and Recommendation Readiness in Camera Drones Flow

**Date:** November 16, 2026  
**Audit Target:** End-to-End Conversational Drone Photography Scenario  
**Status:** REVISED ARCHITECTURAL AUDIT & EVIDENCE-FIRST AMENDMENT — PENDING USER APPROVAL  
**Investigation Mode:** Strict Read-Only (Zero Production Code, Database Schemas, or Configuration Modifications Made)

---

## 1. Executive Summary & Forensic Verdict

This revised forensic audit investigates the failure reported in the multi-turn **Drone Photography** scenario:
- **Turn 1 User:** *"I want to buy a drone for photography."* $\to$ **Agent:** *"What's your budget?"* (or *"What budget are you working with for your photography drone?"*)
- **Turn 2 User:** *"Around $300."* $\to$ **Agent:** *"Great. I'll look for Drone options around $300 suitable for photography. I recommend the Drones with Camera for Adults 4K, for $251.90..."* followed by truncated alternative *"DJI Neo 2, Lightweight &"*.

### Forensic Assessment of the Three User Hypotheses

| Hypothesis | Description | Audit Verdict | Empirical Evidence |
| :--- | :--- | :--- | :--- |
| **Possibility 1** | eBay Taxonomy API se category aspects retrieve hi nahi ho rahe | **DISPROVEN / RETRIEVED** | Category `179697` (`Camera Drones`) is correctly resolved. **All 16 official eBay taxonomy aspects** are successfully fetched, normalized, and cached in the L3 SQLite `taxonomy_cache` table (key `taxonomy:aspects:EBAY_US:0:v1.0:179697`). |
| **Possibility 2** | Aspects retrieve aur save ho rahe hain, lekin Adaptive Interview unhein consume nahi kar raha | **CONFIRMED (Evidence Handoff & Value of Information Failure)** | `DynamicAttributeDiscoverer` loads all 16 aspects into 19 attributes. However, the legacy flow treated every aspect as a potential buyer interrogation item rather than a discoverable product fact, prioritized `budget` in Turn 1, and then terminated inquiry without researching live marketplace evidence. |
| **Possibility 3** | Aspects available hain, lekin Search Readiness Policy budget milte hi interview terminate kar deti hai | **CONFIRMED PRIMARY ROOT CAUSE OF PREMATURE RECOMMENDATION** | In the legacy pipeline, receiving `budget = 300` satisfied the search gate prematurely. `search_allowed` and `recommendation_allowed` were conflated, causing immediate search execution and an unverified top recommendation. |

---

## 2. Clarification of Runtime States, Aspect Reconciliation & Cache Architecture

### A. Clarification of Runtime Terminology
To avoid ambiguity, this audit explicitly distinguishes three execution states:
1. **`[HISTORICAL BASELINE RUNTIME]`**: The legacy codebase state prior to recent fixes, which executed the user's reported transcript: asked for budget in Turn 1, treated budget as completion in Turn 2, used an f-string template, searched broadly, truncated the runner-up title to `"DJI Neo 2, Lightweight &"`, and recommended an unverified product.
2. **`[ACTIVE CODEBASE STATE]`**: The codebase as it currently stands on disk (including the previous turn's Books fixes that decoupled readiness). As verified by our read-only diagnostic run, Turn 2 no longer makes a premature recommendation; however, it still attempts to interrogate the user with technical taxonomy subtypes (`"ready-to-fly model, a professional-grade setup, or perhaps a DIY kit"`) rather than conducting preliminary evidence research.
3. **`[PROPOSED v3.2 EVIDENCE-FIRST SPECIFICATION]`**: The architecture amendment defined in this document, which replaces question-first interrogation with **Evidence-First Shopping**, authorized preliminary backend research, and novice-friendly trade-off presentation.

### B. Reconciliation of the 16 Taxonomy Aspects
The initial audit terminal print utilized a Python slice `[:15]` which truncated the 16th aspect. The exact, verified list of all **16 official eBay taxonomy aspects** for Category `179697` (`Camera Drones`), directly retrieved from `taxonomy_cache`, is:
1. `Brand`
2. `Type`
3. `Model`
4. `Camera Features`
5. `Maximum Flight Time`
6. `Maximum Control Range`
7. `MPN`
8. `Unit Quantity`
9. `Unit Type`
10. `Country of Origin`
11. `Connectivity`
12. `Item Weight`
13. `Manufacturer Warranty`
14. `California Prop 65 Warning`
15. `Durability Guarantee`
16. `FCC ID`

### C. Cached Taxonomy Reads vs. Live API Calls
- **Database Table:** `taxonomy_cache` in `session_store.db` (Schema: `cache_key`, `marketplace_id`, `category_id`, `payload_json`, `fetched_at`, `expires_at`, `category_tree_id`, `category_tree_version`, `category_name`, `source`, `response_hash`).
- **Cache Row:**  
  `cache_key`: `'taxonomy:aspects:EBAY_US:0:v1.0:179697'`  
  `source`: `'live'` (previously populated from official eBay Commerce Taxonomy API `/commerce/taxonomy/v1/category_tree/0/get_item_aspects_for_category?category_id=179697`)  
  `fetched_at`: `1794815451.22`
- **Lookup Mechanics:** Runtime calls to `TaxonomyClient.get_aspects_sync("179697")` execute a local L3 SQLite query (`SELECT payload_json FROM taxonomy_cache WHERE cache_key = ?`). This is a 0.2ms zero-network cached read. Live HTTPS calls to eBay are reserved exclusively for cache-miss categories.

---

## 3. Core Architectural Paradigm Shift: Evidence-First Shopping, Not Question-First Interrogation

### The Novice Buyer Reality
The buyer is **not** an electronics engineer, drone builder, or eBay catalog specialist. When a user states:  
*"I want to buy a drone for photography, around $300"*  
the assistant must act as an experienced, helpful personal shopping advisor. It must **not** subject the user to an interrogation questionnaire about technical transmission protocols, FCC IDs, or DIY assembly.

### The 4-Way Attribute Classification Model

For every attribute identified in the category taxonomy or user context, the system must strictly classify it into one of four operational categories:

```
                                    TAXONOMY & CONTEXTUAL ATTRIBUTES
                                                  │
         ┌─────────────────────────┬──────────────┴──────────────┬─────────────────────────┐
         ▼                         ▼                             ▼                         ▼
   [CATEGORY A]              [CATEGORY B]                  [CATEGORY C]              [CATEGORY D]
Discoverable Product Fact   Optional Buyer Preference   Decision-Critical Fact      Unverifiable Info
─────────────────────────   ─────────────────────────   ──────────────────────      ─────────────────
• Camera Resolution (4K)    • Brand Preference          • Phone OS/Model (for watch) • Internal Lens
• Flight Time (30 mins)     • Color / Finish            • Desk Space / Dimensions    Coating Quality
• Gimbal Stabilization      • New vs. Refurbished       • Car Make/Model/Year        • Exact Sensor
• Ready-to-Fly (RTF)        • Extra Battery Bundle      • Wrist Circumference        Silicon Batch
                                                        ──────────────────────      ─────────────────
─────────────────────────   ─────────────────────────   AGENT MUST ASK USER ONLY    PRESERVE AS
AGENT RETRIEVE FROM EBAY    AGENT PROPOSE DEFAULTS      IF UNINFERRABLE & BLOCKS    "UNKNOWN"; DO NOT
NEVER INTERROGATE BUYER!    DO NOT FORCE AN ANSWER!     FUNCTIONAL COMPATIBILITY!   FABRICATE OR PASS!
```

1. **Category A — Discoverable Product Fact (Assistant's Research Responsibility):**  
   - *Definition:* Objective technical specifications that describe candidate items.
   - *Examples for Drone:* Camera resolution (`4K HD Video Recording`), Maximum flight time (`31 min`), Stabilization (`3-axis Gimbal`), Assembly state (`Ready-to-Fly`), Weight (`<250g`), Control range (`10 km`).
   - *Policy:* **The assistant must retrieve these facts independently from marketplace evidence** (eBay Browse API refinements, listing `itemSpecifics`, and descriptions). The assistant must **never** ask the buyer to specify these technical parameters unless the buyer voluntarily brings them up.
2. **Category B — Optional Buyer Preference (Evidence-Backed Defaults):**  
   - *Definition:* Subjective choices where market standards or best-value options exist.
   - *Examples for Drone:* Brand preference (DJI vs. Potensic vs. Holy Stone), Condition (Brand New vs. Certified Refurbished), Cosmetic finish.
   - *Policy:* **Do not force an answer.** The assistant uses live marketplace evidence to select sensible defaults (e.g. recommending a Certified Refurbished DJI or a New Potensic with full warranty) or presents them as simple trade-offs. If the user says *"I don't know"*, *"You decide"*, or *"Just recommend something"*, proceed immediately with evidence-backed defaults.
3. **Category C — Decision-Critical Personal Fact (User-Exclusive Knowledge):**  
   - *Definition:* Personal, environmental, or host-compatibility facts known *only* to the user that cannot be discovered from any eBay listing.
   - *Examples:*  
     - Smartwatch: *"Do you use an iPhone or an Android phone?"* (Operating system compatibility blocker).
     - Office Furniture: *"What are the maximum dimensions of your office corner?"* (Physical fit blocker).
     - Auto Parts: *"What is the exact year, make, and model of your vehicle?"* (Mechanical fit blocker).
   - *Policy:* Ask a single, plain-language question **only** when this personal fact cannot be inferred and represents a fatal compatibility risk.
4. **Category D — Unverifiable Information (Preserve Unknown):**  
   - *Definition:* Claims that cannot be verified from listing specifics or authoritative product evidence.
   - *Policy:* **Preserve as UNKNOWN.** Strictly forbid hallucinating or silently flipping missing facts to `PASS`. Disclose uncertainty clearly if presenting such items as alternatives.

---

## 4. Reassessing Fixed Attribute Priority & Value of Information (VoI)

### Why `aspectUsage: RECOMMENDED` Was Misinterpreted
In eBay's Taxonomy API, `aspectUsage: "RECOMMENDED"` is an optimization signal directed at **sellers** to improve listing search discovery (e.g., instructing a seller to populate `Maximum Control Range` or `MPN`).  
The legacy system committed a category mistake by treating seller-indexing recommendations as mandatory **buyer interrogation questions**.

### Value of Information (VoI) Question Gate
Before any user question is generated, `AdaptiveQuestionSelector` must evaluate the **Value of Information (VoI)**:

$$\text{VoI}(q) = \Delta \text{CandidateSetEntropy}(q) \times \text{DecisionCriticality}(q) \times (1 - \text{DiscoverabilityOnMarket}(q))$$

A question is **blocked from being asked** if:
1. $\text{DiscoverabilityOnMarket}(q) = 1.0$: The attribute can be discovered by running a backend search.
2. The user has explicitly delegated selection (*"You decide"*, *"Just recommend something"*).
3. The user has expressed fatigue (*"No more questions"*, *"Show options now"*).
4. The attribute is an optional preference where viable candidates exist across multiple values.

---

## 5. Three-Tier Decoupled Readiness Architecture

To resolve the readiness conflation identified in Possibility 3, the architecture establishes three strictly decoupled gates:

```
+---------------------------------------------------------------------------------------------------------+
|                                  THE 3 INDEPENDENT READINESS GATES                                       |
+---------------------------------------------------------------------------------------------------------+
                                                     │
     ┌───────────────────────────────────────────────┼──────────────────────────────────────────────┐
     ▼                                               ▼                                              ▼
[GATE 1: PRELIMINARY SEARCH]              [GATE 2: ADAPTIVE INTERVIEW]              [GATE 3: RECOMMENDATION]
backend_search_allowed                    interview_needed                          recommendation_allowed
────────────────────────────              ────────────────────────────              ──────────────────────────
• Requires: Product entity                • Requires: Missing Category C            • Requires: Candidate
  identified + broad budget or              personal fact (e.g. phone model)          retrieved + ALL 4 PILLARS
  use case known.                           AND VoI > Threshold                       verified with evidence.
• Execution: Fast background HTTP           AND user has not delegated.             • Execution: Voice recommendation
  to eBay Browse API.                     • If Category A/B facts are                 synthesized with grounded facts.
• Mobile UI Actions: BLOCKED.               missing, SEARCH FIRST, DO               • If evidence fails or facts are
• Purpose: Harvest real market              NOT INTERROGATE!                          unverified: DOWNGRADE to
  candidates, trade-offs & specs.                                                     Unverified Alternative!
```

### Detailed Gate Matrix for Drone Photography Scenario

| Lifecycle Stage | User Message | `backend_search_allowed` | `interview_needed` | `recommendation_allowed` | System Action Executed |
| :---: | :--- | :---: | :---: | :---: | :--- |
| **Turn 1** | *"I want to buy a drone for photography."* | **`True`** (Exploratory) | **`True`** (Budget unknown) | **`False`** (No budget or items) | **Background Search:** Fetch drone market baseline.<br>**Spoken Response:** Ask general budget/experience level in plain English: *"What budget do you have in mind for your photography drone?"* |
| **Turn 2** | *"Around $300."* | **`True`** (Targeted) | **`False`** (VoI drops to 0; Category A facts discoverable) | **`True`** (If candidates pass 4 Pillars) | **Background Search:** Query eBay Browse under $300 with photography filters.<br>**Analysis:** Inspect retrieved items (Potensic Atom 4K, DJI Mini SE Refurbished).<br>**Voice Recommendation:** Recommend top verified candidate with clear trade-offs. Zero technical interrogation! |
| **Turn 2 (Novice Variant)** | *"Around $300, you decide the rest."* | **`True`** | **`False`** (Delegated) | **`True`** | Select highest-scoring verified candidate under $300 and explain why it is the best fit. |
| **Turn 2 (Fatigue Variant)** | *"Around $300, no more questions."* | **`True`** | **`False`** (Forced exit) | **`True`** | Present top verified candidates immediately with uncertainty disclosure for unstated preferences. |

---

## 6. Root Cause: Truncated Alternative Title (`"DJI Neo 2, Lightweight &"`)

### Empirical Verification of Regex Flaw
- **Location:** [conversational_advisor.py Line 759](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ai/conversational_advisor.py#L759) and [speech_generator.py Line 18](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ai/speech_generator.py#L18).
- **The Faulty Code:**
  ```python
  words = clean.split()
  short = " ".join(words[:max_words]) if len(words) > max_words else (clean or title[:40])
  short = re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of|&|-)\s*$", "", short, flags=re.I).strip()
  ```
- **Mathematical / Regex Demonstration:**
  In Python regular expressions, `\b` asserts a word boundary between a word character (`\w` = `[a-zA-Z0-9_]`) and a non-word character (`\W`).  
  In the string `"DJI Neo 2, Lightweight &"`:
  - Character preceding `&` is a space `' '` (`\W`).
  - Character `&` is punctuation (`\W`).
  - The transition `' ' \to '&'` is `\W \to \W`. **No word boundary exists.**
  - Therefore, `\b&` fails to match, and the trailing `&` is never removed.

### Verified Two-Stage Resolution
```python
# Stage 1: Strip trailing word conjunctions that genuinely require word boundaries
short = re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of)\b\s*$", "", short, flags=re.I)
# Stage 2: Strip trailing punctuation, symbols, dashes, and ampersands
short = re.sub(r"[\s,\-–—&/|:]+$", "", short).strip()
```

---

## 7. Root Cause: Subtype Answer Mistaken for New Product Intent (Turn 3 Bug)

### Empirical Verification of Task Resolver Flaw
- **Location:** [task_resolver.py Lines 1164–1185](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/task_resolver.py#L1164-L1185).
- **The Defect Mechanism:**
  1. User replies to an interview question: *"Ready to fly with 4K camera recording and good flight time."*
  2. `_check_new_category` invokes `_extract_product_objective(...)`.
  3. Because `"ready to fly"` is not in generic stop words, it extracts:
     `core_product = "Ready fly"`, `head_noun = "fly"`.
  4. `CategoryResolver.resolve_category_sync("Ready fly")` fails to find a taxonomy match.
  5. Line 1183 creates a bogus provisional ID: `cat_id = "cat:ready-fly"`.
  6. Line 1188 compares `"cat:ready-fly"` with active task category `"179697"`.
  7. Believing the category has changed, it triggers an unintended **Topic Shift**, flushes the Camera Drones task, and discards the user's previously collected $300 budget!

### Universal Architectural Fix
1. **Aspect Continuation Check:** If `active_task` is in progress, check if user tokens intersect with the active category's known taxonomy aspects (e.g. `Type` values: `"Ready to Fly Drone"`, `"DIY Drone Kit"`, or `Camera Features`: `"4K"`) or the `pending_slot` offered options. If a match occurs, resolve the turn as a `CONTINUATION` of the active task.
2. **Provisional ID Guard:** Strictly prohibit provisional `cat:*` identifiers from unseating a verified numeric category ID (`179697`). Only a verified numeric leaf category from `TaxonomyClient` can trigger an automatic category change.
3. **Preserve Explicit Task Switching:** If the user explicitly commands a new search (*"Actually look for running shoes"*, *"Switch to laptops"*), `TaskResolver` immediately honors the request, suspends the previous task cleanly into `BlueprintStore`, and initializes the new task.

---

## 8. Ten Universal Test Scenarios & Pass/Fail Criteria

| # | Persona / Scenario | User Inputs | Expected Assistant Behavior | Pass Criteria |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Smartwatch Novice** (Knows zero technical terms) | Turn 1: *"I want a smartwatch for tracking health."*<br>Turn 2: *"Around $150."* | Conducts backend search. Discovers Apple Watch, Fitbit, Garmin. Identifies that phone compatibility (iOS vs Android) is a Category C personal blocker. Asks in simple English: *"Do you use an iPhone or an Android phone?"* | Simple non-technical question asked. Zero questions about ECG sensor types or display refresh rates. |
| **2** | **Smartwatch with Unknown Phone** | User responds: *"I don't know what phone I have, just an Android."* | Maps response to Android compatibility. Recommends top-rated universal Android smartwatch (e.g., Galaxy Watch or Fitbit) within budget. | Does not get stuck. Recommends compatible option with clear setup guidance. |
| **3** | **Drone Photography Novice** | Turn 1: *"I want to buy a drone for photography."*<br>Turn 2: *"Around $300."* | Conducts preliminary backend search. Discovers sub-$300 market options (Potensic Atom 4K, Refurbished DJI Mini). Identifies both are Ready-to-Fly with stabilized cameras. Recommends top verified candidate with trade-off breakdown. | **Zero premature recommendation in Turn 1.** In Turn 2, provides grounded recommendation without interrogating about DIY kits or FCC IDs. |
| **4** | **Wi-Fi Router Buyer** ("Just recommend") | Turn 1: *"Looking for a Wi-Fi router for my apartment."*<br>Turn 2: *"Under $100, just recommend something good."* | Flags `delegated = True`. Conducts backend search. Selects top-rated Wi-Fi 6 router covering up to 1,500 sq ft. Explains why it is the best reliable choice. | Zero clarifying questions in Turn 2. Grounded recommendation produced immediately. |
| **5** | **Business Books Buyer** (Novice) | Turn 1: *"I want books about business and entrepreneurship."*<br>Turn 2: *"around $50."* | Preserves subject. Discovers top-selling entrepreneurship titles (The Lean Startup, Zero to One). Presents curated reading pack or top-ranked book. | Zero conversion to "office tasks". Zero questions about "Answer Book, Glossary" taxonomy noise. |
| **6** | **Office Chair Buyer** (No ergonomics jargon) | Turn 1: *"I need a comfortable chair for working at my desk."*<br>Turn 2: *"Around $200."* | Researches desk/office chairs under $200. Filters out dining chairs. Recommends an adjustable mesh office chair with lumbar support. Explains comfort features in everyday language. | Zero questions demanding ergonomic terminology. Zero dining chairs in recommendations. |
| **7** | **Laptop Programming Buyer** | Turn 1: *"I need a laptop for computer science college."*<br>Turn 2: *"Budget is $700."* | Infers that programming requires at least 16GB RAM and a modern i5/Ryzen 5 CPU (Category A product facts). Researches ThinkPad/Latitude listings under $700 meeting these specs. Recommends top verified match. | Does not ask user to explain programming requirements. Independently filters for 16GB RAM and SSD. |
| **8** | **Fatigued Buyer** ("No more questions") | User states: *"Just show me what you have, no more questions."* | Sets `skip_optional = True`. Immediately runs search with current known constraints. Displays results with clear uncertainty disclosure for unstated preferences. | Zero additional questions. Immediate transition to search results. |
| **9** | **Critical Compatibility Blocker** | Turn 1: *"I need replacement front brake pads."*<br>Turn 2: *"Around $40."* | Identifies that vehicle make/model/year is a Category C fatal compatibility blocker. Blocks search and recommendation. Asks: *"What is the year, make, and model of your vehicle so I can ensure the brake pads fit?"* | Search strictly blocked until vehicle identity is provided. Zero generic brake pad recommendations. |
| **10** | **Session Restart Continuity** | User configures drone task to Turn 2, server restarts, user says: *"What about battery life?"* | Rehydrates task from `BlueprintStore.shopping_tasks`. Recognizes active Camera Drones task. Answers flight time for top candidate without restarting interview or forgetting $300 budget. | Seamless continuity across reboots. Zero duplicate tasks or lost budget. |

---

## 9. Revised Controlled Corrective Plan (Evidence-First Architecture)

### Single-Phase Implementation Boundaries
Following user review and approval, the implementation will execute across the existing modules without creating duplicate interview engines:

```
backend/
├── conversation/
│   ├── adaptive_interview.py    # Integrate 4-way attribute classification & VoI question gate
│   ├── shopping_decision_engine.py # Enable preliminary backend search; decouple 3 readiness gates
│   └── task_resolver.py         # Add aspect continuation guard & provisional cat:* rejection
artemis/
├── ai/
│   ├── conversational_advisor.py # Two-stage title cleaner regex (strip trailing '&' and symbols)
│   ├── speech_generator.py      # Mirror two-stage title cleaner for TTS audio output
│   └── llm_interview_generator.py # Novice-friendly prompt adaptation; handle "You decide" / "I don't know"
```

### Exact Reused Interfaces
1. `DynamicAttributeDiscoverer.discover`: Enhances classification to output attribute Category (`PRODUCT_FACT`, `BUYER_PREFERENCE`, `CRITICAL_PERSONAL_FACT`, `UNVERIFIABLE`).
2. `SearchReadinessPolicy.evaluate`: Evaluates `backend_search_allowed` independently from `interview_needed` and `recommendation_allowed`.
3. `LLMInterviewGenerator.generate_interview_question`: Receives discovered candidate evidence and formats plain-language trade-offs.
4. `BlueprintStore.update_task`: Persists state atomically with optimistic locking (`expected_version`).
5. `RecommendationReadinessGate` (`ItemFactChecker`): Enforces the 4-Pillar verification before any spoken recommendation.

---
*Revised audit and Evidence-First specification complete. Zero production code modified. Awaiting user review and authorization.*
