"""Read-only local SQLite ownership audit; never guesses historical reassignment.

Usage: python scripts/audit_task_ownership.py path/to/ebay_assistant.db
Run against a SQLite export when production uses PostgreSQL.
"""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.conversation.task_integrity import distinct_product


def audit(database, task_id=None):
    conn = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    findings = []
    try:
        sql = "SELECT id, state_json FROM shopping_tasks"
        if task_id:
            sql += " WHERE id=?"
        for task in conn.execute(sql, (task_id,) if task_id else ()):
            intents = list(conn.execute(
                "SELECT intent_id, product_category FROM shopping_intents WHERE blueprint_task_id=?",
                (task["id"],),
            ))
            conflicts = []
            for index, left in enumerate(intents):
                for right in intents[index + 1:]:
                    if distinct_product(left["product_category"], right["product_category"]):
                        conflicts.append([left["intent_id"], right["intent_id"]])
            state = json.loads(task["state_json"] or "{}")
            active = {r[0] for r in conn.execute(
                "SELECT requirement_key FROM task_constraints WHERE task_id=? AND status='ACTIVE'",
                (task["id"],),
            )}
            stale = sorted(set(state.get("known_preferences") or {}) - active)
            if conflicts or stale:
                findings.append({"task_id": task["id"], "conflicting_intent_pairs": conflicts,
                                 "noncanonical_snapshot_keys": stale,
                                 "action": "review original user messages; preserve history"})
    finally:
        conn.close()
    return {"mode": "read_only", "findings": findings, "affected_tasks": len(findings)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--task-id", help="Inspect one task without scanning unrelated history")
    args = parser.parse_args()
    print(json.dumps(audit(args.database, args.task_id), indent=2))
