"""Refresh site/jobs.json from jobs.db — recent public-shaped rows only.

Run on the private machine (has jobs.db), then push the snapshot to the VPS:

  .venv/bin/python scripts/refresh_demo_jobs.py --limit 800 --max-age-days 21
  # see deploy/fidajo/scripts/push-catalog.sh
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from demo_catalog import build_from_db

ROOT = Path(__file__).resolve().parents[1]

# Match live /site/api/jobs (ui.py) so the offline snapshot is large enough to filter.
DEFAULT_LIMIT = 800
DEFAULT_MAX_AGE_DAYS = 21


def _parse_seen(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    # Accept YYYY-MM-DD or ISO timestamps
    try:
        if len(text) == 10:
            return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def drop_stale(catalog: dict, *, max_age_days: int) -> dict:
    """Remove jobs older than max_age_days (by first_seen). Keeps probe_* rows."""
    if max_age_days <= 0:
        return catalog
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    kept = []
    for job in catalog.get("jobs") or []:
        jid = str(job.get("id") or "")
        if jid.startswith("probe-"):
            kept.append(job)
            continue
        seen = _parse_seen(job.get("first_seen"))
        if seen is None or seen >= cutoff:
            kept.append(job)
    catalog = dict(catalog)
    catalog["jobs"] = kept
    catalog["count"] = len(kept)
    return catalog


def refresh(
    db_path: Path | None = None,
    out: Path | None = None,
    *,
    limit: int = DEFAULT_LIMIT,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    dns_check: bool = False,
) -> Path:
    catalog = build_from_db(db_path, limit=limit, dns_check=dns_check)
    catalog = drop_stale(catalog, max_age_days=max_age_days)
    catalog["generated"] = "catalog-refresh"
    catalog["max_age_days"] = max_age_days
    out = out or (ROOT / "site" / "jobs.json")
    out.write_text(json.dumps(catalog, indent=2), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT,
        help="Max rows pulled from jobs.db before age filter",
    )
    ap.add_argument(
        "--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS,
        help="Drop jobs older than this (0 = keep all)",
    )
    ap.add_argument("--dns-check", action="store_true", help="Run DNS trust checks (slower)")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    path = refresh(
        out=args.out,
        limit=args.limit,
        max_age_days=args.max_age_days,
        dns_check=args.dns_check,
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"wrote {path} ({data.get('count')} jobs, max_age_days={args.max_age_days})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
