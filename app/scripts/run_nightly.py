#!/usr/bin/env python3
"""Nightly job-hunt pipeline: fetch -> dedupe -> filter -> tailor -> render -> report.

Exit codes: 0 normal (even with per-job failures), 2 model unreachable, 3 config error.
Logs go to logs/run-YYYY-MM-DD.log and stderr; stdout carries only the final summary.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib
import json
import logging
import re
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from credentials import load_secrets  # noqa: E402
from enrich import run as enrich_employers  # noqa: E402
from filters import RuleFilter  # noqa: E402
from llm import LLM, EndpointDown  # noqa: E402
from refresh_demo_jobs import refresh as refresh_demo_jobs  # noqa: E402
from render import render_cover_letter, render_job_md, render_resume  # noqa: E402
from report import summary_text, write_index, write_master  # noqa: E402
from sources import html_to_text, http_get, pay_fields  # noqa: E402
from store import Store, fuzzy_key, now_iso  # noqa: E402
from tailor import Tailor  # noqa: E402
from trust import score_posting  # noqa: E402

log = logging.getLogger("jobhunt")
DEADLINE_MARGIN_S = 10 * 60


# ---------------------------------------------------------------- setup helpers
def setup_logging(day: str):
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(ROOT / "logs" / f"run-{day}.log"), logging.StreamHandler(sys.stderr)):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def load_config() -> tuple[dict, dict, str]:
    from prefs_io import load_preferences

    prof = ROOT / "profile"
    prefs = load_preferences(ROOT)
    resume = yaml.safe_load((prof / "master_resume.yaml").read_text())
    style = (prof / "cover_letter_style.md").read_text()
    for key in ("title_targets", "locations", "salary", "model", "sources"):
        if key not in prefs:
            raise KeyError(f"preferences.yaml missing '{key}'")
    return prefs, resume, style


def deadline_ts(hhmm: str) -> float:
    """Next occurrence of local HH:MM (a run started at 01:00 ends at today's 06:30)."""
    h, m = map(int, hhmm.split(":"))
    now = datetime.now()
    dl = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if dl <= now:
        dl += timedelta(days=1)
    return dl.timestamp()


def slugify(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower().encode("ascii", "ignore").decode()).strip("-")
    return s[:60].rstrip("-")


# ---------------------------------------------------------------- pipeline stages
def fetch_all(store: Store, prefs: dict, secrets: dict, run: dict):
    for name, cfg in prefs["sources"].items():
        if not (cfg or {}).get("enabled"):
            continue
        t0 = time.time()
        try:
            jobs = importlib.import_module(f"sources.{name}").fetch(cfg, secrets)
        except Exception as e:  # a broken source must never abort the run
            log.exception("source %s failed", name)
            run["source_errors"].append((name, f"{type(e).__name__}: {e}"))
            continue
        new = sum(1 for j in jobs if j.get("title") and store.insert_job(j))
        run["fetched"] += len(jobs)
        run["new"] += new
        log.info("source %s: %d fetched, %d new (%.1fs)", name, len(jobs), new, time.time() - t0)


def filter_queue(store: Store, rf: RuleFilter, run: dict, rows):
    for r in rows:
        score, reason = rf.score(dict(r))
        store.set_rule_result(r["id"], score, reason)
        if reason:
            run["skipped_rows"].append({"reason": reason, "score": score, "company": r["company"],
                                        "title": r["title"], "location": r["location"], "url": r["url"]})


def enrich_step(store: Store, prefs: dict) -> None:
    """Look up new employers (bounded, polite; see enrich.py). Best effort: never affects the run."""
    cfg = prefs.get("enrich") or {}
    try:
        log.info("employer intel: %s", enrich_employers(store.db, cfg.get("per_night", 40), contact=cfg.get("contact")))
    except Exception:
        log.exception("employer intel failed (non-fatal)")


def process_job(job: dict, tailor: Tailor, resume: dict, llm: LLM, day_dir: Path, rule_score,
                group: str) -> dict:
    t0 = time.time()
    sel, flags, stats = tailor.select_resume(job)
    body, lflags, lstats = tailor.write_letter(job, sel.get("keywords_missing"))
    flags += lflags

    folder = slugify(f"{job['company']}-{job['title']}") + "-" + job["fuzzy_key"][:6]
    group_dir = day_dir / slugify(group)  # output/<date>/<role-group>/<company-title-id>/
    final, tmp = group_dir / folder, group_dir / f".{folder}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    render_resume(resume, sel, tmp)
    render_cover_letter(resume, job, body, tmp)
    render_job_md(job, tmp)
    trust = score_posting(
        job.get("url"), job.get("jd_text") or "", source=job.get("source"), company=job.get("company"),
    )
    meta = {
        "job_id": job["id"], "primary_key": job["primary_key"], "fuzzy_key": job["fuzzy_key"],
        "url": job["url"], "company": job["company"], "title": job["title"], "source": job["source"], "group": group,
        "model": llm.model, "num_ctx": llm.options["num_ctx"], "base_url": llm.base,
        "using_fallback": llm.using_fallback, "rule_score": rule_score,
        "fit_score": sel["fit_score"], "fit_rationale": sel["fit_rationale"],
        "trust_score": trust["score"], "trust_label": trust["label"], "trust_signals": trust["signals"],
        "trust_contacts": trust.get("contacts"),
        "keywords_matched": sel["keywords_matched"], "keywords_missing": sel["keywords_missing"],
        "selection": {k: sel[k] for k in ("experience", "projects", "skills_order", "summary")},
        "flags": flags, "attempts_before": job["attempts"], "calls": stats + lstats,
        "total_s": round(time.time() - t0, 1), "generated_at": now_iso(),
    }
    (tmp / "meta.json").write_text(json.dumps(meta, indent=2))
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)  # atomic: a folder either exists complete or not at all
    return {"dir": str(final), "fit": sel["fit_score"], "rationale": sel["fit_rationale"], "flags": flags,
            "secs": meta["total_s"]}


