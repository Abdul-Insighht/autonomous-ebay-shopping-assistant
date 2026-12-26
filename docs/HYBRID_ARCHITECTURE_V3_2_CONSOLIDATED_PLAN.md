# AUto V5.0 — Hybrid Agentic Shopping Architecture Blueprint v3.2 (Evidence-First Shopping Amendment)

**Document Type:** Consolidated Architectural Specification & Phased Execution Plan  
**Target:** AUto V5.0 Autonomous eBay Personal Shopper  
**Baseline Document:** `AUto_V5_Hybrid_Agentic_Shopping_Architecture_Blueprint_v3_1.md` (Retained as Architectural Baseline)  
**Supporting Document:** `docs/DYNAMIC_CATEGORY_ASPECT_INTERVIEW_FORENSIC_AUDIT.md` (Runtime Forensic Evidence & Novice-Friendly Analysis)  
**Date:** November 16, 2026  
**Status:** PROPOSED AMENDMENT — Awaiting Explicit Approval  
**Operating Mode:** STRICT READ-ONLY — Zero Production Code Modifications  

---

## 1. Executive Summary & Core Paradigm Shift

The runtime forensic audit (`docs/DYNAMIC_CATEGORY_ASPECT_INTERVIEW_FORENSIC_AUDIT.md`) proved that the failures observed across **Photography Drones**, **Business Books**, **Wi-Fi Routers**, and **Wooden Office Chairs** stem from an inverted conversational model: **the assistant acted like a questionnaire interrogator rather than an experienced personal shopping advisor**.

### The Core Principle: Evidence-First Shopping, Not Question-First Interrogation
1. **The User Is Not Expected to Be a Product Expert:**  
   Buyers describe what they want in natural, everyday language (e.g., *"I want a drone for photography around $300"*, *"I need a router for my apartment under $100"*, *"I want a comfortable desk chair"*). They do not know and should not be asked about raw taxonomy aspects like `DIY vs RTF`, `gimbal axis stabilization`, `FCC ID`, `router frequency bands`, or `lumbar tilt tension`.
2. **The Assistant's Responsibility Is Independent Technical Research:**  
   The assistant must independently discover category taxonomy aspects, execute authorized preliminary backend searches, retrieve marketplace evidence, analyze real-world trade-offs, and make grounded recommendations whenever sufficient information is available.
3. **Never Transfer Technical Research Responsibilities to the User:**  
   If a specification can be discovered from eBay taxonomy, item specifics, or listing descriptions, the assistant **must retrieve it**, not ask the user for it.

---

## 2. Four-Way Attribute Classification Model

For every attribute identified in the category taxonomy, user utterance, or candidate catalog, `DynamicAttributeDiscoverer` must classify it into one of four operational categories:

```
+─────────────────────────────────────────────────────────────────────────────────────────────────────────+
|                                    FOUR-WAY ATTRIBUTE CLASSIFICATION                                    |
+─────────────────────────────────────────────────────────────────────────────────────────────────────────+
                                                     │
     ┌───────────────────────┬───────────────────────┴───────────────────────┬───────────────────────┐
     ▼                       ▼                                               ▼                       ▼
[CATEGORY A]            [CATEGORY B]                                    [CATEGORY C]            [CATEGORY D]
Discoverable Product    Optional Buyer                                  Decision-Critical       Unverifiable
Fact                    Preference                                      Personal Fact           Information
────────────────────    ────────────────────                            ────────────────────    ────────────────────
• Camera Resolution     • Brand (DJI vs. Potensic)                      • Phone Model (iOS/     • Internal lens
• Flight Time           • Condition (New vs. Refurb)                      Android for watch)      coating quality
• 3-Axis Gimbal         • Extra battery bundle                          • Physical Room /       • Exact sensor
• Ready-to-Fly (RTF)    • Color / Aesthetic Finish                        Desk Dimensions         silicon batch
────────────────────    ────────────────────                            • Car Year/Make/Model   ────────────────────
AGENT INDEPENDENTLY     AGENT SELECTS SENSIBLE                          • Wrist Circumference   PRESERVE AS
DISCOVERS FROM EBAY!    DEFAULTS OR PRESENTS                            ────────────────────    "UNKNOWN". NEVER
NEVER INTERROGATE       TRADE-OFFS. DO NOT                              AGENT ASKS USER ONLY    FABRICATE OR
THE BUYER!              FORCE AN ANSWER!                                IF FATAL FIT BLOCKER!   CONVERT TO PASS!
```

