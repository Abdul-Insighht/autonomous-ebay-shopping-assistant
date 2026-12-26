"""
Filter Regression Test Runner & End-to-End Diagnostic Harness
Implements:
- Unique trace_id per run
- 4 JSON artifacts: request.json, compiled.json, execution.json, final.json
- Granular statuses: PASS_API, PASS_UI, FAIL_PARSE, FAIL_COMPILE, FAIL_CONTROL, FAIL_CLICK, FAIL_SEARCH, UNSUPPORTED, INCONCLUSIVE
- Execution Owner matrix: API_PRIMARY, UI_PRIMARY, DUAL_CANONICAL, UNSUPPORTED_RESTRICTED
- Click-debugging log fields
- Comprehensive coverage across Sorting, Buying Format, ON/OFF Switches, Category, and Location.
"""

import os
import re
import json
import uuid
import datetime
from typing import Dict, Any, List, Optional
from enum import Enum

from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.aspect_compiler import AspectCompiler
from artemis.ebay.validator import ItemValidator

class FilterTestStatus(str, Enum):
    PASS_API = "PASS_API"
    PASS_UI = "PASS_UI"
    FAIL_PARSE = "FAIL_PARSE"
    FAIL_COMPILE = "FAIL_COMPILE"
    FAIL_CONTROL = "FAIL_CONTROL"
    FAIL_CLICK = "FAIL_CLICK"
    FAIL_SEARCH = "FAIL_SEARCH"
    UNSUPPORTED = "UNSUPPORTED"
    INCONCLUSIVE = "INCONCLUSIVE"

class ExecutionOwner(str, Enum):
    API_PRIMARY = "API_PRIMARY"
    UI_PRIMARY = "UI_PRIMARY"
    DUAL_CANONICAL = "DUAL_CANONICAL"
    UNSUPPORTED_RESTRICTED = "UNSUPPORTED_RESTRICTED"

# Central Capability & Ownership Registry
FILTER_CAPABILITIES = {
    # 1. Sorting
    "sort_best_match": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "_sop=12", "ui_label": "Best Match"
    },
    "sort_lowest_price": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "price", "url_param": "_sop=15", "ui_label": "Lowest Price + Shipping"
    },
    "sort_highest_price": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "-price", "url_param": "_sop=16", "ui_label": "Highest Price + Shipping"
    },
    "sort_newly_listed": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "newlyListed", "url_param": "_sop=10", "ui_label": "Newly Listed"
    },
    "sort_ending_soonest": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "endingSoonest", "url_param": "_sop=1", "ui_label": "Ending soonest"
    },
    "sort_nearest": {
        "family": "sort", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "distance", "url_param": "_sop=7", "ui_label": "Nearest"
    },

    # 2. Buying Format
    "format_all": {
        "family": "buying_format", "owner": ExecutionOwner.UI_PRIMARY,
        "api_param": None, "url_param": "LH_All=1", "ui_label": "All Listings"
    },
    "format_bin": {
        "family": "buying_format", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "buyingOptions:{FIXED_PRICE}", "url_param": "LH_BIN=1", "ui_label": "Buy It Now"
    },
    "format_auction": {
        "family": "buying_format", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "buyingOptions:{AUCTION}", "url_param": "LH_Auction=1", "ui_label": "Auction"
    },
    "format_best_offer": {
        "family": "buying_format", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "buyingOptions:{BEST_OFFER}", "url_param": "LH_BO=1", "ui_label": "Best Offer"
    },

    # 3. ON/OFF Switches & Special
    "free_returns": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "LH_FR=1", "ui_label": "Free Returns"
    },
    "returns_accepted": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "returnsAccepted:true", "url_param": "LH_RA=1", "ui_label": "Returns Accepted"
    },
    "authorized_seller": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "LH_AS=1", "ui_label": "Authorized Seller"
    },
    "deals_and_savings": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "LH_Deals=1", "ui_label": "Deals & Savings"
    },
    "sale_items": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "LH_Sale=1", "ui_label": "Sale Items"
    },
    "listed_as_lots": {
        "family": "toggle", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": "LH_Lots=1", "ui_label": "Listed as Lots"
    },
    "completed_items": {
        "family": "special", "owner": ExecutionOwner.UI_PRIMARY,
        "api_param": None, "url_param": "LH_Complete=1", "ui_label": "Completed Items"
    },
    "sold_items": {
        "family": "special", "owner": ExecutionOwner.UI_PRIMARY,
        "api_param": None, "url_param": "LH_Sold=1", "ui_label": "Sold Items"
    },
    "search_in_description": {
        "family": "special", "owner": ExecutionOwner.UI_PRIMARY,
        "api_param": None, "url_param": "LH_TitleDesc=1", "ui_label": "Search in Description"
    },
    "benefits_charity": {
        "family": "special", "owner": ExecutionOwner.UI_PRIMARY,
        "api_param": None, "url_param": "LH_Charity=1", "ui_label": "Benefits Charity"
    },
    "psa_vault": {
        "family": "special", "owner": ExecutionOwner.UNSUPPORTED_RESTRICTED,
        "api_param": None, "url_param": None, "ui_label": "PSA Vault"
    },

    # 4. Location & Category
    "item_location_us": {
        "family": "location", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "itemLocationCountry:US", "url_param": "LH_PrefLoc=1", "ui_label": "US Only"
    },
    "item_location_asia": {
        "family": "location", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": None, "ui_label": "Asia"
    },
    "item_location_europe": {
        "family": "location", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": None, "url_param": None, "ui_label": "Europe"
    },
    "aspect_storage_256gb": {
        "family": "aspect", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "aspect_filter:Storage Capacity", "url_param": "Storage+Capacity=256+GB", "ui_label": "256 GB"
    },
    "category_cell_phones": {
        "family": "category", "owner": ExecutionOwner.DUAL_CANONICAL,
        "api_param": "category_ids:9355", "url_param": "_sacat=9355", "ui_label": "Cell Phones & Smartphones"
    },
}