def add_manual_job(store: Store, url: str) -> int:
    """--job-url: fetch one posting page and (re)queue it regardless of dedupe."""
    page = http_get(url, timeout=(10, 30)).text
    title_m = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    raw_title = html_to_text(title_m.group(1)) if title_m else url
    parts = [p.strip() for p in re.split(r"\s[|\-–—@]\s|\sat\s", raw_title) if p.strip()]
    title, company = (parts[0], parts[1]) if len(parts) > 1 else (raw_title, "Unknown")
    jd = html_to_text(page)
    pay = pay_fields(jd)
    pk = f"url:{hashlib.sha1(url.encode()).hexdigest()[:12]}"
    row = store.db.execute("SELECT id FROM jobs WHERE primary_key=?", (pk,)).fetchone()
    if row:
        store.reset_job(row["id"])
        return row["id"]
    with store.db:
        return store.db.execute(
            "INSERT INTO jobs (primary_key, fuzzy_key, source, url, company, title, location, jd_text, "
            "salary_min, salary_max, salary_currency, first_seen, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'queued')",
            (pk, fuzzy_key(company, title, ""), "manual", url, company, title, "", jd[:40000],
             pay["salary_min"], pay["salary_max"], pay["salary_currency"], now_iso())).lastrowid


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="fetch + filter only, no LLM")
    ap.add_argument("--limit", type=int, help="max jobs to generate this run")
    ap.add_argument("--job-url", help="process one specific posting, ignoring dedupe")
    ap.add_argument("--reset-job", type=int, metavar="ID", help="re-queue a job id and exit")
    ap.add_argument("--no-fetch", action="store_true", help="only process the existing queue")
    ap.add_argument("--refilter", action="store_true", help="re-score jobs skipped by filters")
    ap.add_argument("--deadline", metavar="HH:MM", help="override deadline_local")
    args = ap.parse_args()

    started = datetime.now()
    day = started.strftime("%Y-%m-%d")
    setup_logging(day)
    try:
        prefs, resume, style = load_config()
        secrets = load_secrets()
    except Exception as e:
        log.error("config error: %s", e)
        print(f"Job hunt config error: {e}")
        return 3

    (ROOT / "state").mkdir(exist_ok=True)
    lock = open(ROOT / "state" / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("another run holds the lock; exiting")
        print("Job hunt already running; skipped.")
        return 0

    store = Store(str(ROOT / "state" / "jobs.db"))
    if args.reset_job:
        store.reset_job(args.reset_job)
        print(f"Job {args.reset_job} re-queued.")
        return 0

    run_id = store.start_run()
    run = {"started": now_iso(), "fetched": 0, "new": 0, "skipped_rows": [], "generated": 0, "failed": 0,
           "errors": [], "source_errors": [], "gpu_down": False}
    log.info("run %d start (dry_run=%s limit=%s)", run_id, args.dry_run, args.limit)

    if n := store.reset_stale_processing():
        log.warning("recovered %d job(s) left in 'processing' by a previous crash", n)
    if n := store.expire_old_queued(prefs.get("queue_max_age_days", 14)):
        log.info("expired %d stale queued job(s)", n)
    # Hard-delete past retention so skipped/done/failed rows do not accumulate forever.
    if n := store.prune_old_jobs(prefs.get("job_retention_days", 45)):
        log.info("pruned %d job(s) older than retention window", n)
    try:
        from community import apply_skips
        if n := apply_skips(store):
            log.info("community-skipped %d heavily reported job(s)", n)
    except Exception:
        log.exception("community skip pass failed (non-fatal)")

    skills = [s for g in resume["skills"] for s in g["names"]]
    rf = RuleFilter(prefs, skills)
    manual_id = None
    if args.job_url:
        manual_id = add_manual_job(store, args.job_url)
        store.set_rule_result(manual_id, 999, None)  # jump the queue, bypass filters
    elif not args.no_fetch:
        fetch_all(store, prefs, secrets, run)
    filter_queue(store, rf, run, store.unscored())
    if args.refilter:
        filter_queue(store, rf, run, store.filter_skipped())

    day_dir = ROOT / "output" / day
    if args.dry_run:
        rows = store.db.execute("SELECT id, rule_score, company, title, location FROM jobs WHERE status='queued' "
                                "ORDER BY rule_score DESC LIMIT 40").fetchall()
        print(f"DRY RUN: fetched {run['fetched']}, new {run['new']}, skipped {len(run['skipped_rows'])}, "
              f"queued {store.count_status('queued')}")
        for r in rows:
            print(f"  {r['id']:>5} {r['rule_score']:>6} | {r['company'][:28]:<28} | {r['title'][:50]:<50} | "
                  f"{(r['location'] or '')[:30]}")
        store.finish_run(run_id, fetched=run["fetched"], new_jobs=run["new"], generated=0, failed=0, notes="dry-run")
        write_master(store, ROOT / "output", rf.title_group, rf.classify_location)
        return 0

    enrich_step(store, prefs)  # before the long LLM stage so it always runs
    llm = LLM(prefs["model"])
    tailor = Tailor(llm, resume, style, prefs.get("candidate_goals", ""))
    stop_at = deadline_ts(args.deadline or prefs.get("deadline_local", "06:30")) - DEADLINE_MARGIN_S
    limit = 1 if manual_id else (args.limit or prefs.get("max_jobs_per_night", 10))
    max_attempts = prefs.get("max_attempts_per_job", 3)
    tried: set[int] = set()
    top = []

    while run["generated"] + run["failed"] < limit:
        if time.time() >= stop_at:
            log.warning("deadline reached; stopping with jobs still queued")
            break
        row = store.get(manual_id) if manual_id and manual_id not in tried else store.next_queued(tried)
        if not row:
            break
        if not llm.healthy() and not llm.wait_until_healthy(stop_at):
            run["gpu_down"] = True
            break
        job = dict(row)
        tried.add(job["id"])
        store.mark_processing(job["id"])
        log.info("job %d: %s — %s (rule %.1f)", job["id"], job["company"], job["title"], job["rule_score"])
        try:
            res = process_job(job, tailor, resume, llm, day_dir, job["rule_score"], rf.title_group(job["title"]))
        except EndpointDown as e:
            log.warning("endpoint dropped during job %d (%s); not counting an attempt", job["id"], e)
            store.requeue_without_attempt(job["id"])
            tried.discard(job["id"])
            if not llm.wait_until_healthy(stop_at):
                run["gpu_down"] = True
                break
            continue
        except Exception as e:
            status = store.mark_attempt_failed(job["id"], f"{type(e).__name__}: {e}", max_attempts)
            log.exception("job %d failed (now %s)", job["id"], status)
            run["failed"] += 1
            run["errors"].append({"id": job["id"], "company": job["company"], "title": job["title"],
                                  "error": f"{type(e).__name__}: {e} → {status}"})
            continue
        store.mark_done(job["id"], res["dir"], res["fit"], res["rationale"])
        run["generated"] += 1
        top.append({**job, "fit_score": res["fit"]})
        log.info("job %d done in %.0fs fit=%s flags=%s", job["id"], res["secs"], res["fit"], res["flags"])

    run["finished"] = now_iso()
    run["still_queued"] = store.count_status("queued")
    index = write_index(store, day_dir, run)
    write_master(store, ROOT / "output", rf.title_group, rf.classify_location)
    try:
        # Keep the public demo catalog fresh after each successful nightly gather.
        refresh_demo_jobs()
        log.info("demo jobs.json refreshed")
    except Exception:
        log.exception("demo jobs.json refresh failed (non-fatal)")
    store.finish_run(run_id, fetched=run["fetched"], new_jobs=run["new"], generated=run["generated"],
                     failed=run["failed"], notes="gpu_down" if run["gpu_down"] else None)
    print(summary_text(run, index, sorted(top, key=lambda r: -(r["fit_score"] or 0))))
    log.info("run %d finished: %s", run_id, {k: v for k, v in run.items() if k not in ("skipped_rows", "errors")})
    return 2 if run["gpu_down"] else 0


if __name__ == "__main__":
    sys.exit(main())
