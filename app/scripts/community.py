"""Shared community reports: broken / expired / scam signals from visitors.

Reports live in an append-only JSONL next to the waitlist (not in jobs.db) so a
flood of anonymous POSTs cannot rewrite the job table directly. Nightly, when
the same job_id accumulates enough recent reports, the matching row is skipped
out of the queue. The public catalog also surfaces a per-job count as a badge.

Anti-abuse: one report per (voter_id, job_id) in the window; optional ip_hash for
ops; coarse area (region/country) may be stored privately and shown only as
aggregated labels — never a raw IP in the public API.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

REASONS = frozenset({"broken", "expired", "scam", "other"})
# Anonymous reports are easy to spam; require several agreeing reports before auto-skip.
SKIP_AT = 5
DOMAIN_FLAG_AT = 3  # agreeing domain flags before soft-alert is considered "confirmed"
WINDOW_DAYS = 30
PATH = Path.home() / ".config" / "job-hunt" / "reports.jsonl"
WAITLIST_PATH = Path.home() / ".config" / "job-hunt" / "waitlist.jsonl"
BDS_PATH = Path.home() / ".config" / "job-hunt" / "bds-attempts.jsonl"
# What a visitor clicked while BDS Avoid was locked. "off" clears it; "prefer" flips it.
BDS_TRIED = frozenset({"off", "prefer"})
# Traffic from scripts/sim_demo_users.py — wipeable; still counts toward Fit / skips / chart.
SIM_SOURCE = "sim-demo"
SIM_VOTER_PREFIX = "sim-"
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


class DuplicateReport(ValueError):
    """Same browser/voter already reported this job (or domain) in the window."""


def is_sim_entry(entry: dict) -> bool:
    """True for synthetic demo-traffic rows (safe to delete without touching real visitors)."""
    src = str(entry.get("source") or "")
    vid = str(entry.get("voter_id") or "")
    email = str(entry.get("email") or "")
    return (
        src == SIM_SOURCE
        or src.startswith("sim-")
        or vid.startswith(SIM_VOTER_PREFIX)
        or email.endswith("@sim.fidajo.test")
    )

def normalize_domain(domain: str | None) -> str:
    d = (domain or "").strip().lower().removeprefix("http://").removeprefix("https://").removeprefix("@")
    if "@" in d:
        d = d.rsplit("@", 1)[-1]
    d = d.split("/")[0].split("?")[0].removeprefix("www.")
    return d


def _now() -> datetime:
    return datetime.now().astimezone()


def _append_jsonl(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            rows.append(entry)
    return rows


def append_bds_attempt(
    voter_id: str,
    tried: str,
    *,
    ip_hash: str | None = None,
    area: str | None = None,
    source: str = "fidajo-demo",
) -> dict | None:
    """Record a click that would leave BDS Avoid. Same voter+stance inside 6h is one row.

    Returns the stored entry, or None when the click is a duplicate.
    """
    voter_id = (voter_id or "").strip()[:64]
    tried = (tried or "").strip().lower()
    if not voter_id or tried not in BDS_TRIED:
        raise ValueError("invalid bds attempt")
    cutoff = _now() - timedelta(hours=6)
    for prev in _read_jsonl(BDS_PATH)[-400:]:
        if prev.get("voter_id") != voter_id or prev.get("tried") != tried:
            continue
        try:
            seen = datetime.fromisoformat(str(prev.get("at") or ""))
        except ValueError:
            continue
        if seen >= cutoff:
            return None
    entry = {
        "voter_id": voter_id,
        "tried": tried,
        "at": _now().isoformat(timespec="seconds"),
        "source": (source or "fidajo-demo")[:40],
    }
    if ip_hash:
        entry["ip_hash"] = str(ip_hash)[:32]
    if area:
        entry["area"] = str(area)[:40]
    _append_jsonl(BDS_PATH, entry)
    return entry


def list_bds_attempts(path: Path | None = None, *, limit: int = 200) -> list[dict]:
    """Newest attempts first. Owner view only — never a public response."""
    rows = _read_jsonl(path or BDS_PATH)
    return list(reversed(rows))[:limit]


def hash_ip(ip: str | None, *, salt: str = "fidajo-report") -> str | None:
    """One-way IP fingerprint for ops / dedup — never store the raw address."""
    ip = (ip or "").strip()
    if not ip or ip in ("127.0.0.1", "::1"):
        return None
    return hashlib.sha256(f"{salt}|{ip}".encode()).hexdigest()[:16]


def append(
    job_id: str,
    *,
    url: str | None,
    reason: str,
    source: str = "fidajo-demo",
    voter_id: str | None = None,
    ip_hash: str | None = None,
    area: str | None = None,
) -> dict:
    """Validate and append one report. Returns the stored entry.

    Raises ValueError on bad input, DuplicateReport if voter_id already reported job_id.
    """
    job_id = (job_id or "").strip()[:64]
    reason = (reason or "").strip().lower()
    voter_id = (voter_id or "").strip()[:64] or None
    if not job_id or reason not in REASONS:
        raise ValueError("invalid report")
    if voter_id:
        for e in _recent():
            if e.get("job_id") == job_id and e.get("voter_id") == voter_id:
                raise DuplicateReport("already reported")
    entry = {
        "kind": "report",
        "job_id": job_id,
        "url": (url or "")[:500] or None,
        "reason": reason,
        "source": (source or "fidajo-demo")[:40],
        "at": _now().isoformat(timespec="seconds"),
    }
    if voter_id:
        entry["voter_id"] = voter_id
    if ip_hash:
        entry["ip_hash"] = str(ip_hash)[:32]
    if area:
        entry["area"] = str(area)[:40]
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    try:
        PATH.chmod(0o600)
    except OSError:
        pass
    return entry


def append_domain(
    domain: str,
    *,
    voter_id: str | None = None,
    expected_company: str | None = None,
    note: str | None = None,
    source: str = "fidajo-demo",
    ip_hash: str | None = None,
    area: str | None = None,
) -> dict:
    """Community typo-squat / lookalike domain flag. Shared across visitors; no message body."""
    domain = normalize_domain(domain)
    voter_id = (voter_id or "").strip()[:64] or None
    if not domain or not _DOMAIN_RE.match(domain) or len(domain) > 200:
        raise ValueError("invalid domain")
    if voter_id:
        for e in _recent():
            if e.get("kind") == "domain" and e.get("domain") == domain and e.get("voter_id") == voter_id:
                raise DuplicateReport("domain already reported")
    entry = {
        "kind": "domain",
        "domain": domain,
        "expected_company": (expected_company or "")[:120] or None,
        "note": (note or "")[:200] or None,
        "source": (source or "fidajo-demo")[:40],
        "at": _now().isoformat(timespec="seconds"),
    }
    if voter_id:
        entry["voter_id"] = voter_id
    if ip_hash:
        entry["ip_hash"] = str(ip_hash)[:32]
    if area:
        entry["area"] = str(area)[:40]
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    try:
        PATH.chmod(0o600)
    except OSError:
        pass
    return entry


def append_mail_evidence(
    job_id: str,
    *,
    voter_id: str,
    fingerprint: str,
    relation: int,
    security: int,
    weight: int,
    recommendation: str,
    ip_hash: str | None = None,
    area: str | None = None,
    source: str | None = None,
) -> dict:
    """Append bounded, strongly-linked email evidence without message text or addresses.

    A duplicate email fingerprint counts once globally per job. One browser may contribute
    at most five distinct messages per job in the rolling window.
    """
    job_id = (job_id or "").strip()[:64]
    voter_id = (voter_id or "").strip()[:64]
    fingerprint = (fingerprint or "").strip().lower()
    recommendation = (recommendation or "").strip().lower()
    if (
        not job_id or not voter_id or not re.fullmatch(r"[a-f0-9]{24}", fingerprint)
        or not 65 <= relation <= 100 or not -100 <= security <= 100
        or weight == 0 or not -4 <= weight <= 5
        or recommendation not in {"attach", "scam"}
        or (recommendation == "attach" and weight < 0)
        or (recommendation == "scam" and weight > 0)
    ):
        raise ValueError("invalid mail evidence")

    recent = _recent()
    retracted = {
        (e.get("job_id"), e.get("voter_id"), e.get("fingerprint"))
        for e in recent if e.get("kind") == "mail_retract"
    }
    if any(
        e.get("kind") == "mail" and e.get("job_id") == job_id and e.get("fingerprint") == fingerprint
        and (job_id, e.get("voter_id"), fingerprint) not in retracted
        for e in recent
    ):
        raise DuplicateReport("email evidence already counted")
    voter_items = [
        e for e in recent
        if e.get("kind") == "mail" and e.get("job_id") == job_id and e.get("voter_id") == voter_id
    ]
    if len(voter_items) >= 5:
        raise DuplicateReport("mail evidence limit reached")

    entry = {
        "kind": "mail",
        "job_id": job_id,
        "voter_id": voter_id,
        "fingerprint": fingerprint,
        "relation": relation,
        "security": security,
        "weight": weight,
        "recommendation": recommendation,
        "at": _now().isoformat(timespec="seconds"),
    }
    if source:
        entry["source"] = str(source)[:40]
    if ip_hash:
        entry["ip_hash"] = str(ip_hash)[:32]
    if area:
        entry["area"] = str(area)[:40]
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    try:
        PATH.chmod(0o600)
    except OSError:
        pass
    return entry


def retract_mail_evidence(job_id: str, *, voter_id: str, fingerprint: str) -> dict:
    """Append a reversible tombstone when the original voter removes shared evidence."""
    job_id = (job_id or "").strip()[:64]
    voter_id = (voter_id or "").strip()[:64]
    fingerprint = (fingerprint or "").strip().lower()
    recent = _recent()
    owns = any(
        e.get("kind") == "mail" and e.get("job_id") == job_id
        and e.get("voter_id") == voter_id and e.get("fingerprint") == fingerprint
        for e in recent
    )
    retracted = any(
        e.get("kind") == "mail_retract" and e.get("job_id") == job_id
        and e.get("voter_id") == voter_id and e.get("fingerprint") == fingerprint
        for e in recent
    )
    if not owns or retracted:
        raise ValueError("mail evidence not retractable")
    entry = {
        "kind": "mail_retract", "job_id": job_id, "voter_id": voter_id,
        "fingerprint": fingerprint, "at": _now().isoformat(timespec="seconds"),
    }
    if voter_id.startswith(SIM_VOTER_PREFIX):
        entry["source"] = SIM_SOURCE
    with PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _rewrite_jsonl(path: Path, keep) -> int:
    """Filter a JSONL file in place. Returns how many lines were removed."""
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    kept, removed = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        if keep(e):
            kept.append(line)
        else:
            removed += 1
    path.write_text(("\n".join(kept) + ("\n" if kept else "")), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return removed


def wipe_simulated() -> dict[str, int]:
    """Delete all sim-tagged demo traffic. Never touches jobs.db or real visitor rows."""
    removed_reports = _rewrite_jsonl(PATH, lambda e: not is_sim_entry(e))
    removed_waitlist = _rewrite_jsonl(WAITLIST_PATH, lambda e: not is_sim_entry(e))
    activity = Path.home() / ".config" / "job-hunt" / "sim_activity.jsonl"
    activity_bytes = activity.stat().st_size if activity.exists() else 0
    if activity.exists():
        activity.unlink()
    return {
        "reports_removed": removed_reports,
        "waitlist_removed": removed_waitlist,
        "activity_bytes_cleared": activity_bytes,
    }


def _recent(days: int = WINDOW_DAYS) -> list[dict]:
    if not PATH.exists():
        return []
    cutoff = _now() - timedelta(days=days)
    out = []
    for line in PATH.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            at = datetime.fromisoformat(e.get("at", ""))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.astimezone()
        # Domain flags have no job_id; job reports/mail require one.
        if at >= cutoff and (e.get("job_id") or e.get("kind") == "domain"):
            out.append(e)
    return out


def flagged_domains(days: int = WINDOW_DAYS) -> dict[str, dict]:
    """domain -> {total, expected_company[], areas[]} for the public board alert strip."""
    totals: Counter = Counter()
    expected: dict[str, Counter] = {}
    areas: dict[str, Counter] = {}
    for e in _recent(days):
        if e.get("kind") != "domain":
            continue
        d = normalize_domain(e.get("domain"))
        if not d:
            continue
        totals[d] += 1
        company = (e.get("expected_company") or "").strip()
        if company:
            expected.setdefault(d, Counter())[company] += 1
        a = (e.get("area") or "").strip()
        if a:
            areas.setdefault(d, Counter())[a] += 1
    return {
        d: {
            "total": totals[d],
            "confirmed": totals[d] >= DOMAIN_FLAG_AT,
            "expected_company": [k for k, _ in expected.get(d, Counter()).most_common(3)],
            "areas": [k for k, _ in areas.get(d, Counter()).most_common(3)],
        }
        for d in totals
    }


def counts(days: int = WINDOW_DAYS) -> dict[str, int]:
    """job_id -> number of recent reports (any reason)."""
    return {k: v["total"] for k, v in summaries(days).items()}


def summaries(days: int = WINDOW_DAYS) -> dict[str, dict]:
    """Public-safe report + email-trust aggregates. Never exposes voter/fingerprint/IP."""
    buckets: dict[str, Counter] = {}
    totals: Counter = Counter()
    areas: dict[str, Counter] = {}
    mail_weights: Counter = Counter()
    mail_counts: Counter = Counter()
    mail_groups: dict[tuple[str, str], list[dict]] = {}
    recent = _recent(days)
    retracted = {
        (e.get("job_id"), e.get("voter_id"), e.get("fingerprint"))
        for e in recent if e.get("kind") == "mail_retract"
    }
    for e in recent:
        if e.get("kind") == "domain":
            continue  # surfaced via flagged_domains(), not per-job tallies
        jid = e.get("job_id")
        if not jid:
            continue
        if e.get("kind", "report") == "mail":
            if (jid, e.get("voter_id"), e.get("fingerprint")) in retracted:
                continue
            key = (jid, str(e.get("voter_id") or "anonymous"))
            mail_groups.setdefault(key, []).append(e)
            mail_counts[jid] += 1
        elif e.get("kind") == "mail_retract":
            continue
        else:
            totals[jid] += 1
            buckets.setdefault(jid, Counter())[e.get("reason") or "other"] += 1
        a = (e.get("area") or "").strip()
        if a:
            areas.setdefault(jid, Counter())[a] += 1
    # A correspondence thread is useful corroboration, not N independent votes. Per browser/job,
    # messages decay to 100%, 50%, 25%, then 10%; independent visitors still corroborate.
    decay = (1.0, 0.5, 0.25)
    for (jid, _voter), items in mail_groups.items():
        items.sort(key=lambda e: str(e.get("at") or ""), reverse=True)
        weighted = sum(
            int(e.get("weight") or 0) * (decay[i] if i < len(decay) else 0.1)
            for i, e in enumerate(items)
        )
        mail_weights[jid] += round(weighted)
    return {
        jid: {
            "total": totals[jid],
            "by_reason": dict(buckets.get(jid, Counter())),
            "mail_count": mail_counts[jid],
            "mail_trust": max(-15, min(12, mail_weights[jid])),
            # Top few coarse regions only — never IP or voter_id.
            "areas": [k for k, _ in areas.get(jid, Counter()).most_common(5)],
        }
        for jid in set(totals) | set(mail_counts)
    }

def apply_skips(store, *, threshold: int = SKIP_AT, days: int = WINDOW_DAYS) -> int:
    """Skip queued jobs that enough visitors flagged as broken/expired/scam.

    Tailored (`done`) rows are left alone — the owner may still want the documents —
    but they stay out of the public demo catalog via skip_reason filtering below.
    Returns how many rows were newly skipped.
    """
    # Count actionable reasons toward auto-removal — including sim-demo traffic so load
    # tests exercise the same Fit / skip / landscape path as real visitors.
    tallies: Counter[str] = Counter()
    for e in _recent(days):
        if e.get("kind", "report") == "report" and e.get("reason") in ("broken", "expired", "scam"):
            tallies[e["job_id"]] += 1
    n = 0
    for job_id, c in tallies.items():
        if c < threshold:
            continue
        # Demo ids are "j123"; private DB ids are integers.
        raw = job_id[1:] if job_id.startswith("j") and job_id[1:].isdigit() else job_id
        if not str(raw).isdigit():
            continue  # probe/synthetic ids — no DB row
        row = store.get(int(raw))
        if not row or row["status"] not in ("queued", "needs_jd"):
            continue
        if (row["skip_reason"] or "").startswith("community:"):
            continue
        store.set_rule_result(int(raw), row["rule_score"], f"community: {c} reports in {days}d")
        n += 1
    return n
