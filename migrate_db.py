# migrate_db.py
from db import get_conn
from adaptive import init_adaptive_tables

def run_migration():
    conn = get_conn()
    cur = conn.cursor()
    try:
        cur.execute("ALTER TABLE sessions ADD COLUMN language TEXT")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE questions ADD COLUMN hints TEXT")
    except Exception:
        pass
    conn.commit()
    init_adaptive_tables()
    print("Migration complete. Adaptive tables created/ensured.")

if __name__ == "__main__":
    run_migration()
