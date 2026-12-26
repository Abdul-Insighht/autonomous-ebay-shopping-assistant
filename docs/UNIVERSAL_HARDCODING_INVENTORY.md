# Universal eBay Shopping Assistant — Complete Production Hardcoding Inventory

## 1. Executive Summary & Audit Metrics

- **Total Production `.py` Files Inspected**: **140** (`103` in `backend/`, `37` in `artemis/`).
- **Excluded Scope**: `tests/`, `scratch/`, `docs/`, generated artifacts, and third-party dependencies (strictly excluded per Rule 2).
- **Total Production Files Containing Product/Category-Specific Hardcoding (`A` or `B`)**: **27 files**
  - **19 Critical / High-Impact Files** containing `A. PRODUCT_SPECIFIC_HARDCODING` (category/product/brand/option branches that directly affect runtime interview, search readiness, query compilation, filtering, or recommendation behavior).
  - **8 Medium / Fallback Files** containing `B. CATEGORY_SPECIFIC_FALLBACK` (regex/schema fallbacks or seed registries that should defer to dynamic taxonomy/evidence first).
- **Total Production Files Verified Clean (`C. GENERIC_ENGINE_RULE` / `D. API_OR_SECURITY_CONSTANT` only)**: **113 files** (e.g., `backend/filters/predicates.py`, `backend/filters/filter_ast_Validator.py`, `backend/filters/live_discovery.py`, `backend/filters/filter_merger.py`, `backend/filters/filter_recommender.py`, `backend/filters/popular_filters.py`, `backend/filters/compatibility_resolver.py`, `backend/conversation/policy.py`, `backend/conversation/evidence_sufficiency.py`, `artemis/ebay/eligibility_gate.py`, `artemis/ai/item_fact_checker.py`, `artemis/ai/speech_generator.py`, `artemis/ebay/pills.py`, `backend/actions/*`, `backend/storage/*`, `backend/security/*`, `backend/observability/*`).
- **Production Code Modified During Audit**: **0 files** (Audit-only phase).

### Classification Legend

| Code | Classification | Policy |
| :--- | :--- | :--- |
| **A** | `PRODUCT_SPECIFIC_HARDCODING` | **Remove or dynamically replace** using eBay `TaxonomyClient`, `CategoryResolver`, `AspectDiscovery`, listing evidence, `FilterAST`, and category-independent semantic relevance. |
| **B** | `CATEGORY_SPECIFIC_FALLBACK` | **Generalize or gate** so runtime taxonomy metadata, observed listing facets, and dynamic schema discovery are primary, with category-independent fallback behavior. |
| **C** | `GENERIC_ENGINE_RULE` | **Preserve** (three-valued `MATCH`/`CONTRADICTION`/`UNKNOWN` logic, `AND`/`OR`/`NOT` operators, unit/currency normalization, catalog identifier noise filters like `MPN`/`UPC`/`GTIN`). |
| **D** | `API_OR_SECURITY_CONSTANT` | **Preserve** (eBay Browse/Taxonomy API endpoints, condition IDs `1000`–`7000`, sort enums, rate limits, timeouts, OAuth/session/DB ownership guards). |
| **E** | `TEST_FIXTURE` | **Isolate to `tests/`** (remove direct production imports of `tests.simulated_taxonomy` where live/cached taxonomy or explicit uncertainty should be used). |

---

## 2. Deep-Dive Inventory: Primary Target File (`backend/conversation/adaptive_interview.py`)

### 2.1 Module-Level Constants & Helper Dependencies (`adaptive_interview.py`)

#### Entry AI-0a: Module-Level Product/Category Regexes & `_MULTI_PURPOSE_BASE_NOUNS`
- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: Module-level constants (`_FINISH_TONE_RE`, `_ERGONOMIC_SIGNAL_RE`, `_OFFICE_SUBTYPE_SIGNAL_RE`, `_OFFICE_USE_RE`, `_HOST_COMPAT_NOUN_RE`, `_FITTED_WEARABLE_RE`, `_MULTI_PURPOSE_BASE_NOUNS`)
- **Lines**: `266–338`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - `_OFFICE_SUBTYPE_SIGNAL_RE` (277–282): hardcodes `office chair|desk chair|task chair|ergonomic chair|computer chair|executive chair|swivel chair|gaming chair|conference chair|mesh chair|drafting stool`.
  - `_HOST_COMPAT_NOUN_RE` (287–292): hardcodes `case|cover|charger|adapter|cable|mount|holder|cradle|bracket|stand|dock|strap|band|screen protector|lens|battery|cartridge|toner|filter|blade|bag|sleeve|parts?|accessories|replacement|fitment`.
  - `_FITTED_WEARABLE_RE` (293–297): hardcodes `shoes?|sneakers?|boots?|sandals?|slippers?|loafers?|heels?|cleats?|flats?|apparel|shirt|jacket|coat|pants|jeans|dress|skirt|shorts|hoodie|sweater|gloves?|belt|hat|cap|helmet|ring|watch band|wetsuit`.
  - `_MULTI_PURPOSE_BASE_NOUNS` (298–338): finite set of 37 product nouns (`chair`, `table`, `desk`, `window`, `door`, `camera`, `bike`, `drill`, `vacuum`, `monitor`, `laptop`, etc.).
- **Problem**: Any product category outside these finite regex lists fails to get subtype disambiguation, compatibility detection, or sizing detection, while products in the list trigger rigid rules.
- **Dynamic Replacement**:
  - Derive subtype ambiguity from `CategoryResolver.evaluate_category_candidates()` (multiple competing leaf categories or low leaf confidence) and taxonomy aspect presence (`Type`, `Style`, `Sub-Type`, `Product Line`).
  - Derive compatibility need from `TaxonomyClient.get_compatibility_properties()`, taxonomy aspects containing `Compatible *` / `Fitment` / `Socket` / `Mount`, or `UniversalCategoryInspector.requires_prerequisite_guidance()`.
  - Derive sizing/wearable need from taxonomy `aspectRequired` / variation aspects (`Size`, `* Size`, `Width`, `Department`) and `VariantManager`.
- **Regression Risk**: Medium — existing office chair, shoe, and auto-part tests expect subtype/compatibility/size detection to remain accurate.
- **Required Tests**: Multi-category discovery tests across unseen categories, office chairs, shoes, auto parts, camera lenses, and industrial equipment.

---

