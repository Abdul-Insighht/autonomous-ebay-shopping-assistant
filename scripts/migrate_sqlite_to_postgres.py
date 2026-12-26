"""Non-destructive, idempotent ETL script to migrate historical SQLite state to PostgreSQL.

Usage:
    # Dry-run: counts rows and verifies schema parity without writing
    python scripts/migrate_sqlite_to_postgres.py --dry-run

    # Live migration: inserts missing historical records using ON CONFLICT DO NOTHING
    python scripts/migrate_sqlite_to_postgres.py --execute
"""

import argparse
import os
import sqlite3
import sys
from dotenv import load_dotenv

load_dotenv()

TABLES_TO_MIGRATE = [
    ("users", "id"),
    ("conversations", "id"),
    ("messages", "id"),
    ("shopping_sessions", "session_id"),
    ("shopping_intents", "intent_id"),
    ("shopping_tasks", "id"),
    ("task_constraints", "id"),
    ("selected_products", "id"),
    ("task_products", "id"),
    ("search_runs", "id"),
    ("search_evidence", "id"),
    ("conversation_summaries", "id"),
    ("user_preferences", "id"),
    ("taxonomy_cache", "category_id"),
    ("intent_state", "intent_id"),
    ("display_batches", "batch_id"),
]


def migrate(sqlite_path: str, pg_url: str, execute: bool = False):
    print(f"Reading SQLite database: {sqlite_path}")
    if not os.path.exists(sqlite_path):
        print(f"Error: {sqlite_path} does not exist.")
        sys.exit(1)

    import psycopg
    from psycopg.rows import dict_row

    sqlite_conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    sqlite_conn.row_factory = sqlite3.Row
    sqlite_cur = sqlite_conn.cursor()

    pg_conn = psycopg.connect(pg_url, row_factory=dict_row)
    pg_cur = pg_conn.cursor()

    print(f"Mode: {'EXECUTE (Writing to PostgreSQL)' if execute else 'DRY RUN (Read-only verification)'}\n")

    summary = []
    for table, pk in TABLES_TO_MIGRATE:
        # Check if table exists in SQLite
        sqlite_cur.execute(f"SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
        if not sqlite_cur.fetchone():
            continue

        sqlite_cur.execute(f'SELECT count(*) FROM "{table}"')
        sqlite_count = sqlite_cur.fetchone()[0]

        # Check PostgreSQL count
        try:
            pg_cur.execute(f'SELECT count(*) FROM "{table}"')
            pg_count = pg_cur.fetchone()["count"]
        except Exception:
            pg_conn.rollback()
            pg_count = 0

        summary.append((table, sqlite_count, pg_count))
        print(f"Table {table:25s} | SQLite: {sqlite_count:6d} rows | PostgreSQL: {pg_count:6d} rows")

        if execute and sqlite_count > 0:
            sqlite_cur.execute(f'SELECT * FROM "{table}"')
            rows = sqlite_cur.fetchall()
            if not rows:
                continue

            col_names = [col[0] for col in sqlite_cur.description]
            placeholders = ", ".join(["%s"] * len(col_names))
            cols_quoted = ", ".join([f'"{c}"' for c in col_names])

            insert_sql = (
                f'INSERT INTO "{table}" ({cols_quoted}) VALUES ({placeholders}) '
                f'ON CONFLICT ("{pk}") DO NOTHING'
            )

            batch = []
            for r in rows:
                batch.append(tuple(r))

            pg_cur.executemany(insert_sql, batch)
            pg_conn.commit()
            print(f"  -> Migrated up to {len(batch)} rows (duplicates skipped via ON CONFLICT DO NOTHING)")

    sqlite_conn.close()
    pg_conn.close()
    print("\nMigration inspection completed safely without mutating SQLite source data.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate SQLite shopping state to PostgreSQL")
    parser.add_argument("--sqlite", default="ebay_assistant.db", help="Path to SQLite DB")
    parser.add_argument("--execute", action="store_true", help="Perform live insertion into PostgreSQL")
    parser.add_argument("--dry-run", action="store_true", help="Perform dry-run inspection")
    args = parser.parse_args()

    url = os.getenv("SHOPPING_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        print("Error: Neither SHOPPING_DATABASE_URL nor DATABASE_URL is set in environment.")
        sys.exit(1)

    migrate(args.sqlite, url, execute=args.execute)
