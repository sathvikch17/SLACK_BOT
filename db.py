import sqlite3

DB_NAME = "jobs.db"


def init_db():
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT,
            title TEXT,
            location TEXT,
            url TEXT,
            dedup_key TEXT UNIQUE,
            source TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()


def job_exists(dedup_key):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()

    cur.execute("SELECT 1 FROM jobs WHERE dedup_key = ?", (dedup_key,))
    result = cur.fetchone()

    conn.close()
    return result is not None


def save_job(company, title, location, url, dedup_key, source):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO jobs (company, title, location, url, dedup_key, source)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (company, title, location, url, dedup_key, source))

    conn.commit()
    conn.close()

# ---------------- per-source last-fetch times ----------------
# GitHub only starts the scheduled workflow every few hours (irregularly),
# so throttled sources track when they were last fetched here. jobs.db is
# committed back by the workflow, so this survives between runs.

def _ensure_source_runs(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS source_runs (
            source_name TEXT PRIMARY KEY,
            last_run_utc TEXT
        )
    """)


def get_last_source_run(source_name):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    _ensure_source_runs(cur)
    cur.execute("SELECT last_run_utc FROM source_runs WHERE source_name = ?", (source_name,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else None


def set_last_source_run(source_name, iso_utc):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    _ensure_source_runs(cur)
    cur.execute("""
        INSERT INTO source_runs (source_name, last_run_utc) VALUES (?, ?)
        ON CONFLICT(source_name) DO UPDATE SET last_run_utc = excluded.last_run_utc
    """, (source_name, iso_utc))
    conn.commit()
    conn.close()
