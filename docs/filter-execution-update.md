# Filter execution update

The runtime now separates compilation, action acknowledgement, selection evidence,
and product verification. A dispatched tap or HTTP 200 is not a verified filter.

## Changes

- Parser normalizes RAM unit transcription, separates sort/condition intent,
  strips filter phrases, preserves explicit OFF, and distinguishes HDD from SSD.
- Unsupported region-to-country lists and authorizedSellerOnly are no longer
  emitted to Browse. Best Match uses the API default. Regions without a supported
  API mapping remain pending mobile selection.
- Live API warnings and rejection reasons are retained; failure does not generate
  simulated products. Explicit non-price sorting preserves upstream ordering.
- WebSocket commands await correlated acknowledgements. Mobile-originated prompts
  run independently of the receive loop so acknowledgements can be processed.
- Filter observations await correlated screen responses, rather than element-count
  changes. Native selection is verified before reporting PASS_UI. Unverified chips
  are not used to remove constraints from the pending set.
- The shared native engine attempts all named toggle fields, including explicit
  OFF, Sort, Buying Format, Condition, category aspects and location. Unknown switch
  state is inconclusive, never blindly inverted.
- Optional Gemini screenshot grounding is used for missing visible controls; stale
  grounding is discarded. Visual coordinates alone are never selection proof.
- Per-search request/compiled/execution/final artifacts are retained under
  test_diagnostics/search-*. Secrets are redacted from artifact fields.
- Compile-only regression audits no longer fabricate HTTP, clicks, products or PASS.

## Verification and limits

No Android device was attached during implementation. ARTEMIS MCP was unavailable,
and `uv run artemis doctor` could not find the CLI executable. No new device tests
were authored without the required ARTEMIS exploration.

Existing regression run: 144 passed, 2 failed. The two failures expect removed
behavior: the invalid multi-country Asia API filter, and success from an unverified
chip tap. A focused follow-up run passed 112 tests. Python compilation passed.

These results do not establish device compatibility. Exact category and price
selection evidence currently remains INCONCLUSIVE in the mobile report; URL
compilation alone is not proof. Unknown category-specific controls and region
availability also remain inconclusive. A real-device run must inspect each nested
screen, toggle ON/OFF state, committed results and product-level constraints before
claiming end-to-end coverage. Production and compile-only audit results must not be
combined into one PASS.