### 1. Category A: Discoverable Product Fact (Assistant's Responsibility)
- **Definition:** Technical specifications, functional hardware parameters, and catalog attributes that describe the product.
- **Drone Examples:** `Camera Features` (4K HD Video Recording), `Maximum Flight Time` (31 min), `Maximum Control Range` (10 km), `Assembly Status` (Ready-to-Fly), `Weight` (<250g FAA registration limit), `Connectivity` (Wi-Fi / Remote controller).
- **Policy:** **The assistant must retrieve these facts independently from marketplace evidence.** They must never be converted into mandatory user interview questions.

### 2. Category B: Optional Buyer Preference (Sensible Defaults / Trade-offs)
- **Definition:** Subjective choices where established market standards, reputable brands, or best-value options exist within the user's budget.
- **Drone Examples:** Brand preference (DJI vs. Potensic), Condition (Brand New vs. Certified Refurbished), Extra battery bundle.
- **Policy:** **Do not force an answer.** Use available evidence to present sensible defaults (e.g. recommending a Certified Refurbished DJI or a New Potensic with full warranty) or present clear trade-offs. If the user states *"I don't know"*, *"You decide"*, *"Anything good"*, or *"Just recommend something"*, proceed immediately with evidence-backed defaults.

### 3. Category C: Decision-Critical Personal Fact (User's Exclusive Knowledge)
- **Definition:** Personal, physical, or host-compatibility facts known *only* to the user that cannot be discovered from any marketplace listing.
- **Examples:**
  - Smartwatch: *"Do you use an iPhone or an Android phone?"* (Operating system pairing blocker).
  - Furniture: *"What are the maximum dimensions of your office corner?"* (Physical space fit blocker).
  - Auto Parts: *"What is the exact year, make, and model of your vehicle?"* (Mechanical fit blocker).
  - Wearables: *"What is your wrist circumference or shoe size?"* (Sizing fit blocker).
- **Policy:** Ask a single, plain-language question **only** when this personal fact cannot be inferred and represents a fatal compatibility risk.

### 4. Category D: Unverifiable Information (Preserve Unknown)
- **Definition:** Attribute claims that cannot be verified from listing specifics or authoritative product evidence.
- **Policy:** **Preserve as UNKNOWN.** Strictly forbid hallucinating or silently flipping missing facts to `PASS`. Disclose uncertainty clearly if presenting such items as alternatives.

---

## 3. Value of Information (VoI) Question Gate

Before `AdaptiveQuestionSelector` generates any conversational question, it evaluates the **Value of Information (VoI)**:

$$\text{VoI}(q) = \Delta \text{CandidateSetEntropy}(q) \times \text{DecisionCriticality}(q) \times (1 - \text{DiscoverabilityOnMarket}(q))$$

Where:
- $\text{DiscoverabilityOnMarket}(q) = 1.0$ for all Category A discoverable facts $\implies \text{VoI}(q) = 0.0$ (**Question Blocked!**).
- $\text{DecisionCriticality}(q) = 1.0$ for Category C personal compatibility blockers $\implies \text{VoI}(q) > \text{Threshold}$ (**Question Permitted**).
- When the user utters delegation or fatigue directives (*"You decide"*, *"Just recommend something"*, *"No more questions"*, *"Show options now"*), $\text{VoI}(q)$ is forced to $0.0$, closing the interview immediately.

