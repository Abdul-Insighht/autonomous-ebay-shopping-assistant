"""Phase 5 Recommendation Integrity: Provenance, Unsupported Filters & PASS/FAIL/UNKNOWN Tests."""

from backend.domain.recommendation_integrity import (
    ConstraintSource,
    RecommendationIntegrityEngine,
    VerificationVerdict,
)


def test_strict_pass_fail_unknown_across_unseen_categories():
    constraints = {
        "price_max": 300,
        "brand": "Breville",
        "aspect_filters": {"Type": ["Espresso Machine"], "Material": ["Stainless Steel"]},
        "exclusions": ["refurbished"],
    }

    # 1. PASS: All hard constraints explicitly supported
    pass_item = {
        "itemId": "v1|1|0",
        "title": "Breville Bambino Stainless Steel Espresso Machine",
        "price": {"value": "279.99", "currency": "USD"},
        "localizedAspects": [
            {"name": "Brand", "value": "Breville"},
            {"name": "Type", "value": "Espresso Machine"},
            {"name": "Material", "value": "Stainless Steel"},
        ],
    }
    # 2. UNKNOWN: No contradiction, but Material aspect is missing from title & aspects
    unknown_item = {
        "itemId": "v1|2|0",
        "title": "Breville Compact Espresso Machine",
        "price": {"value": "249.00", "currency": "USD"},
        "localizedAspects": [
            {"name": "Brand", "value": "Breville"},
            {"name": "Type", "value": "Espresso Machine"},
        ],
    }
    # 3. FAIL: Exceeds price_max and contains excluded word
    fail_item = {
        "itemId": "v1|3|0",
        "title": "Breville Refurbished Stainless Steel Espresso Machine",
        "price": {"value": "350.00", "currency": "USD"},
    }

    audit = RecommendationIntegrityEngine.audit_listings(
        [pass_item, unknown_item, fail_item], constraints
    )
    assert audit["summary"] == {"pass_count": 1, "unknown_count": 1, "fail_count": 1}
    assert pass_item["verification_status"] == VerificationVerdict.PASS.value
    assert unknown_item["verification_status"] == VerificationVerdict.UNKNOWN.value
    assert "aspect:Material" in unknown_item["unverified_constraints"]
    assert fail_item["verification_status"] == VerificationVerdict.FAIL.value


def test_constraint_provenance_and_unsupported_filter_disclosure():
    constraints = {
        "current_task_id": "task-unseen-99",
        "price_max": 150,
        "aspect_filters": {"Fuel Type": ["Propane"], "Waterproof Rating": ["IPX7"]},
    }
    unsupported = [{"name": "Waterproof Rating", "value": "IPX7"}]

    records = RecommendationIntegrityEngine.build_provenance_records(
        constraints, unsupported_filters=unsupported
    )
    by_attr = {r["attribute"]: r for r in records}

    assert by_attr["price_max"]["source"] == ConstraintSource.USER_EXPLICIT.value
    assert by_attr["price_max"]["status"] == "confirmed"
    assert by_attr["price_max"]["is_hard_constraint"] is True

    assert by_attr["aspect:Fuel Type"]["status"] == "confirmed"
    assert by_attr["aspect:Waterproof Rating"]["status"] == "unsupported"
    assert by_attr["aspect:Waterproof Rating"]["is_hard_constraint"] is False

    notice = RecommendationIntegrityEngine.format_unsupported_filter_notice(unsupported)
    assert "Waterproof Rating" in notice
    assert "not enforced" in notice