#### Entry AI-0b: `_normalize_key` Slot Alias Mapping
- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `_normalize_key`
- **Lines**: `464–537`
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK`
- **Current Hardcoding**: Maps a fixed list of computing/display/shoe/furniture aspect labels to canonical slot names (`ram`, `storage`, `processor`, `gpu`, `screen_size`, `resolution`, `refresh_rate`, `panel_type`, `size`, `shoe_width`, `department`, `finish`, `material`), then falls back to `re.sub(r"[^a-z0-9]+", "_", k).strip("_")`.
- **Problem**: Downstream gates (`InterviewReadinessGate`, `SearchReadinessGate`, `SearchReadinessPolicy`) check a hardcoded set of normalized keys (`counted_spec_keys`), ignoring dynamically normalized taxonomy keys from other categories (e.g., `wavelength`, `flow_rate`, `number_of_keys`, `scale`, `amperage`).
- **Dynamic Replacement**: Keep generic snake_case normalization and unit/synonym alignment via `backend/filters/filter_ast.py:canonical_attribute_name()`, while ensuring downstream readiness gates count **any** satisfied taxonomy/discovered product attribute or `FilterAST` condition rather than checking a fixed key set.
- **Regression Risk**: Low if existing canonical aliases (`ram`, `storage`, `size`, `material`, etc.) are preserved via `canonical_attribute_name`.
- **Required Tests**: Verify `canonical_attribute_name` compatibility and dynamic aspect key counting on calculators, musical instruments, and industrial equipment.

---

#### Entry AI-0c: `DynamicAttributeDiscoverer.extract_turn_context`
- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `DynamicAttributeDiscoverer.extract_turn_context`
- **Lines**: `807–1099`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - Lines `870–879`: Fixed `direct_k` tuple (`"ergonomics"`, `"finish"`, `"power_source"`, `"voltage"`, etc.) and special-case list merging only for `"ergonomics"` and `"features"`.
  - Lines `897–912`: Hardcoded `car_makes` (`toyota`, `honda`, `ford`, `chevrolet`, `bmw`, `mercedes`, `audi`, `nissan`, `hyundai`, `kia`, `subaru`, `mazda`, `volkswagen`, `jeep`, `ram`, `GMC`, `lexus`, `acura`, `tesla`, `volvo`, `porsche`, `dodge`) and hardcoded accessory nouns (`case`, `cover`, `lens`, `charger`, `mount`, `holder`, `adapter`, `battery`, `filter`, `brake`, `rotor`, `pad`, `wiper`, `bulb`, `part`, `accessory`).
  - Lines `914–954`: Hardcoded family-size -> `"Large Capacity"` rule, chair ergonomics (`_ERGONOMIC_SIGNAL_RE`), power-tool voltage (`12|18|20|24|36|40|60 V`), exercise-bike resistance (`magnetic|air|water|hydraulic|friction resistance`), coffee/drill subtypes (`semi-automatic|super-automatic|pod|capsule|drip|french press|hammer drill|impact driver`), and wood finish tones (`_FINISH_TONE_RE`).
  - Lines `1000–1037`: Hardcoded subtype extraction branches for office chairs (`_OFFICE_SUBTYPE_SIGNAL_RE`, `"chair" in product_name`), cameras (`mirrorless|dslr|point and shoot|action camera|camcorder`), and bikes (`recumbent|upright|spin bike|mountain bike|road bike`).
- **Problem**: Embeds domain-specific extraction rules for chairs, cars, power tools, exercise bikes, coffee makers, and cameras directly inside the interview turn-context extractor.
- **Dynamic Replacement**:
  - Extract known requirements dynamically from:
    1. `active_state["aspect_filters"]`, `active_state["raw_aspects"]`, and `active_state["requirements"]` / `FilterAST` conditions.
    2. Matching user utterance tokens against discovered `category_taxonomy` aspect names and allowed values (`TaxonomyClient` / `AspectDiscovery`) and `search_evidence.aspect_distributions`.
    3. Matching pending question `offered_options` (`pending_slot`).
    4. Category-independent numeric+unit extraction (`ProductSpecExtractor` / `predicates.py` unit normalizer) and generic compatibility pattern (`for <target model/entity>`).
- **Regression Risk**: High — multi-turn tests rely on `extract_turn_context` populating `known_requirements`, `subtype_resolved`, `intended_use`, and `budget`.
- **Required Tests**: Multi-turn context extraction tests across all 12 Part G categories + existing multi-turn regression suite.

---

### 2.2 Target Function 1: `DynamicAttributeDiscoverer._classify_taxonomy_aspect`

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `DynamicAttributeDiscoverer._classify_taxonomy_aspect`
- **Lines**: `1121–1193`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (lines `1148–1185`), `C. GENERIC_ENGINE_RULE` (lines `1138–1145` catalog identifier noise filter)
- **Current Hardcoding**:
  - Lines `1148–1156`: Uses `is_wearable` and `has_host_compat_need` flags derived from hardcoded regexes.
  - Lines `1158–1170`: Hardcodes 33 specific attribute keys (`"ram"`, `"storage"`, `"processor"`, `"gpu"`, `"screen_size"`, `"resolution"`, `"refresh_rate"`, `"panel_type"`, `"capacity"`, `"dimensions"`, `"material"`, `"finish"`, `"ergonomics"`, `"power_source"`, `"voltage"`, `"connectivity"`, `"Switch_type"`, `"sensor_type"`, `"lens_mount"`, `"frame_size"`, `"wheel_size"`, `"brake_type"`, `"resistance_type"`, `"maximum_flight_time"`, `"maximum_control_range"`, `"camera_features"`, `"gimbal"`, `"number_of_rotors"`, `"wireless_technology"`, `"maximum_wireless_data_rate"`, `"number_of_lan_ports"`, `"frequency_bands"`) and assigns hardcoded `pair_group="compute_core"` or `"display_core"`.
  - Lines `1176–1185`:
    ```python
    if key == "material" and any(k in product_low or k in category_low for k in ("chair", "table", "desk", "sofa", "jacket", "window")):
        return AttributeCategory.HIGH_VALUE, AttributeTier.HIGH_VALUE, 0.84, "material_aesthetic"
    if key == "features":
        if "chair" in product_low and any(k in intended_use_low for k in ("office", "work", "ergonomic", "gaming")):
            return AttributeCategory.HIGH_VALUE, AttributeTier.HIGH_VALUE, 0.85, "seating_comfort"
    ```
- **Problem**: Any taxonomy aspect not in the 33-key list is demoted to `OPTIONAL` (`0.58` or `0.35`), preventing dynamic high-value question selection for calculators, musical instruments, industrial equipment, collectibles, etc., while hardcoding chairs, tables, drones, and routers.
- **Dynamic Replacement**:
  - Preserve `TAXONOMY_NOISE_ASPECTS` (`mpn`, `upc`, `ean`, `isbn`, `gtin`, `country/region of manufacture`, `california prop 65 warning`, `custom bundle`, `modified item`, `unit quantity`, `unit type`, `warranty`) as `C. GENERIC_ENGINE_RULE`.
  - Classify any taxonomy aspect dynamically using:
    1. **Taxonomy Metadata Signals**: `aspectConstraint.aspectRequired`, `aspectUsage` (`RECOMMENDED` vs `OPTIONAL`), `aspectMode` (`SELECTION_ONLY` vs `FREE_TEXT`), `aspectApplicableTo` (`ITEM` vs `PRODUCT`), `aspectDataType`, and cardinality of `aspectValues`.
    2. **Evidence Distribution Signals**: Shannon entropy / coverage across `search_evidence.aspect_distributions` or `candidate_items` (via `FilterRecommender.score_aspect` / `AspectDiscovery.rank_aspects_by_Blanket`).
    3. **Semantic Role Signals (Category-Independent)**:
       - Compatibility/Fit role (`compatible`, `fitment`, `socket`, `mount`, `interface`, `connector`) -> `ESSENTIAL` when query indicates host/part relationship or taxonomy marks required.
       - Sizing/Variation role (`size`, `dimension`, `width`, `length`, `height`, `capacity`, `volume`, `weight`, `scale`) -> `ESSENTIAL` if required variation or `HIGH_VALUE` if high listing variance.
       - Subtype/Classification role (`type`, `style`, `sub_type`, `form_factor`, `configuration`) -> `ESSENTIAL` when category/subtype is broad, else `HIGH_VALUE`.
       - Core Functional/Specification role (any aspect with `aspectRequired=True`, `aspectUsage="RECOMMENDED"`, or high candidate discriminative power) -> `HIGH_VALUE` with dynamic `impact_score` in `[0.72, 0.90]` and semantic `pair_group` derived from aspect role.
- **Existing Components Reused**: `TaxonomyClient` aspect constraint metadata (`aspectRequired`, `aspectUsage`, `aspectDataType`, `aspectMode`), `FilterRecommender`, `AspectDiscovery`.
- **Regression Risk**: Medium — changes which taxonomy aspects reach `HIGH_VALUE` (`>= 0.72`) and `ESSENTIAL`.
- **Required Tests**: Unit tests verifying `_classify_taxonomy_aspect` across unseen categories (calculators, musical instruments, industrial equipment, collectibles) as well as laptops, chairs, drones, and shoes without hardcoded noun lists.

---

### 2.3 Target Function 2: `DynamicAttributeDiscoverer.discover` (and direct helper `_discover_contextual_knowledge`)

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `DynamicAttributeDiscoverer.discover` (lines `1195–1709`) and `DynamicAttributeDiscoverer._discover_contextual_knowledge` (lines `1712–2009`)
- **Lines**: `1195–2009`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  1. Lines `1291–1307`: Computes `has_host_compat_need`, `is_exact_vehicle_or_part` (`brakes|rotors|pads|filters|mats|alternators|bumpers|headlights|wipers|tires|batteries|chargers|adapters|cartridges|blades`), and `is_wearable` (`_FITTED_WEARABLE_RE`) from regex lists.
  2. Lines `1327–1344`: Computes `broad_subtype_cue` and `subtype_unresolved` using `_MULTI_PURPOSE_BASE_NOUNS` and `("camera", "chair", "window", "exercise bike", "stationary bike", "espresso", "bike", "bicycle", "table")`.
  3. Lines `1494–1524`: Injects hardcoded `product_subtype` options when `umbrella_info` is empty:
     - `"chair"` -> `["Office / Desk Chair", "Ergonomic Task Chair", "Executive Chair"]`
     - `"camera"` -> `["Mirrorless", "DSLR", "Point & Shoot", "Action Camera"]`
     - `"exercise bike"` -> `["Recumbent Bike", "Upright Bike", "Spin / Indoor Cycle"]`
  4. Lines `1527–1558`: Hardcodes `spec_keys` and `is_computing_or_tech` (`{"laptop", "notebook", "computer", "desktop", "pc", "tablet", "ipad", "smartphone", "camera", "dslr", "monitor", "gpu", "workstation"}`) to gate `use_case` discovery.
  5. Lines `1597–1603`: Hardcodes `meaningful_known_keys` set.
  6. Lines `1655–1675`: Checks `if "chair" in product_low or "table" in product_low or "desk" in product_low or "furniture" in cat_low or known.get("material"):` and injects `"finish"` with static options `["Walnut", "Oak", "Espresso", "Natural Wood"]`.
  7. Lines `1749–2009` (`_discover_contextual_knowledge`, called at line `1561`):
     - **Chairs/stools/recliners** (`1750–1788`): Injects `"ergonomics"` (`["Ergonomic + Cushioned Seat", "With Armrests", "Lumbar Support", "Swivel / Adjustable Height"]`) and `"material"` (`["Wood", "Leather", "Mesh"]`).
     - **Vehicles/parts** (`1791–1835`): Injects `"compatibility"` and `"vehicle_engine"` (`["2.0L 4-Cylinder", "1.5L Turbo", "V6 3.5L"]`).
     - **Car phone mounts** (`1836–1852`): Injects `"mounting_type"` (`["Dashboard", "Air Vent", "Windshield", "MagSafe"]`).
     - **Wearables/shoes** (`1855–1889`): Injects `"size"` and `"department"` (`["Men", "Women", "Unisex"]`).
     - **Laptops/desktops** (`1892–1918`): Injects `"ram"` (`["16 GB", "32 GB", "8 GB"]`) and `"storage"` (`["512 GB", "1 TB", "256 GB"]`).
     - **Monitors** (`1920–1941`): Injects `"screen_size"` (`["27 in", "24 in", "32 in"]`) and `"resolution"` (`["4K", "1440p", "1080p"]`).
     - **Windows** (`1944–1964`): Injects `"dimensions"` (`["36x48 in", "24x36 in", "32x54 in"]`) and `"material"` (`["Vinyl / uPVC", "Wood", "Aluminum"]`).
     - **Power tools** (`1966–1983`): Injects `"power_source"` (`["Cordless 18V/20V", "Cordless 12V", "Corded"]`).
     - **Appliances / Vacuums / Espresso** (`1985–2008`): Injects `"product_subtype"` (`["Semi-Automatic", "Super-Automatic", "Pod / Capsule"]` or `["Upright", "Stick Cordless", "Robot"]`) or `"capacity"` (`["Compact", "Standard", "Large Capacity"]`).
- **Problem**: Directly violates Parts A, B, and C. Every category listed above relies on hardcoded Python `if/elif` branches and static option arrays (`8GB/16GB/32GB`, `Wood/Leather/Mesh`, `Upright/Stick/Robot`, etc.) instead of runtime eBay taxonomy metadata and task-verified listing evidence.
- **Dynamic Replacement**:
  1. **Dynamic Category & Taxonomy Discovery (Primary Source)**:
     - Resolve category and candidate category clusters via `CategoryResolver` and `TaxonomyClient.get_item_aspects_for_category(category_id)` (cached in `active_state["taxonomy_aspects"]` / `active_state["category_taxonomy"]`).
     - When `taxonomy_aspects` is a dict (`category_taxonomy`), synthesize structured aspect entries from its keys and value lists so `discover()` always processes real taxonomy aspects even when raw `taxonomy_aspects` list was not separately populated.
     - Extract allowed values (`options`), data types (`data_type`), required flags (`aspect_required`), and provenance (`"taxonomy"`) directly from taxonomy aspects.
  2. **Task-Verified Listing Evidence (Secondary Source)**:
     - Verify task ownership (`evidence_matches_task`: matching `task_id` / `category_id` / product head token overlap) before reading `candidate_items` or `search_evidence.aspect_distributions`.
     - Populate or rank `options` using observed value frequencies from task-verified listings (`provenance="listing_evidence"`). Never invent marketplace options when neither taxonomy nor task-matched listing evidence provides values (`options=[]` -> open-ended question).
  3. **Dynamic Subtype & Category Disambiguation**:
     - Detect subtype/category ambiguity when:
       - `CategoryResolver.evaluate_category_candidates()` returns multiple competing leaf categories (`search_evidence.category_clusters`), OR
       - Taxonomy/evidence contains a high-entropy `Type` / `Style` / `Product Subtype` aspect and user query only specifies a parent category noun without a subtype value, OR
       - User's `intended_use` conflicts with or narrows a broad category (e.g., `"chair"` + `"office"` -> office/desk seating vs dining seating).
     - Source subtype `options` from `search_evidence.category_clusters` leaf names or the taxonomy `Type`/`Style` aspect values — never from hardcoded lists.
  4. **Dynamic Compatibility & Fit Discovery**:
     - Trigger `compatibility` attribute when taxonomy includes compatibility properties (`TaxonomyClient.get_compatibility_properties`) or required `Compatible Model` / `Compatible Brand` / `Fitment` aspects, or when the user query syntactically expresses a host-fit relation (`for my ...`, `replacement ...`, `fits ...`) without naming the host model/spec.
  5. **Category-Independent Semantic Fallback (`_discover_contextual_knowledge`)**:
     - When both taxonomy and listing evidence are unavailable (e.g., offline cold start before any category resolution), do **not** branch on product nouns (`chair`, `laptop`, `monitor`, `vacuum`) or inject fake options. Instead:
       - If the user query is a single broad noun with no qualifying attributes or use case, register a single open-ended `usage_context` (`"What will you mainly use this {product} for, or are there specific features you need?"`, `options=[]`, `provenance="contextual_uncertainty"`) and `budget` (`options=[]`), preserving explicit uncertainty (`unknown_preserved`).
- **Existing Components Reused**: `TaxonomyClient`, `CategoryResolver`, `AspectDiscovery`, `UniversalCategoryInspector`, `FilterRecommender`.
- **Regression Risk**: High — tests that call `DynamicAttributeDiscoverer.discover` without passing `taxonomy_aspects` or `search_evidence` must still get sensible, non-hallucinated discovery via `TaxonomyClient` / `AspectDiscovery` cache or category-independent semantic fallback.
- **Required Tests**: Part G universal category tests + unit tests verifying zero static option injection when taxonomy/evidence is empty.

---

### 2.4 Target Function 3: `AdaptiveQuestionSelector.select_next_question`

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `AdaptiveQuestionSelector.select_next_question`
- **Lines**: `2015–2130`
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK`
- **Current Hardcoding**:
  - Lines `2055–2064`:
    ```python
    _core_intent_keys = {
        "product_subtype",
        "compatibility",
        "vehicle_engine",
        "size",
        "dimensions",
        "ergonomics",
        "mounting_type",
    }
    ```
    Prioritizes a hardcoded set of slot keys ahead of `usage_context` / `use_case`.
