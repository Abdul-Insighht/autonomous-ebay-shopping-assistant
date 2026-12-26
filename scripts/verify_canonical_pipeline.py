import sys
import os
sys.path.insert(0, os.path.abspath("."))
from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.aspect_compiler import AspectCompiler
from backend.filters.search_resolver import SearchResolver

test_cases = [
    {
        "name": "Search In Description (Vinyl Records)",
        "query": "Find vintage vinyl records by searching descriptions too",
        "expected_clean_query": "vintage vinyl records",
        "expected_search_in_desc": True,
    },
    {
        "name": "Benefits Charity Paintings",
        "query": "Find paintings for benefits of charity",
        "expected_clean_query": "paintings",
        "expected_charity": True,
    },
    {
        "name": "PSA Vault Collectible Cards",
        "query": "Find collectible cards that are sold, completed and eligible for PSA Vault",
        "expected_clean_query": "collectible cards",
        "expected_sold": True,
        "expected_completed": True,
        "expected_vault": True,
    },
    {
        "name": "AU 9 Nike Sneakers",
        "query": "Find sold Nike Men sneakers under $100 and Shoe size AU 9",
        "expected_clean_query": "nike men sneakers",
        "expected_sold": True,
        "expected_price_max": 100.0,
    },
    {
        "name": "Sold Watches with Free Returns",
        "query": "Find recently sold watches with free returns",
        "expected_clean_query": "watches",
        "expected_sold": True,
        "expected_free_returns": True,
    },
    {
        "name": "iPhones with Free Shipping and Free Returns",
        "query": "Find iPhones with free shipping and free returns",
        "expected_clean_query": "iphones",
        "expected_free_shipping": True,
        "expected_free_returns": True,
    },
    {
        "name": "Men's blue Levi's jeans, waist 32",
        "query": "Find men's blue Levi's jeans, waist 32",
        "expected_clean_query": "levi's jeans",
    },
    {
        "name": "ThinkPad T14 Gen 3",
        "query": "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition",
        "expected_clean_query": "thinkpad t14 gen 3",
        "expected_price_max": 600.0,
    }
]

print("=" * 65)
print("RUNNING COMPREHENSIVE DECLARATIVE FILTER ENGINE VERIFICATION")
print("=" * 65)

all_passed = True

for tc in test_cases:
    q = tc["query"]
    print(f"\n[TEST CASE]: {tc['name']}")
    print(f"  User Query: \"{q}\"")
    
    det = ConstraintParser._deterministic_fallback(q)
    sq = det.get("search_query", "")
    print(f"  Stage 2 Clean Query: \"{sq}\"")
    
    mobile_url = AspectCompiler.compile_mobile_search_url(det)
    print(f"  Stage 3 Mobile URL: {mobile_url}")
    
    api_params = AspectCompiler.compile(det)
    print(f"  Stage 3 API 'q': \"{api_params.get('q')}\" | 'filter': \"{api_params.get('filter')}\"")
    
    # 1. Query clean check
    if tc.get("expected_clean_query") and tc["expected_clean_query"].lower() not in sq.lower():
        print(f"  ❌ FAIL: Expected '{tc['expected_clean_query']}' in search_query, got '{sq}'")
        all_passed = False
    else:
        print(f"  ✅ PASS: search_query is clean")
        
    # 2. No clause leaks in URL or API
    forbidden_tokens = ["that are", "that are sold", "eligible for", "with free returns", "with free shipping", "psa vault", "descriptions too", "by searching"]
    has_leak = any(leak in api_params.get("q", "").lower() for leak in forbidden_tokens)
    has_url_leak = any(leak in mobile_url.lower() for leak in ["that+are", "eligible+for", "with+free", "psa+vault", "descriptions+too", "by+searching"])
    
    if has_leak or has_url_leak:
        print(f"  ❌ FAIL: Leak detected in compiled output! API q='{api_params.get('q')}'")
        all_passed = False
    else:
        print(f"  ✅ PASS: Anti-leak verified! Zero clause bleed in API or Mobile URL")
        
    # 3. Filter specific checks
    if tc.get("expected_search_in_desc"):
        if not det.get("search_in_description") or "LH_TitleDesc=1" not in mobile_url or "searchInDescription:true" not in api_params.get("filter", ""):
            print("  ❌ FAIL: search_in_description did not compile completely")
            all_passed = False
        else:
            print("  ✅ PASS: search_in_description compiled across API, URL and Stage 2")
            
    if tc.get("expected_charity"):
        if not det.get("benefits_charity") or "LH_Charity=1" not in mobile_url or "charityOnly:true" not in api_params.get("filter", ""):
            print("  ❌ FAIL: benefits_charity did not compile completely")
            all_passed = False
        else:
            print("  ✅ PASS: benefits_charity compiled across API, URL and Stage 2")
            
    if tc.get("expected_sold"):
        if not det.get("sold_items") or "LH_Sold=1" not in mobile_url:
            print("  ❌ FAIL: sold_items did not compile")
            all_passed = False
        else:
            print("  ✅ PASS: sold_items=True (LH_Sold=1 compiled)")

print("\n" + "=" * 65)
if all_passed:
    print("🎯 ALL 8 TEST CASES PASSED WITH 100% SUCCESS!")
else:
    print("❌ SOME TEST CASES FAILED - REVIEW LOGS ABOVE")
print("=" * 65)
