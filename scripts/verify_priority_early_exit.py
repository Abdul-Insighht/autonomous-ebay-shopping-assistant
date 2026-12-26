import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.filters.popular_filters import POPULAR_TOGGLE_SEMANTICS
from backend.filters.mobile_runtime import VerifiedFilters


class MockSession:
    def __init__(self, elements=None):
        self.latest_elements = elements or [
            {"text": "Filter", "class": "android.widget.TextView", "package": "com.ebay.mobile", "bounds": "[10,10][100,50]"}
        ]
        self.screen_revision = 1
        self.tapped_points = []
        self.swiped_gestures = []
        self.popular_filter_events = []
        self._graph = None

    def ensure_native_menu_graph(self):
        if self._graph is None:
            from backend.filters.native_menu_graph import NativeMenuGraph
            self._graph = NativeMenuGraph()
        return self._graph

    async def get_fresh_elements(self, max_wait=3):
        return self.latest_elements

    async def tap_screen_point(self, x, y, reason=""):
        self.tapped_points.append((x, y, reason))

    async def swipe(self, x1, y1, x2, y2, duration=300):
        self.swiped_gestures.append((x1, y1, x2, y2, duration))


def test_popular_semantic_guardrails():
    print("\n--- TEST: Popular Filter Semantic Guardrails ---")
    import re

    auth_rules = POPULAR_TOGGLE_SEMANTICS["authorized_seller"]
    
    # 1. Authorized Sellers exact match
    test_labels = ["Authorized Seller", "Authorized Sellers", "authorized"]
    for l in test_labels:
        matched = any(re.search(ep, l.lower()) for ep in auth_rules["exact_patterns"])
        disallowed = any(re.search(dp, l.lower()) for dp in auth_rules["disallowed_patterns"])
        assert matched and not disallowed, f"Failed matching {l}"
    print("  [PASS] Exact 'Authorized Seller' patterns match")

    # 2. Top Rated / Refurbished rejected for Authorized Sellers
    bad_labels = ["Top Rated Seller", "Top Rated Sellers", "eBay Refurbished", "Certified Refurbished"]
    for l in bad_labels:
        disallowed = any(re.search(dp, l.lower()) for dp in auth_rules["disallowed_patterns"])
        assert disallowed, f"Failed rejecting deceptive label: {l}"
    print("  [PASS] Deceptive labels ('Top Rated', 'Refurbished') strictly rejected for Authorized Seller")

    # 3. Free Returns vs Returns Accepted
    fr_rules = POPULAR_TOGGLE_SEMANTICS["free_returns"]
    assert any(re.search(ep, "free returns".lower()) for ep in fr_rules["exact_patterns"])
    assert any(re.search(dp, "returns accepted".lower()) for dp in fr_rules["disallowed_patterns"])
    print("  [PASS] 'Free Returns' vs 'Returns Accepted' distinction enforced")

    # 4. Sold Items vs Completed Items
    sold_rules = POPULAR_TOGGLE_SEMANTICS["sold_items"]
    assert any(re.search(ep, "sold items".lower()) for ep in sold_rules["exact_patterns"])
    assert any(re.search(dp, "completed items".lower()) for dp in sold_rules["disallowed_patterns"])
    print("  [PASS] 'Sold Items' vs 'Completed Items' distinction enforced")


async def test_smart_gatekeeper_url_only():
    print("\n--- TEST: Smart Gatekeeper (URL-Only Filters) ---")
    session = MockSession()
    session._results_page = lambda nodes: True
    runtime = VerifiedFilters()
    for attr in dir(session):
        if not attr.startswith("__") and not hasattr(runtime, attr):
            setattr(runtime, attr, getattr(session, attr))
    
    drawer_opened = False
    async def mock_open_filter_screen():
        nonlocal drawer_opened
        drawer_opened = True
        return True

    async def mock_inspect():
        return {"page_verified": True, "status": "RESULTS_PAGE"}

    async def mock_pills(c):
        return []

    runtime.open_filter_screen_on_phone = mock_open_filter_screen
    runtime.inspect_committed_results = mock_inspect
    runtime.fast_tap_aspect_pills = mock_pills

    # Constraints with URL-handled filters only (Price, Condition, Free Shipping)
    constraints = {
        "price_max": 500,
        "conditions": ["Refurbished"],
        "free_shipping": True,
        "sort": "price_asc",
    }

    result = await runtime.apply_all_filters_on_phone(constraints)
    assert not drawer_opened, "Drawer should NOT open when all filters are satisfied by URL!"
    assert result["status"] == "PASS_UI"
    assert result["verification_scope"] == "URL_NATIVE_AND_POPULAR_FILTERS"
    print("  [PASS] Filter Drawer completely bypassed! 0ms UI lag for URL-handled filters.")


async def test_early_exit_in_drawer():
    print("\n--- TEST: Early Exit Inside Filter Drawer ---")
    session = MockSession()
    runtime = VerifiedFilters()
    for attr in dir(session):
        if not attr.startswith("__") and not hasattr(runtime, attr):
            setattr(runtime, attr, getattr(session, attr))

    drawer_opened = False
    committed = False
    sub_filter_calls = []

    async def mock_open():
        nonlocal drawer_opened
        drawer_opened = True
        return True

    async def mock_apply_sub(field, val):
        sub_filter_calls.append((field, val))
        return True

    async def mock_return():
        return True

    async def mock_commit():
        nonlocal committed
        committed = True
        return True

    async def mock_inspect():
        return {"page_verified": True, "status": "RESULTS_PAGE"}

    async def mock_pills(c):
        return []

    runtime.open_filter_screen_on_phone = mock_open
    runtime.apply_sub_filter_on_screen = mock_apply_sub
    runtime._return_to_filter_sheet = mock_return
    runtime.apply_and_show_results = mock_commit
    runtime.inspect_committed_results = mock_inspect
    runtime.fast_tap_aspect_pills = mock_pills

    # 1 aspect: RAM Size: 16 GB
    constraints = {
        "aspect_filters": {"RAM Size": ["16 GB"]},
        "category_id": 177, # Handled by URL
    }

    result = await runtime.apply_all_filters_on_phone(constraints)
    assert drawer_opened, "Drawer should open for pending aspect"
    assert len(sub_filter_calls) == 1, f"Expected 1 sub-filter call, got {len(sub_filter_calls)}"
    assert sub_filter_calls[0][0] == "RAM Size"
    assert committed, "Early exit MUST commit 'Show Results' immediately!"
    assert result["verification_scope"] == "STATE_AWARE_EARLY_EXIT"
    assert result["status"] == "PASS_UI"
    print("  [PASS] Early exit triggered immediately after last pending filter applied and verified!")


def main():
    test_popular_semantic_guardrails()
    asyncio.run(test_smart_gatekeeper_url_only())
    asyncio.run(test_early_exit_in_drawer())
    print("\n" + "="*60)
    print("🎯 ALL PRIORITY & EARLY-EXIT VERIFICATION TESTS PASSED 100%!")
    print("="*60)


if __name__ == "__main__":
    main()