- **Problem**: Privileges `"ergonomics"`, `"vehicle_engine"`, and `"mounting_type"` by literal name while ignoring equally critical taxonomy-discovered attributes in other categories (e.g., `lens_mount`, `instrument_key`, `voltage`, `shoe_width`, `grade`).
- **Dynamic Replacement**:
  - Prioritize candidate attributes purely by universal metadata properties:
    1. `attr.category == AttributeCategory.ESSENTIAL` or `attr.aspect_required is True`
    2. Disambiguation / compatibility / sizing tier (`attr.tier == AttributeTier.ESSENTIAL`)
    3. `attr.impact_score` (derived from taxonomy `aspectUsage` + listing entropy + buyer context relevance)
    4. Whether `usage_context` is already known (`intended_use`).
  - Preserve bundled question pairing (`pair_group`) when two top-ranked attributes share a semantic `pair_group` and neither has been asked.
- **Existing Components Reused**: `DiscoveredAttribute` (`category`, `tier`, `impact_score`, `aspect_required`, `pair_group`).
- **Regression Risk**: Low — sorting by `ESSENTIAL` tier + `aspect_required` + `impact_score` naturally keeps subtype, compatibility, and required sizing at the top.
- **Required Tests**: Question selection priority tests across diverse categories (automotive part, shoes, office chair, camera drone, calculator, musical instrument).

---

### 2.5 Target Function 4: `AdaptiveQuestionSelector._compose_question`

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `AdaptiveQuestionSelector._compose_question`
- **Lines**: `2133–2228`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - Lines `2143–2148`: Hardcodes `known.get("material")` in `ack_parts`.
  - Lines `2171–2181`: Hardcodes a book/reading regex (`books?|reading|literature|novels?|textbooks?|magazines?|audiobooks?`) and book-specific question template (`"What kind of books are you hoping to find (for example: practical guides, textbooks, or business strategy)..."`).
  - Lines `2184–2188`: Hardcodes a chair/ergonomics template:
    ```python
    if keys == {"product_subtype", "ergonomics"} or ("ergonomics" in keys and "chair" in product.lower()):
        return (
            f"{ack_prefix}To make sure I find a true office/desk {product} rather than dining chairs, "
            f"which chair style and ergonomic features do you need—such as cushioned seating, armrests, lumbar support, or swivel height?"
        )
    ```
  - Lines `2195–2196`: Hardcodes vehicle wording (`"Which exact vehicle year/make/model or host device does this {item_phrase} need to fit?"`) for all `"compatibility"` questions.
  - Lines `2198–2201`: Hardcodes footwear check (`if any(k in item_phrase.lower() for k in ("shoe", "sneaker", "footwear", "boot")):`).
  - Lines `2203–2206`: Hardcodes computing examples (`"(for example: everyday use, work, programming, or gaming)"`) for all `use_case` questions.
- **Problem**: Violates Part C and Part D by embedding category-specific question templates and fixed examples into `_compose_question`.
- **Dynamic Replacement**:
  - Build natural, buyer-friendly questions dynamically from:
    1. **Active Shopping Objective & Intended Use**: Acknowledge up to 2 known user constraints (`intended_use`, any known attribute from `known_requirements`, or `budget`) generically without hardcoding `"material"`.
    2. **Selected Attribute(s) & Validated Options**:
       - Only include example options in the question text when `primary.options` (or `secondary.options`) come from verified taxonomy or task-matched listing evidence (`provenance in {"taxonomy", "listing_evidence", "taxonomy+listing_evidence"}`).
       - If `options` is empty, ask an open-ended question using `primary.label` and `primary.description` without inventing examples.
    3. **Role-Based Product-Independent Phrasing**:
       - **Bundled pair (`secondary is not None`)**: Combine `primary.label` and `secondary.label` naturally, citing up to 3 verified options if available.
       - **Subtype / Type Disambiguation (`key == "product_subtype"` or role is subtype)**: If `intended_use` is known, reference the intended use (`f"For {intended_use}, which type of {item_phrase} are you looking for{opt_hint}?"`); otherwise ask which type/style of `{item_phrase}` they prefer.
       - **Compatibility / Fit (`key == "compatibility"` or role is compatibility)**: Ask what specific model, device, or system the `{item_phrase}` needs to fit (using verified taxonomy compatibility property names if present, e.g. `Make/Model/Year` or `Lens Mount`).
       - **Usage Context (`key in {"use_case", "usage_context"}`)**: Ask how they plan to use the `{item_phrase}` or what matters most for their needs, using verified taxonomy/evidence options if available rather than hardcoded `"programming, or gaming"`.
       - **Budget (`key == "budget"`)**: Ask if they have a target price range or maximum budget in mind.
       - **Any Discovered Attribute**: Ask naturally about `primary.label.lower()` for the `{item_phrase}`, including `opt_hint` only when verified options exist.
- **Existing Components Reused**: `DiscoveredAttribute` (`label`, `options`, `provenance`, `description`), `turn_context` (`product`, `intended_use`, `known_requirements`, `budget`).
- **Regression Risk**: Medium — tests asserting natural question strings and absence of raw schema keys or unverified options.
- **Required Tests**: Question generation tests across books, office chairs, laptops, auto parts, shoes, calculators, and unseen categories.

