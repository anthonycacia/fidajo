"""SQLite state: job dedupe, queue, and status transitions.

Status lifecycle: queued -> processing -> done
                  queued -> processing -> queued (retry) -> ... -> failed
                  (new) -> skipped | needs_jd
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timedelta

from textutil import clean_line, fix_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  primary_key TEXT UNIQUE,
  fuzzy_key TEXT NOT NULL,
  source TEXT, url TEXT, company TEXT, title TEXT, location TEXT,
  jd_text TEXT,
  salary_min REAL, salary_max REAL, salary_currency TEXT,  -- NULL = USD (pre-currency rows)
  posted_at TEXT, first_seen TEXT NOT NULL,
  rule_score REAL, fit_score REAL, fit_rationale TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  skip_reason TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  output_dir TEXT, processed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_fuzzy ON jobs(fuzzy_key);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, started TEXT, finished TEXT,
  fetched INTEGER, new_jobs INTEGER, generated INTEGER, failed INTEGER, notes TEXT
);
-- Employer lookups (scripts/enrich.py). One row per company, including "nothing found" so it is not re-asked.
CREATE TABLE IF NOT EXISTS company_intel (
  company_key TEXT PRIMARY KEY,          -- norm(company)
  status TEXT NOT NULL,                  -- ok | none | error
  title TEXT, description TEXT, extract TEXT, url TEXT,
  fetched_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", (s or "").lower())).strip()


def norm_location(loc: str | None) -> str:
    # Collapse remote variants ("Remote (USA)", "Remote - US") so cross-posted remote jobs dedupe.
    n = norm(loc)
    return "remote" if "remote" in n else n


def fuzzy_key(company: str, title: str, location: str) -> str:
    raw = f"{norm(company)}|{norm(title)}|{norm_location(location)}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def load_intel(db: sqlite3.Connection) -> dict[str, dict]:
    """Employer intel that was found, keyed by norm(company): {title, description, extract, url}."""
    return {r["company_key"]: {k: r[k] for k in ("title", "description", "extract", "url")}
            for r in db.execute("SELECT * FROM company_intel WHERE status='ok'")}


def linkedin_primary_key(url: str | None) -> str | None:
    m = re.search(r"/jobs/view/(?:[^/?]*-)?(\d{6,})", url or "")
    return f"li:{m.group(1)}" if m else None


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        # Additive migrations for existing DBs (web UI tracking, multi-currency pay).
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(jobs)")}
        for col in ("user_status", "user_status_at", "viewed_at", "salary_currency"):
            if col not in cols:
                self.db.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        self.db.commit()

    # ---------- ingestion ----------
    def is_known(self, primary: str | None, fuzzy: str) -> bool:
        # NULL primary keys never collide under UNIQUE, so both keys are checked explicitly.
        row = self.db.execute(
            "SELECT 1 FROM jobs WHERE fuzzy_key=? OR (primary_key IS NOT NULL AND primary_key=?) LIMIT 1",
            (fuzzy, primary),
        ).fetchone()
        return row is not None

    def insert_job(self, job: dict) -> int | None:
        """Insert a normalized job dict. Returns row id, or None if it's a duplicate."""
        primary = job.get("primary_key") or linkedin_primary_key(job.get("url"))
        # Clean before keying so entity/encoding noise can't defeat dedupe or reach the UI.
        company, title, location = (clean_line(job.get(k)) for k in ("company", "title", "location"))
        fk = fuzzy_key(company, title, location)
        if self.is_known(primary, fk):
            return None
        with self.db:
            cur = self.db.execute(
                """INSERT INTO jobs (primary_key, fuzzy_key, source, url, company, title, location,
                   jd_text, salary_min, salary_max, salary_currency, posted_at, first_seen, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (primary, fk, job.get("source"), job.get("url"), company, title, location,
                 fix_text(job.get("jd_text")), job.get("salary_min"), job.get("salary_max"),
                 job.get("salary_currency"), job.get("posted_at"), now_iso(),
                 "queued" if job.get("jd_text") else "needs_jd"),
            )
        return cur.lastrowid

    # ---------- queue ----------
    def reset_stale_processing(self) -> int:
        with self.db:
            return self.db.execute("UPDATE jobs SET status='queued' WHERE status='processing'").rowcount

    def expire_old_queued(self, max_age_days: int) -> int:
        """Mark aged queue/needs_jd rows skipped so the nightly picker ignores them."""
        if max_age_days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        with self.db:
            return self.db.execute(
                "UPDATE jobs SET status='skipped', skip_reason='stale: queued > ' || ? || ' days' "
                "WHERE status IN ('queued', 'needs_jd') AND first_seen < ?",
                (max_age_days, cutoff),
            ).rowcount

    def prune_old_jobs(self, max_age_days: int) -> int:
        """Hard-delete aged rows so jobs.db cannot grow without bound.

        Owner triage marks (applied / interested) are kept regardless of age so
        follow-ups are not lost. Everything else past the retention window is removed.
        """
        if max_age_days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        with self.db:
            return self.db.execute(
                """DELETE FROM jobs
                   WHERE first_seen < ?
                     AND coalesce(user_status, '') NOT IN ('applied', 'interested')""",
                (cutoff,),
            ).rowcount

    def unscored(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM jobs WHERE status='queued' AND rule_score IS NULL").fetchall()

    def filter_skipped(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM jobs WHERE status='skipped' AND skip_reason LIKE 'filter:%'").fetchall()

    def set_rule_result(self, job_id: int, score: float | None, skip_reason: str | None):
        with self.db:
            if skip_reason:
                self.db.execute("UPDATE jobs SET status='skipped', skip_reason=?, rule_score=? WHERE id=?",
                                (skip_reason, score, job_id))
            else:
                self.db.execute("UPDATE jobs SET status='queued', skip_reason=NULL, rule_score=? WHERE id=?",
                                (score, job_id))

    def next_queued(self, exclude_ids: set[int]) -> sqlite3.Row | None:
        ids = tuple(exclude_ids) or (-1,)
        q = (f"SELECT * FROM jobs WHERE status='queued' AND rule_score IS NOT NULL "
             f"AND COALESCE(user_status, '') != 'not_interested' "
             f"AND id NOT IN ({','.join('?' * len(ids))}) ORDER BY rule_score DESC, id LIMIT 1")
        return self.db.execute(q, ids).fetchone()

    def count_status(self, status: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM jobs WHERE status=?", (status,)).fetchone()[0]

    def get(self, job_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    # ---------- transitions ----------
    def mark_processing(self, job_id: int):
        with self.db:
            self.db.execute("UPDATE jobs SET status='processing' WHERE id=?", (job_id,))

    def mark_done(self, job_id: int, output_dir: str, fit_score: float | None, rationale: str | None):
        with self.db:
            self.db.execute(
                "UPDATE jobs SET status='done', output_dir=?, fit_score=?, fit_rationale=?, processed_at=?, "
                "last_error=NULL WHERE id=?", (output_dir, fit_score, rationale, now_iso(), job_id))

    def mark_attempt_failed(self, job_id: int, error: str, max_attempts: int) -> str:
        """Count a real failure. Returns the new status (queued or failed)."""
        with self.db:
            self.db.execute("UPDATE jobs SET attempts=attempts+1, last_error=? WHERE id=?", (error[:2000], job_id))
            attempts = self.db.execute("SELECT attempts FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
            status = "failed" if attempts >= max_attempts else "queued"
            self.db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
        return status

    def requeue_without_attempt(self, job_id: int):
        """Endpoint outage: not the job's fault, so attempts are not incremented."""
        with self.db:
            self.db.execute("UPDATE jobs SET status='queued' WHERE id=?", (job_id,))

    def reset_job(self, job_id: int):
        with self.db:
            self.db.execute("UPDATE jobs SET status='queued', attempts=0, last_error=NULL, skip_reason=NULL, "
                            "rule_score=NULL WHERE id=?", (job_id,))

    def set_user_status(self, job_id: int, status: str | None):
        """Web UI tracking: applied | interested | not_interested | None (clear)."""
        with self.db:
            self.db.execute("UPDATE jobs SET user_status=?, user_status_at=? WHERE id=?",
                            (status, now_iso() if status else None, job_id))

    def mark_viewed(self, job_id: int):
        """Record that the user opened the job detail panel (idempotent)."""
        with self.db:
            self.db.execute(
                "UPDATE jobs SET viewed_at=COALESCE(viewed_at, ?) WHERE id=?",
                (now_iso(), job_id),
            )

    # ---------- runs ----------
    def start_run(self) -> int:
        with self.db:
            return self.db.execute("INSERT INTO runs (started) VALUES (?)", (now_iso(),)).lastrowid

    def finish_run(self, run_id: int, **stats):
        with self.db:
            self.db.execute(
                "UPDATE runs SET finished=?, fetched=?, new_jobs=?, generated=?, failed=?, notes=? WHERE id=?",
                (now_iso(), stats.get("fetched"), stats.get("new_jobs"), stats.get("generated"),
                 stats.get("failed"), stats.get("notes"), run_id))
