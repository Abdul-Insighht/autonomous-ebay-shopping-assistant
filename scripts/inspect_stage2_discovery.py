"""Inspect Stage 1 -> live Stage 2 -> Browse compilation without phone actions."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.client import EbayBrowseClient


async def inspect(queries, repeat, category_id=None):
    runs = []
    for query in queries:
        for iteration in range(repeat):
            constraints = ConstraintParser._deterministic_fallback(query)
            if category_id:
                constraints["explicit_category_id"] = category_id
            result = await EbayBrowseClient.search(constraints)
            record = {"query": query, "iteration": iteration+1, "input_source": "DETERMINISTIC_PARSER",
                      "params": result["params"], "api_status": result["api_status"],
                      "api_error": result["api_error"], "api_warnings": result["warnings"],
                      "raw_candidate_count": result["raw_count"], "retained_candidate_count": result["verified_count"],
                      "resolved_filters": result["resolved_filters"], "discovery_report": result["discovery_report"]}
            runs.append(record)
            print(json.dumps(record, ensure_ascii=True), flush=True)
    return runs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queries", nargs="+")
    parser.add_argument("--repeat", type=int, choices=(1, 2), default=1)
    parser.add_argument("--output", help="Optional JSON artifact path inside this workspace")
    parser.add_argument("--category-id", help="Optional explicit leaf category to validate against the live tree")
    args = parser.parse_args()
    output = (ROOT / args.output).resolve() if args.output else None
    if output and not output.is_relative_to(ROOT):
        parser.error("Output must stay inside this workspace")
    records = asyncio.run(inspect(args.queries, args.repeat, args.category_id))
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(records, indent=2), encoding="utf-8")