---

### 2.6 Target Function 5: `InterviewReadinessGate.evaluate_with_context`

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `InterviewReadinessGate.evaluate_with_context`
- **Lines**: `2256–2415`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - Lines `2269–2275`: Hardcodes `counted_spec_keys` (`"ram"`, `"storage"`, `"processor"`, `"gpu"`, `"screen_size"`, `"resolution"`, `"refresh_rate"`, `"panel_type"`, `"size"`, `"dimensions"`, `"capacity"`, `"material"`, `"finish"`, `"ergonomics"`, `"power_source"`, `"voltage"`, `"compatibility"`, `"vehicle_engine"`, `"mounting_type"`, `"switch_type"`, `"lens_mount"`, `"frame_size"`, `"wheel_size"`, `"resistance_type"`, `"rooms"`, `"device_count"`).
  - Lines `2331–2335`: Hardcodes `is_appliance_discovery = bool(has_capacity_or_use_case and any(w in p_low or w in c_low for w in ("washing", "washer", "dryer", "dishwasher", "appliance")))` to suppress asking budget on appliances.
  - Lines `2344 & 2350`: Uses fixed `specificity_count < 4` threshold.
  - Lines `2375–2381`: Hardcodes `already_gave_optional_or_model = bool(... or (known.get("brand") and (known.get("ram") or known.get("storage") or known.get("processor"))))` (laptop-specific check!).
- **Problem**: Violates Part E (Universal Search Readiness). Attributes from any category outside `counted_spec_keys` are not counted as known specifications, causing unnecessary interrogation on calculators, musical instruments, collectibles, etc., while special-casing laptops and washing machines.
- **Dynamic Replacement**:
  - Compute known specification coverage dynamically from **all** non-internal keys in `known_requirements` (excluding internal flags like `subtype_resolved`), plus any satisfied `discovered_attributes` (`status in {"answered", "known"}`), plus `intended_use` and `budget`.
  - Evaluate readiness based on universal signals:
    1. **Clear Product Intent**: Is a concrete product objective identified (`product_clear` and no unresolved `ESSENTIAL` subtype/category ambiguity)?
    2. **Critical Compatibility / Fit**: Are any `ESSENTIAL` attributes (`aspect_required` / compatibility / required sizing) still missing and unasked?
    3. **Buyer Delegation / Impatience**: Did the buyer delegate (`delegated`, `impatient`, `user_requested_immediate_search`)?
    4. **Sufficient Buyer Preferences / Material Value of Next Question**:
       - If the buyer already provided clear product intent plus meaningful narrowing constraints (e.g., specific model, or `>= 2` domain/taxonomy constraints, or `intended_use` + at least 1 key attribute/budget) and no `ESSENTIAL` compatibility/subtype attribute is missing, do not force extra questions just to hit a static count of 4.
       - Only ask an additional question when an unasked `ESSENTIAL` or high-impact (`impact_score >= 0.78`) attribute will materially narrow a broad candidate space.
  - Keep diagnostic `reason` codes internal and never expose raw attribute keys in user-facing fields.
- **Existing Components Reused**: `DiscoveredAttribute`, `TurnContext`, `SearchReadinessGate`.
- **Regression Risk**: High — directly controls when the interview asks a question vs proceeds to search.
- **Required Tests**: Readiness gate unit and integration tests for broad queries (`"laptop"`, `"chair"`, `"brake pads"`), specific queries (`"TI-84 Plus graphing calculator"`, `"Dell XPS 15 16GB RAM 512GB SSD"`, `" Bosch dishwasher large capacity"`), and delegated queries (`"you choose"`).

---

### 2.7 Target Function 6: `SearchReadinessGate.evaluate_with_context`

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `SearchReadinessGate.evaluate_with_context`
- **Lines**: `2447–2555`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` & **Part F Schema Leakage**
- **Current Hardcoding**:
  - Lines `2463–2481`: Duplicates the hardcoded `counted_spec_keys` set and fixed `specificity_count < 4` threshold.
  - Lines `2484–2493`:
    ```python
    if any(w in p_low for w in ("chair", "table", "bag")) and not ctx.get("subtype_resolved"):
        return SearchReadinessDecision(
            outcome=ReadinessOutcome.CONTINUE_INTERVIEW, ...
        )
    ```
    Hardcodes `"chair"`, `"table"`, `"bag"` instead of checking whether an `ESSENTIAL` `product_subtype` / category disambiguation attribute is unresolved.
  - Lines `2506–2514` & `2539–2547`:
    ```python
    unspec = ", ".join(missing_essential + non_budget_hv_missing)
    return SearchReadinessDecision(
        ...
        uncertainty_disclosure=f"Proceeding based on user delegation; unspecified attributes ({unspec}) remain open.",
    )
    ```
    and:
    ```python
    unspec = ", ".join(unasked_hv[:3])
    disclosure = (
        f"Searching with current specifications; {unspec} not yet specified."
        if unspec else None
    )
    ```
    **Violates Part F (Prevent Internal Schema Leakage)**: `missing_essential`, `non_budget_hv_missing`, and `unasked_hv` contain raw internal snake_case schema keys (e.g. `product_subtype`, `usage_context`, `vehicle_engine`, `ram`), which get copied into `search_plan_speech` / `uncertainty_disclosure` and spoken/displayed directly to the user in `pipeline.py` (line `4161`)!
- **Problem**: Hardcodes `"chair", "table", "bag"`, relies on fixed spec key lists, and leaks internal snake_case attribute identifiers into user-facing responses.
- **Dynamic Replacement**:
  - Replace the `"chair", "table", "bag"` check with a universal check: if any discovered `ESSENTIAL` attribute representing subtype/category disambiguation (`key == "product_subtype"` or `tier == AttributeTier.ESSENTIAL` with `status == "missing"`) is unresolved and the user has not explicitly forced immediate search, return `CONTINUE_INTERVIEW`.
  - Compute specification coverage dynamically from all known user constraints and discovered attributes (matching `InterviewReadinessGate`).
  - Sanitize `uncertainty_disclosure` so it **never** interpolates raw internal snake_case keys (`missing_essential`, `unasked_hv`). Instead, use natural human-readable labels (`attr.label.lower()`) only when a critical compatibility/fit factor was skipped by user delegation (e.g., `"I'll search using your current preferences; you can narrow down options like size or compatibility once you see the listings."`), or leave `uncertainty_disclosure=None` for normal searches while keeping raw keys strictly in developer logs / internal diagnostics.
- **Existing Components Reused**: `InterviewReadinessGate`, `DiscoveredAttribute.label`.
- **Regression Risk**: Medium — verify tests that check `SearchReadinessDecision.outcome` and ensure no test expects raw snake_case keys in user-facing speech.
- **Required Tests**: Part F schema-leakage regression test + Part E search readiness tests.

---

### 2.8 Target Function 7: `SearchReadinessPolicy.evaluate` (and `RecommendationReadinessGate.evaluate`)

- **File**: `backend/conversation/adaptive_interview.py`
- **Function**: `SearchReadinessPolicy.evaluate` (lines `2673–2781`) and `RecommendationReadinessGate.evaluate` (lines `2564–2668`)
- **Lines**: `2564–2781`
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK` (`SearchReadinessPolicy.evaluate` lines `2707–2738`) and **Part F Schema Leakage** (`RecommendationReadinessGate.evaluate` lines `2635–2637`)
- **Current Hardcoding**:
  - In `SearchReadinessPolicy.evaluate` (lines `2707–2738`): Duplicates hardcoded `counted_spec_keys` (`"ram"`, `"storage"`, `"processor"`, `"gpu"`, `"ergonomics"`, `"rooms"`, `"device_count"`, etc.) and fixed `specificity_count >= 2` / `>= 3` thresholds to decide `can_recommend` when `candidate_items` is empty.
  - In `RecommendationReadinessGate.evaluate` (lines `2635–2637`):
    ```python
    unk_desc = ", ".join(k.replace("pillar", "").replace("_", " ").strip() for k in unk_pillars)
    disclosure = (
        f"Showing tentative matches; verification incomplete for: {unk_desc}."
        if unk_pillars else None
    )
    ```
    **Violates Part F**: `k.replace("pillar", "").replace("_", " ").strip()` turns `"pillar1_subtype_compatibility"` into `"1 subtype compatibility"` and `"pillar4_evidence_completeness"` into `"4 evidence completeness"`, which is appended to user-facing `speech_response` in `pipeline.py` line `4161`!
- **Problem**: Leaks internal pillar numbering (`"1 subtype compatibility"`, `"4 evidence completeness"`) into user-facing responses and uses a computing/furniture-biased key list when evaluating pre-retrieval recommendation eligibility.
- **Dynamic Replacement**:
  - In `SearchReadinessPolicy.evaluate`: Compute known constraint specificity dynamically across all user-supplied requirements/aspects (`known_requirements`, `aspect_filters`, `requirements`, `intended_use`, `budget`), keeping backend search readiness (`can_search_backend`) decoupled from recommendation eligibility (`can_recommend`).
  - In `RecommendationReadinessGate.evaluate`: Keep `pillar_verdicts` in the internal `RecommendationReadinessDecision` dictionary for developer diagnostics/tests, but format `uncertainty_disclosure` in natural buyer language (e.g., `"Some listing details could not be fully verified from the summary data, so please review the item specifics before purchasing."`) without raw pillar numbers or internal key names.
- **Existing Components Reused**: `RecommendationReadinessGate`, `InterviewReadinessGate`, `SearchReadinessGate`.
- **Regression Risk**: Low — internal `pillar_verdicts` dict keys remain intact while `uncertainty_disclosure` becomes natural English.
- **Required Tests**: Verify `SearchReadinessPolicy.evaluate` and `RecommendationReadinessGate.evaluate` across unseen categories and verify zero pillar-key leakage in user-facing responses.