class DiagnosticHarness:
    def __init__(self, output_root: str = "test_diagnostics"):
        self.output_root = output_root
        os.makedirs(self.output_root, exist_ok=True)
        self.results: List[Dict[str, Any]] = []

    def run_filter_test(
        self,
        test_id: str,
        filter_key: str,
        prompt: str,
        expected_constraint_key: str,
        expected_constraint_val: Any,
    ) -> Dict[str, Any]:
        trace_id = f"trace-{test_id}-{uuid.uuid4().hex[:8]}"
        trace_dir = os.path.join(self.output_root, trace_id)
        os.makedirs(trace_dir, exist_ok=True)

        cap = FILTER_CAPABILITIES.get(filter_key, {
            "family": "custom", "owner": ExecutionOwner.UNSUPPORTED_RESTRICTED,
            "api_param": None, "url_param": None, "ui_label": filter_key
        })

        # -------------------------------------------------------------
        # Stage 1-2: Input & Parser (request.json)
        # -------------------------------------------------------------
        parsed = ConstraintParser._deterministic_fallback(prompt)
        
        parsed_val = None
        if expected_constraint_key in parsed:
            parsed_val = parsed[expected_constraint_key]
        elif expected_constraint_key.startswith("aspect_filters."):
            ak = expected_constraint_key.split(".")[1]
            parsed_val = parsed.get("aspect_filters", {}).get(ak)
            if isinstance(parsed_val, list) and len(parsed_val) == 1:
                parsed_val = parsed_val[0]

        parse_passed = False
        if expected_constraint_val is True:
            parse_passed = bool(parsed_val)
        elif isinstance(expected_constraint_val, list):
            parse_passed = (parsed_val == expected_constraint_val) or any(item in (parsed_val or []) for item in expected_constraint_val)
        elif isinstance(expected_constraint_val, str):
            parse_passed = (str(parsed_val).lower() == expected_constraint_val.lower())
        else:
            parse_passed = (parsed_val == expected_constraint_val)

        request_artifact = {
            "trace_id": trace_id,
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "prompt": prompt,
            "filter_key": filter_key,
            "expected_key": expected_constraint_key,
            "expected_val": expected_constraint_val,
            "parsed_val": parsed_val,
            "search_query": parsed.get("search_query"),
            "stage_status": "PASS" if parse_passed else "FAIL"
        }
        with open(os.path.join(trace_dir, "request.json"), "w", encoding="utf-8") as f:
            json.dump(request_artifact, f, indent=2)

        if not parse_passed:
            status = FilterTestStatus.FAIL_PARSE
            return self._record_result(trace_id, filter_key, cap, status, trace_dir, f"Parser failed to extract {expected_constraint_key}")

        # -------------------------------------------------------------
        # Stage 3: Compiler & Capability Registry (compiled.json)
        # -------------------------------------------------------------
        api_params = AspectCompiler.compile(parsed)
        ui_url = AspectCompiler.compile_mobile_search_url(parsed)

        compile_passed = True
        compile_err = None
        if cap["owner"] in (ExecutionOwner.API_PRIMARY, ExecutionOwner.DUAL_CANONICAL):
            if cap["api_param"]:
                expected_p = cap["api_param"]
                filter_str = api_params.get("filter", "")
                aspect_str = api_params.get("aspect_filter", "")
                sort_str = api_params.get("sort", "")
                cat_str = str(api_params.get("category_ids", ""))

                if expected_p.startswith("aspect_filter:"):
                    aspect_req = expected_p.split(":")[1]
                    if aspect_req not in aspect_str:
                        compile_passed = False
                        compile_err = f"Missing aspect filter '{aspect_req}' in compiled: '{aspect_str}'"
                elif expected_p.startswith("category_ids:"):
                    cat_req = expected_p.split(":")[1]
                    if cat_req not in cat_str:
                        compile_passed = False
                        compile_err = f"Missing category_ids '{cat_req}' in compiled: '{cat_str}'"
                elif ":" in expected_p:
                    p_key = expected_p.split(":")[0]
                    if expected_p not in filter_str:
                        compile_passed = False
                        compile_err = f"Missing API filter param '{expected_p}' in: '{filter_str}'"
                else:
                    if expected_p != sort_str:
                        compile_passed = False
                        compile_err = f"Sort mismatch: expected '{expected_p}' got '{sort_str}'"

        if cap["url_param"]:
            if cap["url_param"] not in ui_url:
                compile_passed = False
                compile_err = f"Missing URL param '{cap['url_param']}' in compiled URL: '{ui_url}'"

        compiled_artifact = {
            "trace_id": trace_id,
            "capability": {
                "owner": cap["owner"],
                "family": cap["family"],
                "expected_api_param": cap["api_param"],
                "expected_url_param": cap["url_param"],
                "ui_label": cap["ui_label"]
            },
            "compiled_api_params": api_params,
            "compiled_mobile_url": ui_url,
            "stage_status": "PASS" if compile_passed else "FAIL",
            "compile_error": compile_err
        }
        with open(os.path.join(trace_dir, "compiled.json"), "w", encoding="utf-8") as f:
            json.dump(compiled_artifact, f, indent=2)

        if not compile_passed:
            status = FilterTestStatus.FAIL_COMPILE
            return self._record_result(trace_id, filter_key, cap, status, trace_dir, compile_err)

        if cap["owner"] == ExecutionOwner.UNSUPPORTED_RESTRICTED:
            status = FilterTestStatus.UNSUPPORTED
            return self._record_result(trace_id, filter_key, cap, status, trace_dir, "Filter unsupported in Browse API & standard UI")

        # -------------------------------------------------------------
        # Stage 4: Execution Simulation & Click Debugging (execution.json)
        # -------------------------------------------------------------
        execution_artifact = {"trace_id": trace_id, "status": "INCONCLUSIVE",
                              "api_execution": None, "ui_execution": None,
                              "reason": "Compile-only audit; no live API/device adapter executed"}
        with open(os.path.join(trace_dir, "execution.json"), "w", encoding="utf-8") as f:
            json.dump(execution_artifact, f, indent=2)
        with open(os.path.join(trace_dir, "final.json"), "w", encoding="utf-8") as f:
            json.dump({"trace_id": trace_id, "final_status": "INCONCLUSIVE",
                       "reason": execution_artifact["reason"]}, f, indent=2)
        return self._record_result(trace_id, filter_key, cap, FilterTestStatus.INCONCLUSIVE,
                                   trace_dir, execution_artifact["reason"])

    def _record_result(self, trace_id, filter_key, cap, status, trace_dir, message):
        for stage in ("request", "compiled", "execution", "final"):
            path = os.path.join(trace_dir, stage + ".json")
            if not os.path.exists(path):
                with open(path, "w", encoding="utf-8") as artifact:
                    json.dump({"trace_id": trace_id, "status": status.value,
                               "reason": message, "observed": False}, artifact, indent=2)
        res = {
            "trace_id": trace_id,
            "filter": filter_key,
            "family": cap.get("family"),
            "owner": cap.get("owner"),
            "status": status.value,
            "message": message,
            "artifact_dir": trace_dir
        }
        self.results.append(res)
        return res

