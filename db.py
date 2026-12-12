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


# ---------------- scored-but-not-posted jobs ----------------
# "skip"  -> scored and rejected; never re-fetched or re-scored.
# "high"/"check" -> qualified but held (MNC waiting behind startups, or over
#                   the per-run cap); posted on a later run without re-fetching.

def _ensure_evaluations(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS evaluations (
            dedup_key TEXT PRIMARY KEY,
            decision TEXT,
            data TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)


def get_evaluation(dedup_key):
    import json
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    _ensure_evaluations(cur)
    cur.execute("SELECT data, updated_at FROM evaluations WHERE dedup_key = ?", (dedup_key,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    data = json.loads(row[0])
    # Jobs held before "held_since" existed: count from when they were saved.
    if data.get("decision") in ("high", "check") and not data.get("held_since") and row[1]:
        data["held_since"] = str(row[1]).replace(" ", "T")[:19]
    return data


def set_evaluation(dedup_key, score):
    import json
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    _ensure_evaluations(cur)
    cur.execute("""
        INSERT INTO evaluations (dedup_key, decision, data) VALUES (?, ?, ?)
        ON CONFLICT(dedup_key) DO UPDATE SET
            decision = excluded.decision, data = excluded.data,
            updated_at = CURRENT_TIMESTAMP
    """, (dedup_key, score["decision"], json.dumps(score)))
    conn.commit()
    conn.close()


def delete_evaluation(dedup_key):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    _ensure_evaluations(cur)
    cur.execute("DELETE FROM evaluations WHERE dedup_key = ?", (dedup_key,))
    conn.commit()
    conn.close()