---

## 3. Repository-Wide Production Hardcoding Inventory (`backend/` & `artemis/`)

Below is the complete inventory of all other production modules across the 11 pipeline stages that contain `A. PRODUCT_SPECIFIC_HARDCODING` or `B. CATEGORY_SPECIFIC_FALLBACK`.

### Stage 1 & 2: Intent & Task Resolution (`backend/conversation/`, `backend/intent/`, `artemis/gateway/`, `artemis/memory/`)

#### Entry SDE-1: `backend/conversation/shopping_decision_engine.py`
- **File**: `backend/conversation/shopping_decision_engine.py`
- **Functions**:
  1. `ShoppingDecisionEngine.COMMODITY_PATTERNS` & `COMPATIBILITY_CRITICAL_PATTERNS` (`lines 83–94`)
  2. `ShoppingDecisionEngine.calculate_attribute_priority` (`lines 120–145`)
  3. `ShoppingDecisionEngine.extract_generic_model` (`lines 148–202`)
  4. `ShoppingDecisionEngine.extract_use_case_intent` (`lines 291–374`)
  5. `ShoppingDecisionEngine.evaluate_decision` (`lines 422–900`, specifically `568–626`, `690–703`, `734–762`, `845`)
- **Lines**: `83–94`, `120–202`, `291–374`, `568–762`, `845`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - `COMMODITY_PATTERNS` (`83–88`) & `COMPATIBILITY_CRITICAL_PATTERNS` (`91–94`): finite regexes for batteries/cables/books vs auto parts/ink/cases.
  - `calculate_attribute_priority` (`127–134`): regexes for `shoe|sneaker|boot|ring|cloth|dress` and `brake|auto|vehicle|part|bag|sleeve`.
  - `evaluate_decision`:
    - Lines `568–580`: Hardcodes `"chair"` + `office|work|desk|study|computer|ergonomic` -> `"office chair"`.
    - Lines `584–605`: Hardcodes regex extraction for `ram`, `storage`, `gpu`.
    - Lines `611–615`: Hardcodes a 24-brand tuple (`hp`, `dell`, `lenovo`, `apple`, `asus`, `acer`, `msi`, `samsung`, `lg`, `sony`, `bose`, `nike`, `adidas`, `puma`, `new balance`, `asics`, `dyson`, `shark`, `canon`, `nikon`, `fujifilm`, `garmin`, `dewalt`, `makita`, `milwaukee`, `bosch`, `kitchenaid`, `breville`, `nintendo`, `playstation`, `xbox`).
    - Lines `620–625`: Hardcodes AC tonnage/BTU regex.
    - Lines `690–703`: Hardcodes `if schema_key == "home window" and turns_asked == 1:` to ask a hardcoded window dimensions & frame material question (`36x48 in, 24x36 in, Vinyl, Wood, or Aluminum`).
    - Lines `734–762` & `845`: Hardcodes `is_laptop = bool(schema_key == "laptop" or "laptop" in product_category.lower())` to inject a laptop-only refurbished vs new condition comparison and workload question.
- **Problem**: Duplicates interview logic with category-specific branches for laptops, home windows, office chairs, and a 24-brand list.
- **Dynamic Replacement**: Delegate attribute discovery, question selection, and readiness evaluation cleanly to `DynamicAttributeDiscoverer`, `AdaptiveQuestionSelector`, and `SearchReadinessGate`; extract brands dynamically via `TaxonomyClient` / `AspectDiscovery` and `search_evidence.popular_brands`; replace laptop-only condition advice with a category-independent budget-vs-condition trade-off check driven by `search_evidence.price_histogram`.
- **Regression Risk**: High — `ShoppingDecisionEngine.evaluate_decision` is called directly by `pipeline.py` line `1332`.
- **Required Tests**: Full decision engine test suite + Part G category tests.

---

#### Entry TR-1: `backend/conversation/task_resolver.py`
- **File**: `backend/conversation/task_resolver.py`
- **Functions**:
  1. Module-level keyword sets: `KNOWN_BRANDS`, `MATERIAL_KEYWORDS`, `COLOR_KEYWORDS`, `BROAD_MULTI_SUBTYPE_NOUNS`, `GENERIC_PRODUCT_HEADS`, `FEATURE_KEYWORDS` (`lines 166–210`)
  2. `TaskSwitchResolver._extract_product_objective` (`lines 620–825`)
  3. `TaskSwitchResolver._extract_simple_specs` (`lines 1556–1756`)
- **Lines**: `166–210`, `684–815`, `1556–1756`
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK` (lines `166–210`), `A. PRODUCT_SPECIFIC_HARDCODING` (lines `684–815`, `1556–1756`)
- **Current Hardcoding**:
  - `_extract_product_objective` (`684–815`): Hardcodes car make regex (`toyota|honda|...`), GPU regex (`rtx|gtx|radeon|rx`), RAM/SSD stripping, and chair subtype promotion (`office chair`, `dining chair`, `gaming chair`).
  - `_extract_simple_specs` (`1556–1756`): Hardcodes regexes for RAM, storage, screen size, resolution, refresh rate, GPU, processor, ergonomic chair features, wood finish tones, power tool voltages, and car fitment.
- **Problem**: Task switching and task-state requirement extraction rely on fixed category tokens instead of consulting active task taxonomy aspects and generic unit/aspect extraction.
- **Dynamic Replacement**: Use `CategoryResolver` divergence + active task's `category_taxonomy` / `FilterAST` attributes to distinguish refinements on the current product from a topic switch to a new product category.
- **Regression Risk**: High — task switching and multi-turn task isolation depend on `TaskSwitchResolver`.
- **Required Tests**: Multi-turn task-switch and task-isolation regression tests.

---

#### Entry CI-1: `backend/conversation/category_inspector.py`
- **File**: `backend/conversation/category_inspector.py`
- **Functions**:
  1. `UniversalCategoryInspector.COMPATIBILITY_CATEGORY_RULES` (`lines 15–80`)
  2. `UniversalCategoryInspector.UMBRELLA_ACTIVITY_RULES` (`lines 96–155`)
  3. `UniversalCategoryInspector.requires_prerequisite_guidance` (`lines 254–414`)
- **Lines**: `15–155`, `254–414`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (lines `15–155`), `C. GENERIC_ENGINE_RULE` (lines `315–410` dynamic taxonomy grounding)
- **Current Hardcoding**: Hardcodes 6 compatibility categories (`laptop bag`, `shoes`, `coffee maker`, `tent`, `toaster`, `microwave`) and 6 umbrella activities (`badminton`, `tennis`, `camping`, `scuba diving`, `cricket`, `woodworking`) with static questions and chips before reaching the universal dynamic taxonomy block at lines `315–410`.
- **Problem**: Static dictionaries override dynamic taxonomy discovery for those 12 terms and fail to generalize to other activities or compatibility-dependent products.
- **Dynamic Replacement**: Use the existing dynamic taxonomy grounding block (`lines 315–410`) and `CategoryResolver.evaluate_category_candidates()` as primary instead of matching `COMPATIBILITY_CATEGORY_RULES` and `UMBRELLA_ACTIVITY_RULES`.
- **Regression Risk**: Medium.
- **Required Tests**: Umbrella activity and prerequisite fit tests.

---

#### Entry PD-1: `backend/conversation/preference_discovery.py`
- **File**: `backend/conversation/preference_discovery.py`
- **Functions**:
  1. `CONSUMABLE_FAST_CATEGORIES` & `CATEGORY_PREFERENCE_SCHEMAS` (`lines 37–268`)
  2. `PreferenceDiscoveryEngine.match_category_schema` (`lines 271–302`)
  3. `PreferenceDiscoveryEngine.extract_known_preferences` (`lines 368–596`)
  4. `PreferenceDiscoveryEngine.analyze_preferences` (`lines 740–815`)
  5. `PreferenceDiscoveryEngine.build_discovery_turn` (`lines 818–940`)
- **Lines**: `37–302`, `368–596`, `761–766`, `837–885`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - `CATEGORY_PREFERENCE_SCHEMAS` (`45–268`): Hardcodes 11 product schemas (`dining table`, `smartwatch`, `laptop`, `sofa`, `camera`, `running shoes`, `refrigerator`, `headphones`, `bicycle`, `power drill`, `home window`) with static slots, questions, and chips.
  - `analyze_preferences` (`761–766`) & `build_discovery_turn` (`837–885`): Hardcodes `schema_key == "home window"` fallback speech.
- **Problem**: Legacy static schema dictionary for 11 categories.
- **Dynamic Replacement**: Route preference discovery through `DynamicAttributeDiscoverer.discover()` and `TaxonomyClient` aspects so any category dynamically builds its preference slots from live/cached taxonomy and listing evidence.
- **Regression Risk**: Medium.
- **Required Tests**: Preference discovery unit tests across seen and unseen categories.

---

#### Entry GD-1: `backend/conversation/guidance.py`
- **File**: `backend/conversation/guidance.py`
- **Functions**:
  1. `FOOD_PANTRY_WORDS` (`line 28`)
  2. `POPULAR_CATEGORY_BRANDS` (`lines 130–159`)
  3. `get_aspect_inquiry_guidance` (`lines 162–259`)
- **Lines**: `28`, `130–259`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**: `POPULAR_CATEGORY_BRANDS` hardcodes brand lists for 25 categories, and lines `208–216` fall back to `POPULAR_CATEGORY_BRANDS["laptop"]` (`["Dell", "HP", "Lenovo", "Apple", "ASUS"]`) when the category is `"Laptops", "Headphones", "Vacuum Cleaners", "Monitors"`.
- **Problem**: Returns laptop brands for headphones/vacuums/monitors if evidence is empty, and relies on a 25-category static brand dictionary.
- **Dynamic Replacement**: Query `search_evidence.popular_brands`, `candidate_items` brand facets, and `AspectDiscovery.get_category_aspect_values_sync(category_id, "Brand")`. If none are available, state honestly that brand distribution requires running a category search first rather than inventing brands from another category.
- **Regression Risk**: Low.
- **Required Tests**: Brand/aspect inquiry tests across arbitrary categories.

---

#### Entry INT-1: `backend/conversation/interpreter.py`, `backend/conversation/references.py`, `backend/intent/constraint_normalizer.py`, `backend/intent/followup_merger.py`
- **File**:
  - `backend/conversation/interpreter.py` (`lines 102`, `126`, `174–180`)
  - `backend/conversation/references.py` (`lines 96–101`, `185–193`)
  - `backend/intent/constraint_normalizer.py` (`lines 75–85`)
  - `backend/intent/followup_merger.py` (`lines 11–20`, `40–48`)
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK`
- **Current Hardcoding**:
  - `interpreter.py`: `SPEC_WORDS` and refinement regexes list computing/chair/wood terms (`gpu`, `ram`, `ssd`, `ergonomic`, `lumbar`, `walnut`).
  - `references.py`: `CATEGORY_WORDS` (`96–101`) and `stop` (`185–193`) list 20 common product nouns, though line `103` already dynamically adds `state.get("product_category")` and `state.get("search_query")` tokens.
  - `constraint_normalizer.py` & `followup_merger.py`: Special-cases `shoe_size`, `ram`, `ssd`, `screen_size` before falling back to generic `aspect_filters` preservation (`lines 100–102`).
