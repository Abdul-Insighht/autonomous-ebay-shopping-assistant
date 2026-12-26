from typing import Any, Dict, List, Optional
import math


def calculate_metrics(validation_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Calculates post-filtering accuracy metrics across candidate product evaluations.
    Distinguishes verified matches, known false positives, and unknown data items.
    Unknown attributes are NEVER counted as verified matches.
    """
    total = len(validation_rows)
    passed = sum(row.get("overall") == "pass" for row in validation_rows)
    failed = sum(row.get("overall") == "fail" for row in validation_rows)
    unknown = sum(row.get("overall") == "unknown" for row in validation_rows)
    known = passed + failed

    return {
        "total_items": total,
        "verified_matches": passed,
        "known_false_positives": failed,
        "unknown_items": unknown,
        "verified_precision": (passed / known if known else None),
        "strict_verified_match_rate": (passed / total if total else None),
        "unknown_rate": (unknown / total if total else None),
    }


def calculate_p95_latency(latency_samples_ms: List[float]) -> Optional[float]:
    """
    Computes the 95th-percentile latency across a list of API call durations in milliseconds.

    Uses nearest-rank method (floor index), which is standard in SRE practice:
        p95_index = ceil(0.95 * N) - 1

    Returns None if the list is empty.
    """
    if not latency_samples_ms:
        return None
    sorted_samples = sorted(latency_samples_ms)
    n = len(sorted_samples)
    idx = math.ceil(0.95 * n) - 1
    idx = max(0, min(idx, n - 1))
    return round(sorted_samples[idx], 1)


def calculate_api_filter_coverage(enforced_filters: int, total_website_filters: int) -> float:
    """Calculates percentage of website filters successfully enforced through API."""
    if total_website_filters <= 0:
        return 0.0
    return round((enforced_filters / total_website_filters) * 100.0, 2)


def calculate_mobile_filter_coverage(mobile_filters: int, total_website_filters: int) -> float:
    """Calculates percentage of website filters available in mobile app."""
    if total_website_filters <= 0:
        return 0.0
    return round((mobile_filters / total_website_filters) * 100.0, 2)


def calculate_channel_coverage_matrix(
    website_filter_count: int,
    android_filter_count: int,
    ios_filter_count: int,
    browse_api_native_count: int,
    taxonomy_aspect_count: int,
) -> Dict[str, Any]:
    """
    Build a structured Website vs Mobile vs API filter coverage matrix report.

    Provides the quantitative comparison the architectural analysis requires:
      - How many filters each channel exposes
      - Mobile vs website coverage ratio
      - API native enforcement ratio vs website
      - Combined API-enforceable count (field filters + aspect filters)
    """
    api_total = browse_api_native_count + taxonomy_aspect_count
    return {
        "website_filter_count": website_filter_count,
        "android_filter_count": android_filter_count,
        "ios_filter_count": ios_filter_count,
        "browse_api_native_filter_count": browse_api_native_count,
        "taxonomy_aspect_count": taxonomy_aspect_count,
        "api_total_enforceable": api_total,
        "android_vs_website_pct": calculate_mobile_filter_coverage(android_filter_count, website_filter_count),
        "ios_vs_website_pct": calculate_mobile_filter_coverage(ios_filter_count, website_filter_count),
        "api_vs_website_pct": calculate_api_filter_coverage(api_total, website_filter_count),
        "browse_api_vs_website_pct": calculate_api_filter_coverage(browse_api_native_count, website_filter_count),
    }


class FilterAcceptanceEvaluator:
    """Evaluates filter test results against architectural quantitative benchmarks."""

    TARGET_INTENT_IDENTIFICATION: float = 0.98   # >= 98%
    TARGET_API_MAPPING: float = 0.99             # >= 99%
    TARGET_PRECISION: float = 0.99               # >= 99%

    @classmethod
    def evaluate(
        cls,
        identified_constraints: int,
        total_user_constraints: int,
        mapped_filters: int,
        total_supported_filters: int,
        verified_matches: int,
        known_evaluated_matches: int,
    ) -> Dict[str, Any]:
        intent_rate = (identified_constraints / total_user_constraints) if total_user_constraints else 1.0
        mapping_rate = (mapped_filters / total_supported_filters) if total_supported_filters else 1.0
        precision_rate = (verified_matches / known_evaluated_matches) if known_evaluated_matches else 1.0

        meets_intent = intent_rate >= cls.TARGET_INTENT_IDENTIFICATION
        meets_mapping = mapping_rate >= cls.TARGET_API_MAPPING
        meets_precision = precision_rate >= cls.TARGET_PRECISION

        ready_for_production = meets_intent and meets_mapping and meets_precision

        return {
            "intent_identification_rate": round(intent_rate, 4),
            "meets_intent_target": meets_intent,
            "api_mapping_rate": round(mapping_rate, 4),
            "meets_mapping_target": meets_mapping,
            "precision_rate": round(precision_rate, 4),
            "meets_precision_target": meets_precision,
            "ready_for_production": ready_for_production,
        }
