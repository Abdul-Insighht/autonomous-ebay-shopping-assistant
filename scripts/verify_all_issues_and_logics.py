import asyncio
import json
import re
import sys
from typing import Dict, Any, List

from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.aspect_compiler import AspectCompiler
from artemis.ebay.validator import ItemValidator
from artemis.memory.multi_turn_merger import MultiTurnMerger, FastActionRouter
from backend.intent.query_parser import QueryParser
from backend.intent.followup_merger import FollowupMerger
from artemis.gateway.session import MobileSession

class VerificationRunner:
    def __init__(self):
        self.results = []
        self.passed_count = 0
        self.failed_count = 0

    def record(self, test_id: str, description: str, passed: bool, details: str = ""):
        if passed:
            self.passed_count += 1
            status = "✅ PASS"
        else:
            self.failed_count += 1
            status = "❌ FAIL"
        self.results.append({
            "test_id": test_id,
            "description": description,
            "status": status,
            "passed": passed,
            "details": details
        })
        print(f"[{status}] {test_id}: {description}")
        if details:
            print(f"       -> {details}")

    def run_all(self):
        print("=" * 80)
        print("🚀 RUNNING END-TO-END VERIFICATION OF ALL 5 IMAGE ISSUES & 10 CATEGORY ASPECTS")
        print("=" * 80)

        # -------------------------------------------------------------
        # Part 1: The 5 Image Issues
        # -------------------------------------------------------------
        print("\n--- PART 1: The 5 User-Reported Image Issues ---")

        # Image 5: "Find cameras available through auction or Buy It Now" -> Checkout Collision
        q_img5 = "Find cameras available through auction or Buy It Now"
        active_state = {
            "active_selected_item": {"title": 'ATT 6.5" SMART PHONE', "itemId": "123"},
            "is_item_screen_open": True
        }
        is_checkout = MultiTurnMerger.is_buy_checkout_intent(q_img5, active_state)
        c_img5 = ConstraintParser._deterministic_fallback(q_img5)
        clean_q5 = c_img5.get("search_query", "")
        b_opt5 = c_img5.get("buying_option")
        pass_img5 = (not is_checkout) and (clean_q5.lower() == "cameras") and (b_opt5 == "ALL")
        self.record(
            "IMG-05",
            "Intent Collision: 'Find cameras... auction or Buy It Now' must NOT trigger checkout",
            pass_img5,
            f"is_checkout={is_checkout}, query='{clean_q5}', buying_option='{b_opt5}'"
        )

        # Image 6: "Find expensive gaming laptops that available through Best Offer"
        q_img6 = "Find expensive gaming laptops that available through Best Offer"
        c_img6 = ConstraintParser._deterministic_fallback(q_img6)
        api_img6 = AspectCompiler.compile(c_img6)
        url_img6 = AspectCompiler.compile_mobile_search_url(c_img6)
        pass_img6 = (
            c_img6.get("buying_option") == "BEST_OFFER" and
            "buyingOptions:{BEST_OFFER}" in api_img6.get("filter", "") and
            "LH_BO=1" in url_img6
        )
        self.record(
            "IMG-06",
            "Buying Format: 'Best Offer' extraction and LH_BO=1 compilation",
            pass_img6,
            f"buying_option={c_img6.get('buying_option')}, URL has LH_BO=1: {'LH_BO=1' in url_img6}"
        )

        # Image 7 & 8: Bottom Switch Toggles (Deals & Savings, Price Range, Used)
        q_img78 = "Find used Dell laptops between $300 and $600 with Deals and Savings"
        c_img78 = ConstraintParser._deterministic_fallback(q_img78)
        url_img78 = AspectCompiler.compile_mobile_search_url(c_img78)
        pass_img78 = (
            c_img78.get("price_min") == 300.0 and
            c_img78.get("price_max") == 600.0 and
            c_img78.get("deals_and_savings") is True and
            "LH_Deals=1" in url_img78 and
            hasattr(MobileSession, "toggle_switch_filter_on_screen")
        )
        self.record(
            "IMG-07-08",
            "Bottom Switches: Deals & Savings toggle switch extraction & URL compilation",
            pass_img78,
            f"min={c_img78.get('price_min')}, max={c_img78.get('price_max')}, deals_and_savings={c_img78.get('deals_and_savings')}, LH_Deals=1 in url: {'LH_Deals=1' in url_img78}"
        )

        # Image 1 & 8: Location Filter ("for Asia")
        q_img1 = "Find ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition for Asia"
        c_img1 = ConstraintParser._deterministic_fallback(q_img1)
        api_img1 = AspectCompiler.compile(c_img1)
        url_img1 = AspectCompiler.compile_mobile_search_url(c_img1)
        pass_img1 = (
            c_img1.get("item_location") == "Asia" and
            "itemLocationCountry:CN|JP|KR|SG|TW|IN" in api_img1.get("filter", "") and
            "LH_PrefLoc=2" in url_img1
        )
        self.record(
            "IMG-01",
            "Location Filter: 'for Asia' mapped to CN|JP|KR|SG|TW|IN and LH_PrefLoc=2",
            pass_img1,
            f"item_location='{c_img1.get('item_location')}', Browse API filter='{api_img1.get('filter')}'"
        )

        # Image 9: Sort Filter ("ending soonest")
        q_img9 = "Find auction watches under $1,000 ending soonest"
        c_img9 = ConstraintParser._deterministic_fallback(q_img9)
        api_img9 = AspectCompiler.compile(c_img9)
        url_img9 = AspectCompiler.compile_mobile_search_url(c_img9)
        pass_img9 = (
            c_img9.get("sort") == "ending_soonest" and
            c_img9.get("buying_option") == "AUCTION" and
            api_img9.get("sort") == "endingSoonest" and
            "_sop=1" in url_img9
        )
        self.record(
            "IMG-09",
            "Sort Filter: 'ending soonest' mapped to _sop=1 and sort=endingSoonest",
            pass_img9,
            f"sort={c_img9.get('sort')}, api_sort={api_img9.get('sort')}, _sop=1 in URL: {'_sop=1' in url_img9}"
        )

        # -------------------------------------------------------------
        # Part 2: Category Aspects AS01 to AS10
        # -------------------------------------------------------------
        print("\n--- PART 2: Category Aspects AS01 to AS10 ---")

        # AS01: iPhones with 256GB storage
        q_as01 = "Find iPhones with 256GB storage"
        c_as01 = ConstraintParser._deterministic_fallback(q_as01)
        api_as01 = AspectCompiler.compile(c_as01)
        pass_as01 = (
            c_as01.get("category_id") == "9355" and
            c_as01["aspect_filters"].get("Storage Capacity") == ["256 GB"] and
            "Storage Capacity:{256 GB}" in api_as01.get("aspect_filter", "")
        )
        # Verify title downgrade protection
        item_bad_as01 = {"title": "Apple iPhone 13 Pro 128GB Unlocked", "price": {"value": "450"}}
        val_pass, _, _ = ItemValidator.validate_item(item_bad_as01, c_as01)
        pass_as01 = pass_as01 and (val_pass is False)
        self.record(
            "AS01",
            "iPhones with 256GB storage (Space Normalization & Downgrade Protection)",
            pass_as01,
            f"aspects={c_as01.get('aspect_filters')}, downgraded item rejected: {val_pass is False}"
        )

        # AS02: Samsung phones in black
        q_as02 = "Find Samsung phones in black"
        c_as02 = ConstraintParser._deterministic_fallback(q_as02)
        api_as02 = AspectCompiler.compile(c_as02)
        pass_as02 = (
            c_as02.get("category_id") == "9355" and
            c_as02["aspect_filters"].get("Brand") == ["Samsung"] and
            c_as02["aspect_filters"].get("Color") == ["Black"] and
            "Color:{Black}" in api_as02.get("aspect_filter", "")
        )
        self.record(
            "AS02",
            "Samsung phones in black (Color & Brand Aspect)",
            pass_as02,
            f"aspects={c_as02.get('aspect_filters')}"
        )

        # AS03: Nike shoes in size 10
        q_as03 = "Find Nike shoes in size 10"
        c_as03 = ConstraintParser._deterministic_fallback(q_as03)
        api_as03 = AspectCompiler.compile(c_as03)
        pass_as03 = (
            c_as03.get("category_id") == "93427" and
            c_as03["aspect_filters"].get("Brand") == ["Nike"] and
            c_as03["aspect_filters"].get("US Shoe Size") == ["10"] and
            "US Shoe Size:{10}" in api_as03.get("aspect_filter", "")
        )
        self.record(
            "AS03",
            "Nike shoes in size 10 (US Shoe Size & Category 93427)",
            pass_as03,
            f"cat={c_as03.get('category_id')}, aspects={c_as03.get('aspect_filters')}"
        )

        # AS04: Men's T-shirts in size Large
        q_as04 = "Find men's T-shirts in size Large"
        c_as04 = ConstraintParser._deterministic_fallback(q_as04)
        api_as04 = AspectCompiler.compile(c_as04)
        pass_as04 = (
            c_as04.get("category_id") == "15687" and
            c_as04["aspect_filters"].get("Department") == ["Men"] and
            c_as04["aspect_filters"].get("Size") == ["Large"] and
            "Size:{Large}" in api_as04.get("aspect_filter", "")
        )
        self.record(
            "AS04",
            "Men's T-shirts in size Large (Alpha Size Large & Category 15687)",
            pass_as04,
            f"cat={c_as04.get('category_id')}, aspects={c_as04.get('aspect_filters')}"
        )

        # AS05: Canon cameras with 24 megapixels
        q_as05 = "Find Canon cameras with 24 megapixels"
        c_as05 = ConstraintParser._deterministic_fallback(q_as05)
        api_as05 = AspectCompiler.compile(c_as05)
        pass_as05 = (
            c_as05.get("category_id") == "31388" and
            c_as05["aspect_filters"].get("Brand") == ["Canon"] and
            c_as05["aspect_filters"].get("Maximum Resolution") == ["24 MP"] and
            "Maximum Resolution:{24 MP}" in api_as05.get("aspect_filter", "")
        )
        self.record(
            "AS05",
            "Canon cameras with 24 megapixels (Space Normalized 24 MP & Category 31388)",
            pass_as05,
            f"cat={c_as05.get('category_id')}, aspects={c_as05.get('aspect_filters')}"
        )

        # AS06: Laptops with 16GB RAM
        q_as06 = "Find laptops with 16GB RAM"
        c_as06 = ConstraintParser._deterministic_fallback(q_as06)
        api_as06 = AspectCompiler.compile(c_as06)
        pass_as06 = (
            c_as06.get("category_id") == "177" and
            c_as06["aspect_filters"].get("RAM Size") == ["16 GB"] and
            "RAM Size:{16 GB}" in api_as06.get("aspect_filter", "")
        )
        self.record(
            "AS06",
            "Laptops with 16GB RAM (Space Normalized 16 GB & Category 177)",
            pass_as06,
            f"cat={c_as06.get('category_id')}, aspects={c_as06.get('aspect_filters')}"
        )

        # AS07: Watches with a stainless-steel band
        q_as07 = "Find watches with a stainless-steel band"
        c_as07 = ConstraintParser._deterministic_fallback(q_as07)
        api_as07 = AspectCompiler.compile(c_as07)
        pass_as07 = (
            c_as07.get("category_id") == "178893" and
            c_as07["aspect_filters"].get("Band Material") == ["Stainless Steel"] and
            "Band Material:{Stainless Steel}" in api_as07.get("aspect_filter", "")
        )
        self.record(
            "AS07",
            "Watches with stainless-steel band (Band Material & Category 178893)",
            pass_as07,
            f"cat={c_as07.get('category_id')}, aspects={c_as07.get('aspect_filters')}"
        )

        # AS08: Gaming laptops with an NVIDIA RTX graphics card
        q_as08 = "Find gaming laptops with an NVIDIA RTX graphics card"
        c_as08 = ConstraintParser._deterministic_fallback(q_as08)
        api_as08 = AspectCompiler.compile(c_as08)
        pass_as08 = (
            c_as08.get("category_id") == "177" and
            "NVIDIA RTX" in c_as08["aspect_filters"].get("GPU", []) and
            "GPU:{NVIDIA RTX}" in api_as08.get("aspect_filter", "")
        )
        self.record(
            "AS08",
            "Gaming laptops with NVIDIA RTX (GPU Aspect & Category 177)",
            pass_as08,
            f"cat={c_as08.get('category_id')}, aspects={c_as08.get('aspect_filters')}"
        )

        # AS09: Dresses made of cotton
        q_as09 = "Find dresses made of cotton"
        c_as09 = ConstraintParser._deterministic_fallback(q_as09)
        api_as09 = AspectCompiler.compile(c_as09)
        pass_as09 = (
            c_as09.get("category_id") == "63861" and
            c_as09["aspect_filters"].get("Material") == ["Cotton"] and
            "Material:{Cotton}" in api_as09.get("aspect_filter", "")
        )
        self.record(
            "AS09",
            "Dresses made of cotton (Material: Cotton & Category 63861)",
            pass_as09,
            f"cat={c_as09.get('category_id')}, aspects={c_as09.get('aspect_filters')}"
        )

        # AS10: Car floor mats compatible with a 2020 Toyota Camry
        q_as10 = "Find car floor mats compatible with a 2020 Toyota Camry"
        c_as10 = ConstraintParser._deterministic_fallback(q_as10)
        api_as10 = AspectCompiler.compile(c_as10)
        pass_as10 = (
            c_as10.get("category_id") == "33697" and
            c_as10["aspect_filters"].get("Compatible Year") == ["2020"] and
            c_as10["aspect_filters"].get("Make") == ["Toyota"] and
            c_as10["aspect_filters"].get("Model") == ["Camry"] and
            "Compatible Year:{2020}" in api_as10.get("aspect_filter", "") and
            "Make:{Toyota}" in api_as10.get("aspect_filter", "") and
            "Model:{Camry}" in api_as10.get("aspect_filter", "")
        )
        self.record(
            "AS10",
            "Car floor mats compatible with 2020 Toyota Camry (Category 33697 & Vehicle Fitment)",
            pass_as10,
            f"cat={c_as10.get('category_id')}, aspects={c_as10.get('aspect_filters')}"
        )

        # -------------------------------------------------------------
        # Part 3: Conversational Multi-Turn Followup Merging
        # -------------------------------------------------------------
        print("\n--- PART 3: Conversational Followup Merging ---")
        turn1 = QueryParser.parse_deterministic("Find running shoes under $120")
        turn2 = QueryParser.parse_deterministic("only size 10 in black")
        merged = FollowupMerger.merge(turn1, turn2)

        pass_merger = (
            merged.query == "Running Shoes" and
            merged.get_constraint("price").value == 120.0 and
            merged.get_constraint("shoe_size").value == "10" and
            merged.get_constraint("color").value == "Black"
        )
        self.record(
            "MERGER",
            "Multi-Turn Followup: 'only size 10 in black' merged into Running Shoes",
            pass_merger,
            f"query='{merged.query}', price={merged.get_constraint('price').value}, shoe_size={merged.get_constraint('shoe_size').value}, color={merged.get_constraint('color').value}"
        )

        # -------------------------------------------------------------
        # Part 4: Zero Query Leakage Safeguard
        # -------------------------------------------------------------
        print("\n--- PART 4: Zero Query Leakage Safeguard ---")
        q_leakage = "under $500 refurbished in US only"
        c_leakage = ConstraintParser._deterministic_fallback(q_leakage)
        sq_leak = c_leakage.get("search_query", "")
        pass_leakage = (
            sq_leak != "" and
            "under" not in sq_leak.lower() and
            "500" not in sq_leak and
            "refurbished" not in sq_leak.lower()
        )
        self.record(
            "LEAKAGE",
            "Zero Query Leakage: Uncleaned modifiers do not leak into search bar",
            pass_leakage,
            f"Clean search query='{sq_leak}', price_max={c_leakage.get('price_max')}"
        )

        # -------------------------------------------------------------
        # Summary
        # -------------------------------------------------------------
        print("\n" + "=" * 80)
        total = self.passed_count + self.failed_count
        print(f"📊 FINAL VERIFICATION SCORECARD: {self.passed_count}/{total} PASSED ({(self.passed_count/total)*100:.1f}%)")
        print("=" * 80)
        
        return self.failed_count == 0

if __name__ == "__main__":
    runner = VerificationRunner()
    success = runner.run_all()
    if not success:
        sys.exit(1)