### Fixed Impact Scores Reassessment
eBay's Taxonomy API `aspectUsage: "RECOMMENDED"` is an indexing hint for **sellers**, not an interrogation mandate for **buyers**. `_classify_taxonomy_aspect` will no longer assign high impact scores to seller metadata (`FCC ID`, `MPN`, `Unit Type`, `Control Range`). Only true functional attributes and user-facing requirements influence candidate ranking.

---

## 4. Preliminary Backend Browse Search Architecture

To ground the assistant in reality *before* completing the interview, the architecture introduces **Preliminary Backend Browse Search**:

```
+─────────────────────────────────────────────────────────────────────────────────────────────────────────+
|                                PRELIMINARY BACKEND BROWSE SEARCH LIFECYCLE                              |
+─────────────────────────────────────────────────────────────────────────────────────────────────────────+
                                                     │
                                                     ▼
                             +───────────────────────────────────────────────+
                             | Turn 1: "I want a drone for photography."     |
                             +───────────────────────────────────────────────+
                                                     │
                                                     ▼
                             +───────────────────────────────────────────────+
                             | Preliminary Backend Search:                   |
                             | • Query: "drone photography"                  |
                             | • Fetch: 20 candidate items + refinements     |
                             | • Discover: Real market prices, brands, 4K    |
                             | • Mobile Execution: STRICTLY BLOCKED          |
                             +───────────────────────────────────────────────+
                                                     │
                                                     ▼
                             +───────────────────────────────────────────────+
                             | Grounded Clarification / Consultation:        |
                             | Assistant knows $300 is entry-level 4K.       |
                             | Asks general budget or presents trade-offs.   |
                             +───────────────────────────────────────────────+
```

### Safety & Isolation Guarantees
1. **Zero Mobile Device Execution:** Preliminary backend searches execute exclusively via background HTTPS calls to eBay Browse API (`/buy/browse/v1/item_summary/search`). No Appium/ADB commands, phone clicks, or screen interactions are dispatched.
2. **Candidate Cache Population:** Retrieved candidates and facet distributions are cached in `BlueprintStore.search_evidence` for the active `task_id`.
3. **No Premature Confident Recommendation:** Findings from preliminary search remain in memory as *working evidence*. They cannot be spoken as a confident final recommendation until the **4-Pillar Recommendation Gate** passes.

---

## 5. Three-Tier Decoupled Readiness Model

The system separates search authorization, user inquiry, and recommendation into three independent gates:

```mermaid
flowchart TD
    A["User Utterance Ingress"] --> B["State Hydration & Task Continuity\n(BlueprintStore.shopping_tasks)"]
    B --> C["Category & Taxonomy Resolution\n(CategoryResolver: 179697 Camera Drones)"]
    C --> D{"Gate 1: Preliminary Search?\nbackend_search_allowed\n(Product identified?)"}
    
    D -- "YES" --> E["Preliminary Backend Browse Search\n(Fetch 20 items, facets, price dist)\nMobile actions: BLOCKED"]
    D -- "NO" --> F["Wait for Product Entity"]
    
    E --> G{"Gate 2: Adaptive Interview?\ninterview_needed\n(Missing Category C personal fact\nAND VoI > Threshold\nAND NOT delegated?)"}
    
    G -- "YES" --> H["Adaptive Novice-Friendly Question\n(LLM phrased in plain English)\nPersist pending_slot\nEarly Return Turn"]
    
    G -- "NO" --> I{"Gate 3: Recommendation Gate?\nrecommendation_allowed\n(4 Pillars Verified on Candidates?)"}
    
    I -- "PASS" --> J["Grounded Spoken Recommendation\nItemFactChecker audits claims vs item_id\nTop verified candidate pitched"]
    
    I -- "FAIL / UNCERTAIN" --> K["Exploratory Presentation\nPresent best available alternatives\nwith explicit uncertainty disclosure"]
```

