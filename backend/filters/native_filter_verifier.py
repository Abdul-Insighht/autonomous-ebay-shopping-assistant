"""Post-commit verification: navigation and observation only, no filter mutations."""
import re
from decimal import Decimal, InvalidOperation

from backend.filters.native_control_executor import NativeControlExecutor


def input_matches(actual, expected, numeric=False):
    if not numeric:
        return str(actual or "").strip() == str(expected)
    try:
        value = Decimal(re.sub(r"[^\d.\-]", "", str(actual or "")))
        return value.is_finite() and value == Decimal(str(expected))
    except InvalidOperation:
        return False


class NativeFilterVerifier:
    def __init__(self, session):
        self.session = session
        self.outcomes = []

    async def verify(self, plans, commit_revision):
        for plan in plans:
            outcome = {"field": plan["field"], "status": "INCONCLUSIVE", "persisted": False,
                       "scope": "PREVIOUSLY_OBSERVED_CONTROLS", "checks": []}
            self.outcomes.append(outcome)
            reader = NativeControlExecutor(self.session)
            try:
                if "summary_label" in plan:
                    await reader.navigator.root()
                    control, _ = await reader.navigator.locate([plan["summary_label"]], roles={"MENU_LINK"})
                    matched = bool(control and reader.graph.current["revision"] > commit_revision and
                                   control["summary"].casefold() == plan["expected_summary"].casefold())
                    outcome.update(persisted=matched, status="PERSISTED" if matched else "PERSISTENCE_NOT_VERIFIED")
                    continue
                opened = await reader.open_field(plan["field"], enter_leaf=not any("summary" in c for c in plan["checks"]))
                if not opened:
                    outcome["reason"] = "Field not reached after commit"
                    continue
                await reader.navigator.observe()
                for check in plan["checks"]:
                    control, node = reader.graph.find_current(locator=check["locator"])
                    fresh = reader.graph.current["revision"] > commit_revision
                    matched = bool(fresh and control and node)
                    if matched:
                        matched = (control["selected"] == check["selected"] if "selected" in check else
                                   control["summary"].casefold() == check["summary"].casefold() if "summary" in check else
                                   input_matches(node.get("text"), check["input"], check.get("numeric", False)))
                    outcome["checks"].append({"locator": check["locator"], "matched": matched,
                                              "revision": reader.graph.current["revision"],
                                              "input_value_redacted": "input" in check})
                outcome["persisted"] = bool(outcome["checks"]) and all(c["matched"] for c in outcome["checks"])
                outcome["status"] = "PERSISTED" if outcome["persisted"] else "PERSISTENCE_NOT_VERIFIED"
            except (RuntimeError, TimeoutError) as exc:
                outcome["reason"] = str(exc)
        return self.outcomes
