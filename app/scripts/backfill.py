#!/usr/bin/env python3
"""One-off data repair for rows ingested before text cleaning and currency support existed.

  - company/title/location: entities, mojibake, invisible chars, whitespace (fuzzy_key recomputed)
  - jd_text: entities, mojibake, invisible chars (layout preserved)
  - pay: re-parsed from the JD with currency; a JD-stated range wins over the old USD-only parse,
    otherwise the stored figures are kept (NULL currency = USD)

Dry run by default; --apply takes a consistent backup of the DB first. Safe to re-run.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from money import parse_pay  # noqa: E402
from store import Store, fuzzy_key  # noqa: E402
from textutil import clean_line, fix_text  # noqa: E402


def plan(row: sqlite3.Row) -> dict:
    """Column -> new value for everything that would change on this row."""
    new = {c: clean_line(row[c]) for c in ("company", "title", "location")}
    new["jd_text"] = fix_text(row["jd_text"])
    lo, hi, cur = parse_pay(new["jd_text"])
    if lo is not None:
        new.update(salary_min=lo, salary_max=hi, salary_currency=cur)
    changes = {c: v for c, v in new.items() if v != row[c]}
    text_changed = any(c in changes for c in ("company", "title", "location"))
    if text_changed:
        merged = {**{c: row[c] for c in ("company", "title", "location")}, **changes}
        changes["fuzzy_key"] = fuzzy_key(merged["company"], merged["title"], merged["location"])
    return changes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(ROOT / "state" / "jobs.db"))
    ap.add_argument("--apply", action="store_true", help="write changes (default: report only)")
    args = ap.parse_args()

    store = Store(args.db)  # runs the additive salary_currency migration
    rows = store.db.execute("SELECT * FROM jobs").fetchall()
    plans = [(r["id"], p) for r in rows if (p := plan(r))]
    tally: dict[str, int] = {}
    for _, p in plans:
        for c in p:
            tally[c] = tally.get(c, 0) + 1
    print(f"{len(plans)}/{len(rows)} rows change: {tally}")
    if not args.apply:
        print("dry run; pass --apply to write")
        return 0

    backup = Path(args.db).with_suffix(f".bak-{datetime.now():%Y%m%d-%H%M%S}")
    with sqlite3.connect(str(backup)) as dst:
        store.db.backup(dst)
    print(f"backup: {backup}")
    with store.db:  # single transaction: all or nothing
        for job_id, p in plans:
            cols = ", ".join(f"{c}=?" for c in p)
            store.db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*p.values(), job_id))
    print("applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