- **Problem**: Refinement detection in `interpreter.py` can miss attribute refinements in non-computing/non-furniture categories if the attribute name is not in `SPEC_WORDS`.
- **Dynamic Replacement**: Check active state's `category_taxonomy` keys, `discovered_attributes`, and `pending_slot` options dynamically in `interpreter.py` alongside generic unit/aspect patterns.
- **Regression Risk**: Low.
- **Required Tests**: Multi-turn refinement interpretation tests across unseen categories.

---

#### Entry TC-1: `artemis/gateway/turn_classifier.py` & `artemis/memory/multi_turn_merger.py`
- **File**:
  - `artemis/gateway/turn_classifier.py` (`lines 19–98`, `185`, `277`, `301`)
  - `artemis/memory/multi_turn_merger.py` (`lines 267–286`, `363–368`, `518–536`, `807–851`, `1129–1148`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (`PRODUCT_CATEGORY_DEFINITIONS` in `turn_classifier.py`), `B. CATEGORY_SPECIFIC_FALLBACK` (`multi_turn_merger.py`)
- **Current Hardcoding**:
  - `turn_classifier.py`: `PRODUCT_CATEGORY_DEFINITIONS` (`19–98`) hardcodes 44 categories; `KNOWN_BRANDS` (`185`) and `USE_CASES` (`301`) are static lists.
  - `multi_turn_merger.py`: `COMMON_PRODUCT_NOUNS` (`518–536`), `KNOWN_ENTITIES` (`363–368`), and variant extractors (`807–851`) hardcode RAM/Storage/Size/Color patterns (though lines `759–769` and `1154–1161` already use `VariantManager` and `CategoryResolver.resolve_category_sync`!).
- **Problem**: `TurnClassifier.extract_product_category` prioritizes 44 hardcoded categories before falling back to generic noun phrase extraction.
- **Dynamic Replacement**: Use `CategoryResolver` + generic syntactic product-head extraction so any eBay category is recognized uniformly without a 44-category dictionary.
- **Regression Risk**: Medium.
- **Required Tests**: Turn classification and multi-turn merger tests for unseen categories.

---

#### Entry PIPE-1: `artemis/gateway/pipeline.py`
- **File**: `artemis/gateway/pipeline.py`
- **Functions**: `_execute_full_pipeline_inner`
- **Lines**: `1388–1396`, `1473–1476`, `3295–3366`, `3419`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - Lines `1388–1396`: Hardcodes `if str(active_state.get("product_subtype") or "").lower() == "office chair": saved_prod = "wooden office chair" if "wood" in ... else "office chair"`.
  - Lines `1473–1476`: Hardcodes `for w in ("chair", "table", "desk", "window", "bike")` to block preliminary background search.
  - Lines `3295–3366`: Hardcodes `wood|wooden|plastic|mesh|leather|metal|fabric|oak|walnut` for `"never mind"` relaxation and `comfortable|ergonomic|cushioned|lumbar` for soft preferences.
- **Problem**: Embeds office chair and wood furniture rules directly into the gateway pipeline orchestrator.
- **Dynamic Replacement**:
  - For `saved_prod` (1388–1396): Dynamically combine resolved `product_subtype` with `search_query` for **any** category when `subtype_resolved` is true.
  - For preliminary search deferral (1473–1476): Rely on the universal `active_state.get("subtype_unresolved")` / `active_state.get("search_allowed") is False` flags from `SearchReadinessGate` rather than checking `("chair", "table", "desk", "window", "bike")`.
  - For `"never mind <attribute>"` relaxation (3295–3363): Resolve the relaxed attribute dynamically against `active_state["aspect_filters"]` / `filter_ast` attributes rather than hardcoding `"material"` and wood words.
- **Regression Risk**: Medium.
- **Required Tests**: Multi-turn office chair relaxation test + general attribute relaxation tests.

---

### Stage 3 & 4: Category Resolution, Taxonomy & Filter Compilation (`backend/ebay/`, `backend/filters/`, `artemis/ebay/`)

#### Entry CR-1: `backend/ebay/category_resolver.py` & `backend/ebay/taxonomy_client.py`
- **File**:
  - `backend/ebay/category_resolver.py` (`lines 21–49`, `140–152`, `218–230`)
  - `backend/ebay/taxonomy_client.py` (`lines 13–25`, `175–185`, `216–220`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (`AMBIGUOUS_PRODUCT_INTENTS["window"]` in `category_resolver.py`), `E. TEST_FIXTURE` (`OFFLINE_TAXONOMY_ASPECTS` imported from `tests.simulated_taxonomy` in `taxonomy_client.py`)
- **Current Hardcoding**:
  - `category_resolver.py` (`21–49`): `AMBIGUOUS_PRODUCT_INTENTS` hardcodes only `"window"` (Home Windows `63897` vs Computer Software `18793` vs Auto Glass `33684`).
  - `taxonomy_client.py` (`13–25`): Imports `OFFLINE_TAXONOMY_ASPECTS` and `OFFLINE_CATEGORY_SUGGESTIONS` from `tests.simulated_taxonomy` as an offline fallback.
- **Problem**: `AMBIGUOUS_PRODUCT_INTENTS` only disambiguates `"window"` via a static dict, whereas `evaluate_category_candidates` (lines `205–285`) already has a general multi-branch category disambiguation algorithm! And production `taxonomy_client.py` imports from `tests/`.
- **Dynamic Replacement**: Use `evaluate_category_candidates` across competing top-level taxonomy branches for any ambiguous query term, and keep simulated taxonomy fixtures scoped to test/offline simulation mode rather than masquerading as live taxonomy.
- **Regression Risk**: Medium.
- **Required Tests**: Category disambiguation tests (including `"window"`, `"mouse"`, `"filter"`, `"adapter"`).

---

#### Entry QR-1: `backend/ebay/query_relaxation.py` & `backend/ebay/aspect_compiler.py`
- **File**:
  - `backend/ebay/query_relaxation.py` (`lines 17–19`)
  - `backend/ebay/aspect_compiler.py` (`lines 77–161`, `176–222`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (`query_relaxation.py`), `B. CATEGORY_SPECIFIC_FALLBACK` (`aspect_compiler.py`)
- **Current Hardcoding**:
  - `query_relaxation.py` (`17–19`): `VARIANT_TRIM_PATTERNS` hardcodes Dyson vacuum trims (`r"\b(absolute\s+animal|animal|complete\s+clean|total\s+clean|fluffy|origin|motorhead|ball|v\d+\s+animal)\b"`).
  - `backend/ebay/aspect_compiler.py` (`88`): Specifically excludes `"26 in"` when grounding Screen Size (`if v_str.lower() != "26 in"`).
- **Problem**: Dyson-specific regex in generic query relaxation and arbitrary `"26 in"` exclusion in aspect compilation.
- **Dynamic Replacement**: Strip non-head modifier tokens that are not in the resolved category name or mandatory `FilterAST` predicates; remove the `"26 in"` special-case exclusion.
- **Regression Risk**: Low.
- **Required Tests**: Query relaxation and aspect compiler unit tests.

---

#### Entry RP-1: `backend/filters/runtime_policy.py`, `backend/filters/filter_relationship_engine.py`, `backend/filters/registry_store.py`, `backend/filters/filter_relational_mapper.py`
- **File**:
  - `backend/filters/runtime_policy.py` (`lines 35–36`, `51–65`, `106–113`)
  - `backend/filters/filter_relationship_engine.py` (`lines 102–118`, `340–346`)
  - `backend/filters/registry_store.py` (`lines 1465–1509`)
  - `backend/filters/filter_relational_mapper.py` (`lines 179–185`, `271–300`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (`runtime_policy.py`), `B. CATEGORY_SPECIFIC_FALLBACK` (`filter_relationship_engine.py`, `registry_store.py`, `filter_relational_mapper.py`)
- **Current Hardcoding**:
  - `runtime_policy.py`: Hardcodes `is_phone_like`, `is_laptop_like`, and category IDs `"11071"` (TVs) and `"80053"` (Monitors) to map `Resolution` -> `Maximum Resolution` and `SSD Capacity` -> `Storage Capacity`.
  - `filter_relationship_engine.py`: `CATEGORY_APPLICABILITY` (`102–118`) hardcodes 15 category IDs (`9355`, `93427`, `177`, `6030`, `178893`, `31388`, `112529`, `139971`, `171485`, `3858`, `631`, `14324`, `1059`, `11450`, `27386`) and `rule_hierarchy_descendant` (`340–346`) hardcodes 5 parent->child category ID pairs.
- **Problem**: `runtime_policy.py` only normalizes aspect names for phones, laptops, TVs (`11071`), and monitors (`80053`) instead of consulting the category's actual `TaxonomyClient` aspect names.
- **Dynamic Replacement**: In `runtime_policy.canonical_aspects()`, match candidate aspect keys against the resolved category's `TaxonomyClient.get_item_aspects_for_category(category_id)` aspect names (and `SearchResolver`) dynamically for **any** category ID. In `filter_relationship_engine.py`, consult dynamic taxonomy aspect applicability whenever `category_id` is not in the baseline seed map.
- **Regression Risk**: Medium.
- **Required Tests**: Aspect canonicalization tests across monitors, TVs, laptops, phones, and unseen categories.

---

#### Entry DE-1: `backend/filters/declarative_engine.py`, `backend/filters/filter_ast.py`, `backend/filters/search_resolver.py`
- **File**:
  - `backend/filters/declarative_engine.py` (`lines 243–282`, `318`, `331–345`, `423–455`)
  - `backend/filters/filter_ast.py` (`lines 468–488`, `687–815`)
  - `backend/filters/search_resolver.py` (`lines 13–112`)
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK`
- **Current Hardcoding**:
  - `declarative_engine.py`: `enrich_product_query` hardcodes `"window"` -> `"home window"` and `"door"` -> `"entry door"`; `clean_product_query` strips a list of spec phrases (`80 plus gold`, `weighted keys`, `with steamer`, etc.).
  - `filter_ast.py`: `_KNOWN_AST_BRANDS` (`468–475`), `_KNOWN_MATERIALS` (`477–483`), `_KNOWN_COLORS` (`485–488`), and regexes in `_parse_atom_expressions` (`687–815`) for RAM, storage, GPU, CPU, refresh rate, panel, resolution, screen size, plus a generic `<attr>: <val>` parser.
  - `search_resolver.py`: Maps domain concepts (`steamer`, `numberofkeys`, `scent`, `woofersize`, `80plus`) to taxonomy aspect names before running a generic token-overlap matcher (`lines 82–112`).
- **Problem**: `enrich_product_query` mutates bare `"window"` into `"home window"` even before disambiguation!
- **Dynamic Replacement**: Remove the premature `"window" -> "home window"` mutation in `enrich_product_query` when subtype/category is not yet resolved; allow `filter_ast.py` to accept dynamic taxonomy aspect names and values from context alongside its baseline unit/comparison parsers.
- **Regression Risk**: Medium — existing `FilterAST` tests must continue passing 100%.
- **Required Tests**: Full `FilterAST` test suite (`tests/test_filter_ast*.py`).

---

### Stage 5, 6 & 7: Legacy AI Interviewer, Constraint Parser, Relevance Validator & Advisor (`artemis/ai/`, `artemis/ebay/`)

#### Entry LEG-1: `artemis/ai/category_interviewer.py` & `artemis/ai/query_requirements.py`
- **File**:
  - `artemis/ai/category_interviewer.py` (`lines 27–374`, `491–1251`)
  - `artemis/ai/query_requirements.py` (`lines 21–215`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - `category_interviewer.py`: `CATEGORIES` dictionary (`27–374`) hardcodes 34 product categories with fixed questions/chips, and `handle_interview_followup` (`850–1251`) hardcodes `if/elif` trees for gaming laptops, laptops, smartphones, and headphones.
  - `query_requirements.py`: Hardcodes category requirement templates for electronics/appliances.
- **Problem**: Legacy hardcoded interviewer module. (Note: `pipeline.py` now routes through `ShoppingDecisionEngine` / `adaptive_interview.py`, but `category_interviewer.py` remains in `artemis/ai/`.)
- **Dynamic Replacement**: Delegate `CategoryInterviewer` methods to the universal `DynamicAttributeDiscoverer` + `AdaptiveQuestionSelector` pipeline so any caller of `CategoryInterviewer` gets dynamic taxonomy-driven behavior.
- **Regression Risk**: Low (mostly superseded by `adaptive_interview.py`).
- **Required Tests**: Verify any callers of `CategoryInterviewer` or `QueryRequirementsAnalyzer`.

---

#### Entry CP-1: `artemis/ai/constraint_parser.py` & `artemis/ai/spec_extractor.py`
- **File**:
  - `artemis/ai/constraint_parser.py` (`lines 170–613`)
  - `artemis/ai/spec_extractor.py` (`lines 28–340`)
- **Classification**: `B. CATEGORY_SPECIFIC_FALLBACK`
- **Current Hardcoding**:
  - `constraint_parser._deterministic_fallback` (`170–613`): Contains regex extractors for specific product lines (`ThinkPad`, `MacBook`, `iPhone`, `Galaxy`, `AirPods`, `PS5`, `Stratocaster`, `Ray-Ban Aviator`), car makes, LEGO piece counts, 80 Plus ratings, turntable drive types, cookware steamers, piano keys, helmet DOT/ECE, etc.
  - `spec_extractor.py`: Contains regex extractors for computing/display/camera/audio specs alongside generic numeric+unit extraction.
- **Problem**: Overfits deterministic fallback extraction to specific benchmark queries instead of matching against the active category's `TaxonomyClient` aspects and allowed values.
- **Dynamic Replacement**: Ground deterministic extraction against the resolved category's `category_taxonomy` (matching user tokens against official aspect names and allowed values for the active category) plus universal numeric/unit/price/condition extraction.
- **Regression Risk**: Medium — deterministic fast-path is used in `pipeline.py` Stage 2.
- **Required Tests**: Constraint parser unit tests + Part G category extraction tests.

---

#### Entry RV-1: `artemis/ai/relevance_validator.py`, `artemis/ebay/validator.py`, `artemis/ebay/aspect_compiler.py`
- **File**:
  - `artemis/ai/relevance_validator.py` (`lines 10–317`, `368–418`, `704`, `746`)
  - `artemis/ebay/validator.py` (`lines 49–101`, `134–195`, `314–432`, `609–656`)
  - `artemis/ebay/aspect_compiler.py` (`lines 370–378`, `441–450`, `629–634`)
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING` (`CATEGORY_CONFLICT_MAP` in `relevance_validator.py`, preferred RAM/SSD/Screen Size in `artemis/ebay/aspect_compiler.py`), `B. CATEGORY_SPECIFIC_FALLBACK` (`validator.py`)
- **Current Hardcoding**:
  - `relevance_validator.py`: `CATEGORY_CONFLICT_MAP` (`10–186`) hardcodes 26 categories with `positives`, `negatives`, and `min_price` floors; `validate_aspect_compliance` (`270–317`) hardcodes only 24–27" monitor, 16GB RAM, 1TB/2TB SSD, and wood vs resin; line `746` hardcodes 21 brand names (`dell`, `hp`, `lenovo`, ..., `versace`).
  - `artemis/ebay/validator.py`: `validate_attribute` (`314–432`) special-cases RAM, cooling capacity, storage, GPU, resolution, helmet DOT/ECE, golf handedness, and polarized lens before generic aspect matching (`lines 433–470`).
  - `artemis/ebay/aspect_compiler.py`: `compile_four_buckets` (`370–378`) hardcodes preferred values for `RAM Size`, `SSD Capacity`, and `Screen Size`; `compile_mobile_search_url` (`629–634`) applies `CATEGORY_CONFLICT_MAP` `min_price`.
- **Problem**: `validate_aspect_compliance` in `relevance_validator.py` only checks 4 hardcoded attributes instead of delegating to `EligibilityGate` / `FilterASTEvaluator`! And `CATEGORY_CONFLICT_MAP` only covers 26 categories.
- **Dynamic Replacement**:
  - In `relevance_validator.validate_aspect_compliance`: Delegate to `FilterASTEvaluator` / `EligibilityGate` so **every** mandatory user constraint in `FilterAST` / `aspect_filters` is validated uniformly across all categories.
  - In `relevance_validator.is_item_relevant`: Use eBay taxonomy category ID / category ancestor grounding (`_category_grounded`), universal accessory-vs-main-unit detection (when the user did not ask for an accessory/part), and query head-noun overlap rather than relying on a 21-brand list or 26-entry dict.
- **Regression Risk**: Medium.
- **Required Tests**: Validator and relevance filtering tests across all 12 Part G categories.

---

#### Entry CA-1: `artemis/ai/conversational_advisor.py`
- **File**: `artemis/ai/conversational_advisor.py`
- **Functions**:
  1. `ConversationalAdvisor.curate_mainstream_options` (`lines 411–429`)
  2. `ConversationalAdvisor.filter_compliant_items` (`lines 775–889`)
  3. `ConversationalAdvisor.build_turn_consultation` (`lines 1276–1283`, `1389–1400`, `1705–1706`)
  4. `ConversationalAdvisor.build_comparison_consultation` (`lines 2211`, `2265–2288`)
  5. `ConversationalAdvisor.build_detail_answer` (`lines 2334–2366`, `2414–2464`)
- **Lines**: `411–429`, `775–889`, `1276–1283`, `1389–1400`, `1705–1706`, `2211–2288`, `2334–2464`
- **Classification**: `A. PRODUCT_SPECIFIC_HARDCODING`
- **Current Hardcoding**:
  - `curate_mainstream_options` (`411–429`): Hardcodes `["8 GB", "16 GB", "32 GB"]` for RAM and `["1920 x 1080", "2560 x 1440", "3840 x 2160"]` for Resolution.
  - `filter_compliant_items` (`775–889`): Hardcodes compliance checks for Screen Size, RAM, Storage, Audio Channels, and Wood vs Resin.
  - `build_turn_consultation`:
    - Lines `1276–1283`: Hardcodes `"seeds"` vs `"edible beans"` heuristic.
    - Lines `1389–1400`: Hardcodes `rtx 4070`, `rtx 4080`, `rtx 4090` recommendation speech.
    - Lines `1705–1706`: Hardcodes `"To help me narrow these down, what will you mainly use it for (like everyday work, gaming, or travel), and do you have a preferred screen size?"` when `"laptop" in clean_product_query.lower()`.
  - `build_comparison_consultation` (`2211`, `2265–2288`): Hardcodes ergonomic chair cues (`lumbar`, `armrest`, `swivel`, `mesh`, `cushion`).
  - `build_detail_answer` (`2334–2366`, `2459`): Checks hardcoded computing/chair aspect names before falling back to generic `aspects_map` lookup.
- **Problem**: Mixes laptop-, GPU-, seed-, and chair-specific branches into the universal conversational advisor.
- **Dynamic Replacement**:
  - `curate_mainstream_options`: Rank options by actual frequency in `candidate_items` and `search_evidence.aspect_distributions`.
  - `filter_compliant_items`: Delegate to `EligibilityGate` / `FilterASTEvaluator` so compliance is enforced for any attribute in any category.
  - `build_turn_consultation`, `build_comparison_consultation`, `build_detail_answer`: Highlight the user's actual requested constraints (`constraints["requirements"]`, `constraints["aspect_filters"]`, `constraints["soft_preferences"]`) and the item's actual `localizedAspects` dynamically without laptop/GPU/chair hardcoding.
- **Regression Risk**: Medium.
- **Required Tests**: Consultation, comparison, and detail Q&A tests across seen and unseen categories.

---

## 4. Summary of Critical vs. Optional Corrections

| Priority Tier | Files & Functions | Why It Matters |
| :--- | :--- | :--- |
| **Tier 1: Critical (Primary Scope — Immediate Focus)** | [backend/conversation/adaptive_interview.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/adaptive_interview.py) (`_classify_taxonomy_aspect`, `discover`, `_discover_contextual_knowledge`, `extract_turn_context`, `select_next_question`, `_compose_question`, `InterviewReadinessGate.evaluate_with_context`, `SearchReadinessGate.evaluate_with_context`, `SearchReadinessPolicy.evaluate`, `RecommendationReadinessGate.evaluate`) | Directly controls dynamic attribute discovery, option sourcing, universal question generation, search/interview readiness, and prevents internal schema leakage (`Part A` – `Part F`). |
| **Tier 2: High (Direct Interview & Pipeline Callers)** | [backend/conversation/shopping_decision_engine.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/shopping_decision_engine.py) (`evaluate_decision`), [artemis/gateway/pipeline.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/gateway/pipeline.py) (`1388–1396`, `1473–1476`, `3295–3366`), [backend/conversation/task_resolver.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/task_resolver.py) | `ShoppingDecisionEngine` wraps `adaptive_interview.py` and contains hardcoded `"home window"` and `"laptop"` interview branches that can override or bypass universal discovery. |
| **Tier 3: Medium (Category/Aspect Grounding & Compliance)** | [backend/filters/runtime_policy.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/runtime_policy.py), [backend/conversation/guidance.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/guidance.py), [backend/conversation/category_inspector.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/category_inspector.py), [artemis/ai/relevance_validator.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ai/relevance_validator.py), [artemis/ai/conversational_advisor.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ai/conversational_advisor.py) | Ensures post-interview aspect compilation, relevance filtering, and consultation speech also operate without category-specific branches. |
| **Tier 4: Optional / Legacy Cleanup** | [backend/conversation/preference_discovery.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/preference_discovery.py), [artemis/ai/category_interviewer.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ai/category_interviewer.py), [backend/filters/filter_relationship_engine.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/filter_relationship_engine.py), [backend/ebay/query_relaxation.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/ebay/query_relaxation.py) | Legacy interview modules or seed registries that already have dynamic paths or are bypassed by the V5 adaptive interview pipeline. |

---

## 5. Existing Dynamic Components Available for Reuse

No new duplicate engines or external configuration dumps are needed. The repository already provides these universal building blocks:

1. **`TaxonomyClient`** ([backend/ebay/taxonomy_client.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/ebay/taxonomy_client.py)): Fetches & caches category suggestions (`get_category_suggestions`), full category aspect schemas (`get_item_aspects_for_category` with `aspectRequired`, `aspectUsage`, `aspectDataType`, `aspectMode`, `aspectValues`), and compatibility properties (`get_compatibility_properties`).
2. **`CategoryResolver`** ([backend/ebay/category_resolver.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/ebay/category_resolver.py)): Resolves arbitrary product queries to eBay category IDs and evaluates multi-branch category ambiguity (`evaluate_category_candidates`).
3. **`AspectDiscovery`** ([backend/ebay/aspect_discovery.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/ebay/aspect_discovery.py)): Ranks category aspects by listing coverage (`rank_aspects_by_coverage`) and filters valid brands from candidate evidence (`filter_valid_brands`).
4. **`FilterMerger` & `FilterRecommender`** ([backend/filters/filter_merger.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/filter_merger.py), [backend/filters/filter_recommender.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/filter_recommender.py)): Category-agnostic mathematical scoring of aspects using Shannon entropy, coverage, and taxonomy priority.
5. **`FilterAST`, `FilterASTEvaluator` & `EligibilityGate`** ([backend/filters/filter_ast.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/filter_ast.py), [backend/filters/filter_ast_evaluator.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/filter_ast_evaluator.py), [artemis/ebay/eligibility_gate.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/ebay/eligibility_gate.py)): Three-valued (`MATCH` / `CONTRADICTION` / `UNKNOWN`) constraint representation and local listing evaluator with unit normalization ([backend/filters/predicates.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/filters/predicates.py)).
6. **`VariantManager`** ([backend/actions/variant_manager.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/actions/variant_manager.py)): Universal variation aspect canonicalization and API/screen reconciliation.

---

## 6. Dependency-Aware Minimal Correction Order

To adhere strictly to **Rule 13 ("Implement one approved function-level correction at a time")**, corrections in [backend/conversation/adaptive_interview.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/adaptive_interview.py) are ordered from foundational classification/discovery up to question composition and readiness gates:

1. **Patch 1**: `DynamicAttributeDiscoverer._classify_taxonomy_aspect` (`lines 1121–1193`)
   - Replace the hardcoded 33-key list and chair/table/jacket/window branches with universal taxonomy metadata (`aspectRequired`, `aspectUsage`, `aspectMode`, `aspectDataType`, value cardinality) + semantic role classification while preserving catalog identifier noise filtering (`mpn`, `upc`, `ean`, `isbn`, `gtin`).
2. **Patch 2**: `DynamicAttributeDiscoverer.discover` & direct helper `DynamicAttributeDiscoverer._discover_contextual_knowledge` (`lines 1195–2009`) + `DynamicAttributeDiscoverer.extract_turn_context` (`lines 807–1099`)
   - Remove all static product branches (chairs, vehicles/engines, car mounts, shoes, laptops, monitors, windows, power tools, vacuums/appliances) and static option arrays (`8GB/16GB/32GB`, `Wood/Leather/Mesh`, `Upright/Stick/Robot`, etc.).
   - Drive attribute and option discovery from `TaxonomyClient` / `category_taxonomy`, task-verified `search_evidence` / `candidate_items`, `CategoryResolver` subtype clusters, and category-independent semantic uncertainty fallback.
3. **Patch 3**: `AdaptiveQuestionSelector.select_next_question` (`lines 2015–2130`) & `AdaptiveQuestionSelector._compose_question` (`lines 2133–2228`)
   - Remove `_core_intent_keys` key-name bias in `select_next_question`.
   - Remove book, chair/ergonomics, vehicle compatibility, shoe, and computing question templates from `_compose_question`, replacing them with universal, buyer-friendly question composition grounded in active objective, intended use, attribute label/description, and verified options.
4. **Patch 4**: `InterviewReadinessGate.evaluate_with_context` (`lines 2256–2415`), `SearchReadinessGate.evaluate_with_context` (`lines 2447–2555`), `SearchReadinessPolicy.evaluate` (`lines 2673–2781`), and `RecommendationReadinessGate.evaluate` (`lines 2564–2668`)
   - Remove hardcoded `counted_spec_keys`, fixed `specificity_count < 4` rules, `is_appliance_discovery`, laptop `brand + ram/storage/processor` check, and `("chair", "table", "bag")` check.
   - Eliminate internal snake_case key and pillar-name schema leakage from `uncertainty_disclosure` (`Part F`).
5. **Patch 5 (Subsequent High-Priority Caller Alignment, if approved after `adaptive_interview.py`)**:
   - Remove hardcoded `"home window"` and `"laptop"` interview overrides in `ShoppingDecisionEngine.evaluate_decision` ([backend/conversation/shopping_decision_engine.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/backend/conversation/shopping_decision_engine.py)) and furniture/wood special cases in [artemis/gateway/pipeline.py](file:///c:/Users/HP%20650%20G9/Downloads/artemis%20(1)/Version2_autonomous/artemis/gateway/pipeline.py).
