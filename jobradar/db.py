import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DATA_DIR

DB_PATH = DATA_DIR / "jobs.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL UNIQUE,
  location TEXT DEFAULT '',
  remote INTEGER,
  posted_at TEXT DEFAULT '',
  description TEXT DEFAULT '',
  salary TEXT DEFAULT '',
  employment_type TEXT DEFAULT '',
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  prefilter_score INTEGER,
  prefilter_reason TEXT,
  prefilter_pass INTEGER,
  verdict TEXT,               -- apply | maybe | skip
  fit_score INTEGER,
  reasoning TEXT,
  match_points TEXT,
  red_flags TEXT,
  tailoring_tip TEXT,
  judged_at TEXT,
  judge_model TEXT,
  status TEXT DEFAULT 'new',  -- new | applied | dismissed | saved
  status_at TEXT,
  notes TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_verdict ON jobs(verdict);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT, finished_at TEXT, fetched INTEGER, new INTEGER,
  prefiltered INTEGER, judged INTEGER, apply INTEGER, log TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=60)
    con.row_factory = sqlite3.Row
    # WAL lets a long judge run and a fetch touch the DB at the same time; the
    # busy timeout rides out the brief write locks instead of erroring out.
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=60000")
    con.executescript(SCHEMA)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def upsert_jobs(con, jobs) -> int:
    """Insert new jobs, refresh last_seen on known ones. Returns count of new rows."""
    ts = now()
    new = 0
    for j in jobs:
        r = j.to_row()
        cur = con.execute("SELECT id FROM jobs WHERE url = ?", (r["url"],))
        if cur.fetchone():
            con.execute("UPDATE jobs SET last_seen=?, title=?, location=?, salary=? WHERE url=?",
                        (ts, r["title"], r["location"], r["salary"], r["url"]))
            continue
        r["first_seen"] = r["last_seen"] = ts
        cols = ",".join(r.keys())
        con.execute(f"INSERT OR IGNORE INTO jobs ({cols}) VALUES ({','.join('?' * len(r))})", tuple(r.values()))
        new += 1
    return new


def known_urls(con) -> set:
    return {row[0] for row in con.execute("SELECT url FROM jobs")}
