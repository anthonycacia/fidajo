#!/usr/bin/env python3
"""Simulate many demo visitors against the local job cache (no network).

Reads `site/jobs.json` (or builds board-shaped rows from state/jobs.db with DNS off).
Writes only wipeable community/waitlist/activity rows tagged `source=sim-demo`.
Never mutates jobs.db and never calls external APIs (mail DNS, geo IP, job sources).

Examples:
  .venv/bin/python scripts/sim_demo_users.py --status
  .venv/bin/python scripts/sim_demo_users.py --show-space
  .venv/bin/python scripts/sim_demo_users.py --wipe                 # clear sim traffic only
  .venv/bin/python scripts/sim_demo_users.py --wipe --users 500     # reset then refill
  .venv/bin/python scripts/sim_demo_users.py --users 200 --show-space
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from community import (  # noqa: E402
    SIM_SOURCE,
    SIM_VOTER_PREFIX,
    WAITLIST_PATH,
    DuplicateReport,
    PATH as REPORTS_PATH,
    append as append_report,
    append_mail_evidence,
    wipe_simulated,
)

ACTIVITY_PATH = Path.home() / ".config" / "job-hunt" / "sim_activity.jsonl"
REAL_ACTIVITY_PATH = Path.home() / ".config" / "job-hunt" / "activity.jsonl"
CACHE_PATH = ROOT / "site" / "jobs.json"

# Coarse regions used as public aggregate labels only (same shape as real demo posts).
AREAS = ("US-MA", "US-NY", "US-CA", "US-TX", "US-WA", "US-IL", "CA-ON", "GB-LND", "DE-BE")

# Personality mix: weight controls how often a user of this type is drawn.
PERSONAS: dict[str, dict] = {
    "casual_browser": {
        "weight": 28,
        "searches": (1, 3), "views": (1, 4), "report_p": 0.04, "mail_p": 0.08,
        "waitlist_p": 0.02, "prefer": "any", "report_bias": ("expired", "other"),
    },
    "focused_seeker": {
        "weight": 22,
        "searches": (3, 7), "views": (4, 10), "report_p": 0.08, "mail_p": 0.12,
        "waitlist_p": 0.06, "prefer": "domain", "report_bias": ("expired", "broken"),
    },
    "remote_only": {
        "weight": 12,
        "searches": (2, 5), "views": (3, 8), "report_p": 0.06, "mail_p": 0.10,
        "waitlist_p": 0.05, "prefer": "remote", "report_bias": ("expired", "other"),
    },
    "ethics_first": {
        "weight": 10,
        "searches": (2, 6), "views": (3, 9), "report_p": 0.10, "mail_p": 0.15,
        "waitlist_p": 0.08, "prefer": "values", "report_bias": ("scam", "other"),
    },
    "high_pay": {
        "weight": 10,
        "searches": (2, 5), "views": (3, 7), "report_p": 0.05, "mail_p": 0.10,
        "waitlist_p": 0.04, "prefer": "pay", "report_bias": ("broken", "expired"),
    },
    "scam_hunter": {
        "weight": 8,
        "searches": (2, 4), "views": (5, 12), "report_p": 0.35, "mail_p": 0.45,
        "waitlist_p": 0.03, "prefer": "low_trust", "report_bias": ("scam", "broken"),
    },
    "mail_paranoid": {
        "weight": 6,
        "searches": (1, 3), "views": (2, 5), "report_p": 0.12, "mail_p": 0.70,
        "waitlist_p": 0.04, "prefer": "any", "report_bias": ("scam", "other"),
    },
    "helpful_corroborator": {
        "weight": 4,
        "searches": (2, 4), "views": (3, 6), "report_p": 0.15, "mail_p": 0.40,
        "waitlist_p": 0.10, "prefer": "any", "report_bias": ("broken", "expired"),
        "prefer_legit_mail": True,
    },
}


def _now() -> datetime:
    return datetime.now().astimezone()


def load_jobs() -> list[dict]:
    """Prefer the live jobs.db catalog; fall back to site/jobs.json snapshot."""
    from demo_catalog import build_from_db
    db_path = ROOT / "state" / "jobs.db"
    if db_path.exists():
        payload = build_from_db(db_path, limit=800, dns_check=False)
        jobs = payload.get("jobs") or []
        if jobs:
            return jobs
    if CACHE_PATH.exists():
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        jobs = payload.get("jobs") or []
        if jobs:
            return jobs
    raise SystemExit("no jobs available — populate state/jobs.db or restore site/jobs.json")


def show_space(jobs: list[dict] | None = None) -> list[dict]:
    """Print domain space scores from current activity logs (sim + real). Mirrors shared/market.js."""
    from collections import defaultdict
    from demo_catalog import market_pressure

    jobs = jobs or load_jobs()
    pressure, _companies = market_pressure(jobs)
    buckets: dict[str, dict] = defaultdict(
        lambda: {"key": "", "jobs": 0, "views": 0, "applies": 0, "scam": 0}
    )
    for job in jobs:
        scam = int((job.get("reports") or {}).get("by_reason", {}).get("scam") or 0)
        for key in (job.get("domains") or ["_other"]):
            b = buckets[key]
            b["key"] = key
            b["jobs"] += 1
            b["scam"] += scam
    for key, p in pressure.items():
        if key not in buckets:
            continue
        buckets[key]["views"] += int(p.get("views") or 0)
        buckets[key]["applies"] += int(p.get("applies") or 0)

    rows = [b for b in buckets.values() if b["jobs"] > 0]
    # Mirror shared/market.js: postings-per-attention so busy large domains do not flatten.
    def room_of(r: dict) -> float:
        return r["jobs"] / (1 + r["views"] + 3 * r["applies"])

    max_room = max((room_of(r) for r in rows), default=1.0) or 1.0
    max_jobs = max((r["jobs"] for r in rows), default=1)
    out = []
    for r in rows:
        room = room_of(r) / max_room
        inventory = r["jobs"] / max_jobs
        scam = min(1.0, r["scam"] / max(1, r["jobs"]))
        space = max(0, min(100, round(100 * (0.70 * room + 0.20 * inventory + 0.10 * (1 - scam)))))
        out.append({
            "domain": r["key"], "jobs": r["jobs"], "views": r["views"],
            "applies": r["applies"], "space": space,
        })
    out.sort(key=lambda x: (-x["space"], x["domain"]))
    print(json.dumps({"space": out}, indent=2))
    return out


def pick_persona(rng: random.Random) -> tuple[str, dict]:
    names = list(PERSONAS)
    weights = [PERSONAS[n]["weight"] for n in names]
    name = rng.choices(names, weights=weights, k=1)[0]
    return name, PERSONAS[name]


def filter_jobs(jobs: list[dict], prefer: str, rng: random.Random, domains: list[str]) -> list[dict]:
    """Personality-shaped shortlist — mirrors client-side Tailor filters, offline."""
    pool = list(jobs)
    if prefer == "remote":
        hit = [j for j in pool if j.get("remote") or "remote" in (j.get("location") or "").lower()]
        pool = hit or pool
    elif prefer == "pay":
        hit = [j for j in pool if (j.get("pay_usd_min") or 0) >= 90000]
        pool = hit or pool
    elif prefer == "low_trust":
        hit = [j for j in pool if (j.get("trust") or {}).get("score", 100) < 70]
        pool = sorted(hit or pool, key=lambda j: (j.get("trust") or {}).get("score", 100))
    elif prefer == "domain" and domains:
        want = set(rng.sample(domains, k=min(2, len(domains))))
        hit = [j for j in pool if want & set(j.get("domains") or [])]
        pool = hit or pool
    elif prefer == "values":
        hit = [j for j in pool if j.get("values")]
        pool = hit or pool
    rng.shuffle(pool)
    return pool


def synthetic_headers(job: dict, *, scam: bool, rng: random.Random) -> str:
    """Build a tiny header block the mail checker would parse — never a real message body."""
    company = (job.get("company") or "Employer").replace("\n", " ")
    slug = "".join(c for c in company.lower() if c.isalnum())[:12] or "employer"
    if scam:
        domain = rng.choice(("gmai1.com", "recruit-offer.biz", f"{slug}-careers.tk", "mail.com"))
        subject = rng.choice((
            f"Urgent: wire transfer for {job.get('title') or 'role'}",
            "Congratulations — processing fee required",
            "WhatsApp only interview next steps",
        ))
        auth = "Authentication-Results: mx; dkim=fail; spf=fail; dmarc=fail"
    else:
        domain = f"{slug}.example"
        subject = f"Regarding your application — {job.get('title') or 'role'}"
        auth = "Authentication-Results: mx; dkim=pass; spf=pass; dmarc=pass"
    msg_id = f"<{rng.getrandbits(64):016x}@sim.fidajo.test>"
    day = (_now() - timedelta(days=rng.randint(0, 20))).strftime("%a, %d %b %Y %H:%M:%S %z")
    return (
        f"From: Recruiter <talent@{domain}>\r\n"
        f"Reply-To: talent@{domain}\r\n"
        f"Subject: {subject}\r\n"
        f"Date: {day}\r\n"
        f"Message-ID: {msg_id}\r\n"
        f"{auth}\r\n"
        f"\r\n"
        f"(headers only — sim)\r\n"
    )


def fingerprint_headers(raw: str) -> str:
    """Stable 24-hex duplicate key (same contract as shared/mailcheck.js)."""
    mid = ""
    for line in raw.splitlines():
        if line.lower().startswith("message-id:"):
            mid = line.split(":", 1)[1].strip()
            break
    basis = mid or raw[:240]
    return hashlib.sha256(basis.encode()).hexdigest()[:24]


def score_mail_offline(raw: str, job: dict, *, prefer_legit: bool) -> dict | None:
    """Local stand-in for mailcheck + /site/api/mail-evidence — no DNS lookups."""
    low = raw.lower()
    scamish = any(k in low for k in ("wire transfer", "processing fee", "whatsapp", "gmai1", ".tk"))
    if prefer_legit and scamish:
        return None
    free = any(d in low for d in ("@gmail.com", "@yahoo.com", "@mail.com", "@gmai1.com"))
    if scamish:
        return {
            "relation": 78, "security": -70, "weight": -4, "recommendation": "scam",
            "flags": ["scam-like phrasing", "auth fail (simulated)"],
        }
    if free:
        # Free-mail to a corporate job: interesting but not auto-attached as community scam.
        return None
    trust = (job.get("trust") or {}).get("score", 100)
    if trust >= 80:
        return {
            "relation": 88, "security": 55, "weight": 3, "recommendation": "attach",
            "flags": ["dkim/spf/dmarc pass (simulated)", "company-aligned domain"],
        }
    return None


def log_activity(fh, entry: dict) -> None:
    entry = {**entry, "source": SIM_SOURCE, "at": _now().isoformat(timespec="seconds")}
    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def append_waitlist(email: str, persona: str) -> None:
    WAITLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "email": email,
        "source": SIM_SOURCE,
        "persona": persona,
        "at": _now().isoformat(timespec="seconds"),
    }
    with WAITLIST_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    try:
        WAITLIST_PATH.chmod(0o600)
    except OSError:
        pass


def run_sim(*, users: int, seed: int, dry_run: bool) -> dict:
    rng = random.Random(seed)
    jobs = load_jobs()
    all_domains = sorted({d for j in jobs for d in (j.get("domains") or [])})
    stats: Counter = Counter()
    ACTIVITY_PATH.parent.mkdir(parents=True, exist_ok=True)

    # Activity is always sim-only; wipe deletes the whole file.
    mode = "w" if not dry_run else None
    activity_fh = ACTIVITY_PATH.open(mode, encoding="utf-8") if mode else None
    try:
        for i in range(users):
            persona_name, p = pick_persona(rng)
            voter = f"{SIM_VOTER_PREFIX}{i:04d}-{rng.getrandbits(16):04x}"
            area = rng.choice(AREAS)
            shortlist = filter_jobs(jobs, p["prefer"], rng, all_domains)
            n_search = rng.randint(*p["searches"])
            n_view = min(len(shortlist), rng.randint(*p["views"]))
            viewed = shortlist[:n_view]

            stats["users"] += 1
            stats[f"persona:{persona_name}"] += 1
            stats["searches"] += n_search
            stats["views"] += n_view

            if activity_fh:
                for s in range(n_search):
                    log_activity(activity_fh, {
                        "kind": "search", "voter_id": voter, "persona": persona_name,
                        "prefer": p["prefer"], "query_n": s + 1,
                        "result_ids": [j["id"] for j in shortlist[:8]],
                    })
                for j in viewed:
                    log_activity(activity_fh, {
                        "kind": "view", "voter_id": voter, "persona": persona_name,
                        "job_id": j["id"],
                    })

            # Reports — one per (voter, job); biased toward persona reasons + low-trust rows.
            if viewed and rng.random() < p["report_p"]:
                # Scam hunters lean toward weaker trust scores.
                candidates = sorted(
                    viewed,
                    key=lambda j: (j.get("trust") or {}).get("score", 100)
                    if p["prefer"] == "low_trust" else 0,
                )
                job = candidates[0] if p["prefer"] == "low_trust" else rng.choice(viewed)
                reason = rng.choice(p["report_bias"])
                stats["report_attempts"] += 1
                if dry_run:
                    stats["reports"] += 1
                else:
                    try:
                        append_report(
                            job["id"], url=job.get("url"), reason=reason,
                            source=SIM_SOURCE, voter_id=voter, area=area,
                        )
                        stats["reports"] += 1
                        if activity_fh:
                            log_activity(activity_fh, {
                                "kind": "report", "voter_id": voter, "persona": persona_name,
                                "job_id": job["id"], "reason": reason,
                            })
                    except DuplicateReport:
                        stats["report_dupes"] += 1

            # Offline email-header scans; only strongly-linked results become community mail rows.
            if viewed and rng.random() < p["mail_p"]:
                job = rng.choice(viewed)
                want_scam = persona_name in ("scam_hunter", "mail_paranoid") and rng.random() < 0.55
                if p.get("prefer_legit_mail"):
                    want_scam = False
                raw = synthetic_headers(job, scam=want_scam, rng=rng)
                fp = fingerprint_headers(raw)
                scored = score_mail_offline(raw, job, prefer_legit=bool(p.get("prefer_legit_mail")))
                stats["mail_scans"] += 1
                if activity_fh:
                    log_activity(activity_fh, {
                        "kind": "mail_scan", "voter_id": voter, "persona": persona_name,
                        "job_id": job["id"], "scam_template": want_scam,
                        "attached": bool(scored),
                        "flags": (scored or {}).get("flags") or [],
                    })
                if scored and not dry_run:
                    try:
                        append_mail_evidence(
                            job["id"], voter_id=voter, fingerprint=fp,
                            relation=scored["relation"], security=scored["security"],
                            weight=scored["weight"], recommendation=scored["recommendation"],
                            area=area, source=SIM_SOURCE,
                        )
                        stats["mail_attached"] += 1
                    except (DuplicateReport, ValueError):
                        stats["mail_skipped"] += 1
                elif scored:
                    stats["mail_attached"] += 1

            # Some seekers "apply" — feeds market-chart pressure (and future competition map).
            if viewed and rng.random() < 0.18:
                job = rng.choice(viewed)
                stats["applies"] += 1
                if activity_fh:
                    log_activity(activity_fh, {
                        "kind": "apply", "voter_id": voter, "persona": persona_name,
                        "job_id": job["id"],
                    })

            if rng.random() < p["waitlist_p"]:
                stats["waitlist"] += 1
                if not dry_run:
                    append_waitlist(f"user{i:04d}@sim.fidajo.test", persona_name)
                    if activity_fh:
                        log_activity(activity_fh, {
                            "kind": "waitlist", "voter_id": voter, "persona": persona_name,
                        })
    finally:
        if activity_fh:
            activity_fh.close()
            try:
                ACTIVITY_PATH.chmod(0o600)
            except OSError:
                pass

    return dict(stats)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--users", type=int, default=0, help="How many simulated visitors to run (0 = none)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--wipe", action="store_true",
                    help="Delete all sim-demo rows from reports/waitlist/activity "
                         "(keeps real visitors AND never touches state/jobs.db)")
    ap.add_argument("--dry-run", action="store_true", help="Exercise personalities without writing")
    ap.add_argument("--status", action="store_true", help="Show current sim vs real row counts and exit")
    ap.add_argument("--show-space", action="store_true",
                    help="Print domain space scores (openings vs apply pressure) and exit")
    args = ap.parse_args()

    if args.show_space and args.users <= 0 and not args.wipe:
        show_space()
        return 0

    if args.status or (not args.wipe and args.users <= 0 and not args.show_space):
        reports = []
        if REPORTS_PATH.exists():
            for line in REPORTS_PATH.read_text(encoding="utf-8").splitlines():
                try:
                    reports.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        from community import is_sim_entry
        sim_r = sum(1 for e in reports if is_sim_entry(e))
        real_r = len(reports) - sim_r
        wl = []
        if WAITLIST_PATH.exists():
            for line in WAITLIST_PATH.read_text(encoding="utf-8").splitlines():
                try:
                    wl.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        sim_w = sum(1 for e in wl if is_sim_entry(e))
        act = ACTIVITY_PATH.stat().st_size if ACTIVITY_PATH.exists() else 0
        real_act = REAL_ACTIVITY_PATH.stat().st_size if REAL_ACTIVITY_PATH.exists() else 0
        jobs_n = 0
        db = ROOT / "state" / "jobs.db"
        if db.exists():
            import sqlite3
            jobs_n = sqlite3.connect(str(db)).execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        print(json.dumps({
            "jobs_db_total": jobs_n,
            "reports_sim": sim_r, "reports_real": real_r,
            "waitlist_sim": sim_w, "waitlist_real": len(wl) - sim_w,
            "sim_activity_bytes": act,
            "real_activity_bytes": real_act,
            "note": "wipe clears sim_* only; jobs.db and real activity stay",
        }, indent=2))
        if args.users <= 0 and not args.wipe:
            return 0

    if args.wipe:
        if args.dry_run:
            print("dry-run: would wipe sim-demo traffic")
        else:
            result = wipe_simulated()
            print(json.dumps({"wiped": result}, indent=2))

    if args.users > 0:
        jobs = load_jobs()
        print(f"simulating {args.users} users over {len(jobs)} cached jobs "
              f"(seed={args.seed}, dry_run={args.dry_run})", flush=True)
        stats = run_sim(users=args.users, seed=args.seed, dry_run=args.dry_run)
        print(json.dumps({"stats": stats}, indent=2))

    if args.show_space:
        print("--- space after ---", flush=True)
        show_space()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
