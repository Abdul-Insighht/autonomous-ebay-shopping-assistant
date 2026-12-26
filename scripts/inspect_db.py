import sqlite3

for db_name in ['artemis.db', 'artemis_memory.db', 'ebay_assistant.db']:
    try:
        conn = sqlite3.connect(db_name)
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [t[0] for t in c.fetchall()]
        print(f"{db_name}: tables={tables}")
        for t in tables:
            c.execute(f"SELECT COUNT(*) FROM [{t}];")
            count = c.fetchone()[0]
            print(f"  {t}: {count} rows")
            try:
                c.execute(f"SELECT * FROM [{t}] ORDER BY rowid DESC LIMIT 10;")
                rows = c.fetchall()
                for r in rows:
                    r_str = str(r)
                    if any(w in r_str.lower() for w in ["umberella", "umbrella", "beach", "undwer"]):
                        print(f"    MATCH in {t}: {r_str[:300]}")
            except Exception as e:
                pass
        conn.close()
    except Exception as e:
        print(f"{db_name} error: {e}")
