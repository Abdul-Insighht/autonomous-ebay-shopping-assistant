import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath("."))

from backend.filters.mobile_runtime import VerifiedFilters


class MockMobileRuntime(VerifiedFilters):
    def __init__(self):
        self.screen_revision = 1
        self.popular_filter_events = []
        self.native_control_events = []
        self.drawer_opened = False

    async def get_fresh_elements(self, max_wait=3):
        return []

    async def fast_tap_aspect_pills(self, constraints):
        return []

    async def inspect_committed_results(self):
        return {"page_verified": True, "status": "RESULTS_PAGE"}

    async def open_filter_screen_on_phone(self):
        self.drawer_opened = True
        return True


async def main():
    print("Initializing MockMobileRuntime...")
    bot = MockMobileRuntime()

    # Case 1: URL-Only Filters (Category, Price, Condition, Free Shipping)
    print("Testing Case 1: URL-Only filters...")
    constraints_url = {
        "category_id": 177,
        "price_max": 500,
        "conditions": ["Refurbished"],
        "free_shipping": True,
        "sort": "price_asc",
    }
    result = await bot.apply_all_filters_on_phone(constraints_url)
    assert not bot.drawer_opened, "Error: Drawer opened for URL-only filters!"
    assert result["status"] == "PASS_UI"
    assert result["verification_scope"] == "URL_NATIVE_AND_POPULAR_FILTERS"
    print("  [SUCCESS] Case 1 passed! Filter drawer was NOT opened (0s latency).")

    # Case 2: In-Drawer Early Exit on Aspect Completion
    print("Testing Case 2: In-Drawer Early Exit...")
    bot2 = MockMobileRuntime()
    sub_filter_calls = []

    async def mock_sub(field, val):
        sub_filter_calls.append((field, val))
        return True

    async def mock_commit():
        bot2.committed = True
        return True

    async def mock_return():
        return True

    bot2.apply_sub_filter_on_screen = mock_sub
    bot2.apply_and_show_results = mock_commit
    bot2._return_to_filter_sheet = mock_return
    bot2.committed = False

    constraints_drawer = {
        "category_id": 177,
        "aspect_filters": {"RAM Size": ["16 GB"]},
    }
    result2 = await bot2.apply_all_filters_on_phone(constraints_drawer)
    assert bot2.drawer_opened, "Drawer should open for aspect filter"
    assert len(sub_filter_calls) == 1, f"Expected 1 sub-filter, got {len(sub_filter_calls)}"
    assert bot2.committed, "Early exit should have committed results"
    assert result2["verification_scope"] == "STATE_AWARE_EARLY_EXIT"
    assert result2["status"] == "PASS_UI"
    print("  [SUCCESS] Case 2 passed! Early exit triggered immediately after RAM Size!")

    print("\n" + "="*50)
    print("ALL RUNTIME GATEKEEPER & EARLY-EXIT TESTS PASSED!")
    print("="*50)


if __name__ == "__main__":
    asyncio.run(main())