### Gate Definitions

1. **`backend_search_allowed` (Preliminary Search Readiness Gate):**  
   - *Condition:* Product entity is identified (`product` or `category_id` known).  
   - *Effect:* Fetches live marketplace candidates and facet refinements into task evidence. Mobile execution is blocked.
2. **`interview_needed` (Adaptive Interview Readiness Gate):**  
   - *Condition:* A Category C decision-critical personal fact is missing AND $\text{VoI} > \text{Threshold}$ AND user has not delegated.  
   - *Effect:* Generates a single plain-language question and pauses turn execution.
3. **`recommendation_allowed` (Recommendation Readiness Gate):**  
   - *Condition:* Candidate-specific eligibility and evidence sufficiency verified across **all 4 Pillars**:
     - **Pillar 1:** Subtype & Use-case compatibility (`ProductRelevanceValidator`).
     - **Pillar 2:** Universal Filter AST hard constraint match (`FilterASTEvaluator`).
     - **Pillar 3:** Price ceiling compliance and soft target elasticity.
     - **Pillar 4:** Authoritative evidence completeness (Price, condition, seller rating, and core specifications verified from listing details).  
   - *Effect:* Authorizes voice recommendation. If 4 Pillars fail, system presents exploratory alternatives with clear uncertainty disclosures.

---

## 6. Durable Task Continuity & Continuation Guard

### Defect Resolution in Task Resolver
In `backend/conversation/task_resolver.py`, `_check_new_category` erroneously treated answers to pending interview questions (e.g. *"Ready to fly with 4K camera..."*) as new product searches because `"ready to fly"` was extracted as `"Ready Fly"` and assigned a provisional ID (`cat:ready-fly`), destroying the active Camera Drones task.

### v3.2 Continuation Rules
1. **Aspect & Slot Continuation Guard:** If `active_task` is in progress, check if the user's utterance matches:
   - The declared `pending_slot` options.
   - Known taxonomy aspect values for the active category (e.g., `Type` values: `"Ready to Fly Drone"`, `"DIY Drone Kit"`).
   - Core specifications (`"4K"`, `"30 min"`, `"$300"`).  
   If matched, the turn is strictly resolved as a **`CONTINUATION`** of the active task.
2. **Provisional ID Guard:** Provisional `cat:*` identifiers are strictly prohibited from unseating a verified numeric category ID (`179697`).
3. **Preserve Explicit Task Switching:** If the user explicitly commands a new search (*"Actually look for shoes"*, *"Switch to laptops"*), `TaskResolver` immediately recognizes the topic shift, suspends the previous task cleanly into `BlueprintStore.shopping_tasks`, and initializes the new task.

---

## 7. Title Cleaner Regex Defect Resolution

### The Defect
In `artemis/ai/conversational_advisor.py` line 759 and `artemis/ai/speech_generator.py` line 18:
`re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of|&|-)\s*$", "", short, flags=re.I)`  
Because `&` is a non-word character (`\W`), `\b&` requires a word character (`\w`) before it. When preceded by whitespace (`\W`), the transition is `\W \to \W` (no word boundary), leaving trailing ampersands unstripped (`"DJI Neo 2, Lightweight &"`).

### Verified Two-Stage Resolution
```python
# Stage 1: Strip word-based conjunctions requiring word boundaries
short = re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of)\b\s*$", "", short, flags=re.I)
# Stage 2: Strip trailing punctuation, symbols, dashes, and ampersands
short = re.sub(r"[\s,\-–—&/|:]+$", "", short).strip()
```

---

## 8. Novice-Friendly Conversational Intelligence