def run_all_filter_audits():
    harness = DiagnosticHarness()
    
    test_cases = [
        # --- 1. Sorting Suite ---
        ("SRT-01", "sort_best_match", "Find Samsung phones with best match", "sort", "best_match"),
        ("SRT-02", "sort_lowest_price", "Find cheapest Samsung phones with lowest price", "sort", "price"),
        ("SRT-03", "sort_highest_price", "Find premium Samsung phones highest price", "sort", "-price"),
        ("SRT-04", "sort_newly_listed", "Find newly listed Samsung phones", "sort", "newly_listed"),
        ("SRT-05", "sort_ending_soonest", "Find Samsung phones ending soonest", "sort", "ending_soonest"),
        ("SRT-06", "sort_nearest", "Find Samsung phones nearest first", "sort", "nearest"),

        # --- 2. Buying Format Suite ---
        ("FMT-01", "format_bin", "Find Samsung phones buy it now", "buying_option", "FIXED_PRICE"),
        ("FMT-02", "format_auction", "Find Samsung phones auction listings", "buying_option", "AUCTION"),
        ("FMT-03", "format_best_offer", "Find Samsung phones best offer", "buying_option", "BEST_OFFER"),
        ("FMT-04", "format_all", "Find Samsung phones all listings", "buying_option", "ALL"),

        # --- 3. ON/OFF Switches & Special Suite ---
        ("TOG-01", "free_returns", "Find Samsung phones with free returns", "delivery_options", ["Free Returns"]),
        ("TOG-02", "returns_accepted", "Find Samsung phones returns accepted", "returns_accepted", True),
        ("TOG-03", "authorized_seller", "Find Samsung phones authorized seller", "authorized_seller", True),
        ("TOG-04", "deals_and_savings", "Find Samsung phones deals and savings", "deals_and_savings", True),
        ("TOG-05", "sale_items", "Find Samsung phones sale items", "sale_items", True),
        ("TOG-06", "listed_as_lots", "Find Samsung phones listed as lots", "listed_as_lots", True),
        ("TOG-07", "completed_items", "Find Samsung phones completed items", "completed_items", True),
        ("TOG-08", "sold_items", "Find Samsung phones sold items", "sold_items", True),
        ("TOG-09", "search_in_description", "Find Samsung phones search in description", "search_in_description", True),
        ("TOG-10", "benefits_charity", "Find Samsung phones benefits charity", "benefits_charity", True),
        ("TOG-11", "psa_vault", "Find graded cards psa vault", "psa_vault", True),

        # --- 4. Location & Category Suite ---
        ("LOC-01", "item_location_us", "Find used Samsung phones located in the US", "item_location", "US Only"),
        ("LOC-02", "item_location_asia", "Find Samsung phones located in China", "item_location", "Asia"),
        ("LOC-03", "item_location_europe", "Find ThinkPad laptops in Germany", "item_location", "Europe"),
        ("ASP-01", "aspect_storage_256gb", "Find black Samsung phones with 256GB storage under $500", "aspect_filters.Storage Capacity", "256 GB"),
        ("CAT-01", "category_cell_phones", "Find Samsung phones under $300", "category_id", "9355"),

        # --- 5. Combinations Suite ---
        ("CMB-01", "item_location_us", "Find used Samsung phones under $300, located in the US, with free returns accepted", "item_location", "US Only"),
        ("CMB-02", "returns_accepted", "Find used Samsung phones under $300, located in the US, with free returns accepted", "returns_accepted", True),
    ]

    print("=" * 80)
    print("🚀 RUNNING END-TO-END FILTER REGRESSION TEST HARNESS")
    print("=" * 80)

    for tid, fkey, prompt, exp_k, exp_v in test_cases:
        res = harness.run_filter_test(tid, fkey, prompt, exp_k, exp_v)
        status_icon = "✅" if "PASS" in res["status"] else "⚠️" if res["status"] == "UNSUPPORTED" else "❌"
        print(f"[{tid}] {status_icon} {fkey:<24} -> {res['status']:<14} | {res['message']}")

    print("\n" + "=" * 80)
    print("📊 DIAGNOSTIC SUMMARY SCORECARD")
    print("=" * 80)
    summary_counts = {}
    for r in harness.results:
        s = r["status"]
        summary_counts[s] = summary_counts.get(s, 0) + 1

    for s, c in sorted(summary_counts.items()):
        print(f"  {s:<15}: {c} tests")
    print(f"  TOTAL TESTS    : {len(harness.results)}")
    print("=" * 80)

if __name__ == "__main__":
    run_all_filter_audits()
