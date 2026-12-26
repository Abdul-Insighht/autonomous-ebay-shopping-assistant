# Category-independent mobile filter execution

## Current gap, established from code and phone observations

The active gateway calls `artemis.ebay.client.EbayBrowseClient.search`, which directly calls `AspectCompiler.compile`. The alternative `backend.actions.api_executor.ApiExecutor` and its category/aspect compatibility path are not used by this search path. Their presence does not establish dynamic behavior in production. The taxonomy client also contains offline examples; these must not be accepted as current category evidence in production.

The native runtime searches only the visible viewport for exact labels. It does not build a complete menu graph, resolve arbitrary nested paths, or establish that an absent control is unavailable. The broad incomplete speech is triggered whenever `mobile_verification.verified` is false; this is separate from API failure, native zero results, and inventory absence. In the last ThinkPad run condition, brand and RAM passed; model and SSD remained unverified, and price/category lacked visible summary evidence.

## Execution contract

Use one canonical request shared by API compilation, native planning and reporting. Preserve the product identity, requested values, operators, units, exclusions and whether each requirement is mandatory. Do not let an LLM invent a category ID, allowed aspect value or native menu path. Its semantic proposals must resolve to live category metadata or observed native controls.

Discover the marketplace category tree and appropriate leaf category on demand. Retrieve category aspects, values and dependencies through Taxonomy; retrieve query-specific aspect/condition refinements through Browse. Listing metadata supplies candidate semantics, not proof that a matching control exists in the app. Condition policies, standard search fields and local native menus are distinct sources.

Build a native menu graph from correlated observations. Nodes represent the actual displayed pages and controls, including text, IDs, type, enabled/selected state, parent relationship, bounds, observation revision and navigation path. Bounds are temporary action targets, never reusable category mappings. App version, marketplace, locale and category identify a cache entry; revalidate cached paths against current observations before acting. Do not persist user addresses or personal locations in shared route caches.

Map requested constraints to discovered controls and currently allowed values. An SSD requirement must not silently become HDD capacity merely because a label looks similar. A request for a model generation can require product-level verification if the category does not expose a generation filter. Choosing the closest model silently is invalid.

## Generic execution handlers

Implement behavior by control type: checkbox, single selection, multi-selection, switch, text/search input, numeric/range input, expandable group and nested menu. Filter names and values remain runtime data. Read existing state before changing it; acknowledge an action, wait for its destination/state change, then verify that state. Re-observe affected options after dependent selections.

The current no-blind-scroll constraint remains in effect. Expand observed Show more/See all controls or use an observed in-menu search field. An off-screen required control remains NOT_REACHED, not unsupported. Complete coverage of scroll-only menus will require a separately verified, container-targeted navigation capability; it must stop on an unchanged viewport, a repeated state or a defined budget. Do not restore whole-screen up/down swipe loops or infer off-screen coordinates.

Plan nested navigation from the observed graph and execute one pending requirement at a time. Replan when the app changes available controls. Keep action, observation, page and overall time budgets. Retry read-only observations; reconcile uncertain mutations before any repeat. Exit through observed navigation controls and always send a terminal status.

## Evidence and user response

Each requested constraint needs independent evidence and a specific status: VERIFIED, FAILED, AMBIGUOUS, NOT_REACHED or UNAVAILABLE. UNAVAILABLE requires sufficient discovery evidence, not just one viewport without the label. Retain page path, matched native label/value and post-action state. Verify selection persistence after commit where possible. Product identity/specification checks and sponsored/recommended listings need independent treatment.

Expose separate API candidate count, native result count, filter verification and product verification. A count of 16 native results is not proof of 16 products satisfying every requested constraint. API filters compiled successfully are not evidence of native application.

Generate a response from these facts, e.g. "Condition and 16 GB RAM applied; SSD control has not been reached yet." Explain the concrete missing requirement instead of repeating the generic catalog/mobile message. Zero-result language requires a confirmed zero in the relevant channel and must not conceal incomplete filter application.

## Implementation order and acceptance

1. Wire a single live discovery path into the production gateway; separate stale/offline examples from authoritative metadata and remove mock success from production paths.
2. Introduce per-constraint evidence and specific responses without overstating native support.
3. Add the native menu graph, control-type handlers and nested planning, preserving fresh observation and terminal cleanup.
4. Add only verified navigation capabilities for controls outside the current viewport.
5. Verify representative control types across unrelated categories, locales, nested location menus, dependency changes and repeated follow-up queries. Validate no-results and zero-progress paths separately. New mobile test authoring must follow the supplied ARTEMIS exploration requirement.

Success means every requested requirement is either independently verified or explicitly accounted for. Universal support for every future app widget cannot be guaranteed. Scaling requires per-category metadata discovery/cache and reusable control behavior, not per-listing rules or thousands of manually coded filter tables.

## Primary references

- eBay category/aspect discovery: https://developer.ebay.com/api-docs/sell/static/metadata/sell-categories.html
- Query-specific aspect refinements: https://developer.ebay.com/api-docs/sell/static/inventory/matching-products.html
- Browse overview: https://www.developer.ebay.com/api-docs/buy/static/api-browse.html