### LLM Prompting Guidelines in `LLMInterviewGenerator`
- The LLM must adapt its language to the user's apparent familiarity without assuming technical expertise.
- **Prohibited:** Technical jargon questionnaires (e.g., *"Which transmission protocol, gimbal axis stabilization, and motor type do you prefer?"*).
- **Required:** Simple, goal-oriented trade-off explanations (e.g., *"With a $300 budget for photography, you can get a great compact 4K drone like the Potensic Atom or a certified refurbished DJI Mini 2, both offering around 30 minutes of flight time. Would you prefer a brand-new model or a trusted brand like DJI?"*).
- **Directives Handling:**
  - *"I don't know"* / *"You decide"* $\implies$ Sets `delegated = True`, selects evidence-backed default.
  - *"Anything good"* $\implies$ Sets `flexible = True`, selects top-rated market standard.
  - *"No more questions"* $\implies$ Sets `skip_optional = True`, transitions immediately to search results with uncertainty disclosures.

---

## 9. Ten Universal Test Scenarios & Pass/Fail Criteria

| # | Persona / Scenario | User Inputs | Expected Assistant Behavior | Pass Criteria |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Smartwatch Novice** (Knows zero technical terms) | Turn 1: *"I want a smartwatch for tracking health."*<br>Turn 2: *"Around $150."* | Conducts preliminary backend search. Discovers Apple Watch, Fitbit, Garmin. Identifies phone OS compatibility as a Category C personal fact. Asks in simple English: *"Do you use an iPhone or an Android phone?"* | Plain-language question asked. Zero questions about ECG sensors or display refresh rates. |
| **2** | **Smartwatch with Unknown Phone** | User responds: *"I don't know what phone I have, just an Android."* | Maps response to Android compatibility. Recommends top-rated universal Android smartwatch within budget. | Does not get stuck. Recommends compatible option with clear setup guidance. |
| **3** | **Drone Photography Novice** | Turn 1: *"I want to buy a drone for photography."*<br>Turn 2: *"Around $300."* | Conducts preliminary backend search. Discovers sub-$300 market options (Potensic Atom 4K, Refurbished DJI Mini). Identifies both are Ready-to-Fly with stabilized cameras. Recommends top verified candidate with trade-off breakdown. | **Zero premature recommendation in Turn 1.** In Turn 2, provides grounded recommendation without interrogating about DIY kits or FCC IDs. |
| **4** | **Wi-Fi Router Buyer** ("Just recommend") | Turn 1: *"Looking for a Wi-Fi router for my apartment."*<br>Turn 2: *"Under $100, just recommend something good."* | Flags `delegated = True`. Conducts preliminary backend search. Selects top-rated Wi-Fi 6 router covering up to 1,500 sq ft. Explains why it is the best reliable choice. | Zero clarifying questions in Turn 2. Grounded recommendation produced immediately. |
| **5** | **Business Books Buyer** (Novice) | Turn 1: *"I want books about business and entrepreneurship."*<br>Turn 2: *"around $50."* | Preserves subject. Discovers top-selling entrepreneurship titles. Presents curated reading pack or top-ranked book. | Zero conversion to "office tasks". Zero questions about "Answer Book, Glossary" taxonomy noise. |
| **6** | **Office Chair Buyer** (No ergonomics jargon) | Turn 1: *"I need a comfortable chair for working at my desk."*<br>Turn 2: *"Around $200."* | Researches desk/office chairs under $200. Filters out dining chairs. Recommends an adjustable mesh office chair with lumbar support. Explains comfort features in everyday language. | Zero questions demanding ergonomic terminology. Zero dining chairs in recommendations. |
| **7** | **Laptop Programming Buyer** | Turn 1: *"I need a laptop for computer science college."*<br>Turn 2: *"Budget is $700."* | Infers programming requirements (16GB RAM, SSD, modern CPU). Researches ThinkPad/Latitude listings under $700 meeting these specs. Recommends top verified match. | Does not ask user to explain programming requirements. Independently filters for 16GB RAM and SSD. |
| **8** | **Fatigued Buyer** ("No more questions") | User states: *"Just show me what you have, no more questions."* | Sets `skip_optional = True`. Immediately runs search with current known constraints. Displays results with clear uncertainty disclosure for unstated preferences. | Zero additional questions. Immediate transition to search results. |
| **9** | **Critical Compatibility Blocker** | Turn 1: *"I need replacement front brake pads."*<br>Turn 2: *"Around $40."* | Identifies vehicle make/model/year as a Category C fatal compatibility blocker. Blocks search and recommendation. Asks: *"What is the year, make, and model of your vehicle so I can ensure the brake pads fit?"* | Search strictly blocked until vehicle identity is provided. Zero generic brake pad recommendations. |
| **10** | **Session Restart Continuity** | User configures drone task to Turn 2, server restarts, user says: *"What about battery life?"* | Rehydrates task from `BlueprintStore.shopping_tasks`. Recognizes active Camera Drones task. Answers flight time for top candidate without restarting interview or forgetting $300 budget. | Seamless continuity across reboots. Zero duplicate tasks or lost budget. |

---

## 10. Existing Module Reuse & File-by-File Modification Plan

| Existing Module Path | Current Role | v3.2 Modifications Required | Status |
| :--- | :--- | :--- | :--- |
| `backend/conversation/adaptive_interview.py` | Attribute discovery & readiness evaluation | Integrate 4-way attribute classification (`PRODUCT_FACT`, `BUYER_PREFERENCE`, `CRITICAL_PERSONAL_FACT`, `UNVERIFIABLE`). Implement VoI question gate. Ensure `SearchReadinessPolicy.evaluate` decouples `backend_search_allowed`, `interview_needed`, and `recommendation_allowed`. | **Reused & Hardened** |
| `backend/conversation/shopping_decision_engine.py` | Decision orchestrator | Enable preliminary backend search during Stage 1. Remove hardcoded acknowledgment strings that trigger premature recommendations upon receiving budget. | **Reused & Hardened** |
| `backend/conversation/task_resolver.py` | Task resolution & intent routing | Add aspect continuation guard and reject provisional `cat:*` category switches to protect active tasks during follow-up turns. | **Reused & Hardened** |
| `artemis/ai/conversational_advisor.py` | Recommendation narrative synthesis | Implement two-stage title cleaner regex (stripping trailing `&` and symbols). Integrate novice-friendly trade-off presentation. | **Reused & Hardened** |
| `artemis/ai/speech_generator.py` | TTS speech generation | Mirror two-stage title cleaner regex for audio speech output. | **Reused & Hardened** |
| `artemis/ai/llm_interview_generator.py` | Dynamic question synthesis | Update system prompt for plain-language, novice-friendly phrasing. Handle `delegated`, `flexible`, and `skip_optional` directives cleanly. | **Reused & Hardened** |
| `backend/memory/store.py` (`BlueprintStore`) | Durable persistence store | Persist preliminary search evidence in `search_evidence` table. Maintain `taxonomy_cache` for sub-millisecond cached aspect lookups. | **Reused as-is** |

---

## 11. Final Approval Gate & Stopping Condition

> [!IMPORTANT]
> **STRICT ENFORCEMENT OF CODE FREEZE:**  
> In compliance with user instructions:
> * **ZERO production source files have been modified.**
> * **ZERO implementation code changes have been executed.**
> * **ZERO database schema migrations have been performed.**
>
> This revised blueprint (`docs/HYBRID_ARCHITECTURE_V3_2_CONSOLIDATED_PLAN.md`) and the revised audit report (`docs/DYNAMIC_CATEGORY_ASPECT_INTERVIEW_FORENSIC_AUDIT.md`) represent the complete architecture amendment incorporating the **Evidence-First, Novice-Friendly Shopping Consultation Policy**.

**STOP. Awaiting explicit user approval before beginning implementation.**
