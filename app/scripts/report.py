"""Daily _index.md and the short stdout summary for the scheduled run."""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from store import Store, norm


def _cell(s) -> str:
    return str(s or "").replace("|", "/").replace("\n", " ").strip()


def write_index(store: Store, day_dir: Path, run: dict) -> Path:
    """`run` keys: started, finished, fetched, new, skipped_rows, generated, failed, errors,
    gpu_down, still_queued, source_errors."""
    day_dir.mkdir(parents=True, exist_ok=True)
    rows = store.db.execute(
        "SELECT * FROM jobs WHERE status='done' AND output_dir LIKE ? ORDER BY fit_score DESC, rule_score DESC",
        (f"{day_dir}/%",)).fetchall()

    entries, review = [], 0
    for r in rows:
        meta_path = Path(r["output_dir"]) / "meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        flags = meta.get("flags", [])
        needs_review = any(f.startswith("NEEDS_REVIEW") for f in flags)
        review += needs_review
        entries.append((r, needs_review, meta.get("group", "")))

    out = [f"# Job matches: {day_dir.name}", ""]
    if run.get("gpu_down"):
        out += [f"> **All model endpoints unreachable** (GPU primary and local fallback). "
                f"{run['still_queued']} job(s) are still waiting and will be processed on the next run.", ""]
    out.append(f"Run: {run['started'][11:16]} → {run['finished'][11:16]} | Fetched {run['fetched']} | "
               f"New {run['new']} | Skipped {len(run['skipped_rows'])} | Generated {run['generated']} | "
               f"Failed {run['failed']} | Still queued {run['still_queued']}")
    out.append("")
    if review:
        out += [f"⚠️ Needs review: {review} (see Flags column and meta.json)", ""]

    out += ["| Fit | Role | Company | Title | Location | Mode | Link | Folder | Flags |",
            "|----:|------|---------|-------|----------|------|------|--------|-------|"]
    for r, needs_review, group in entries:
        rel = Path(r["output_dir"]).relative_to(day_dir).as_posix()
        fit = f"{r['fit_score']:.0f}" if r["fit_score"] is not None else "–"
        out.append(f"| {fit} | {_cell(group)} | {_cell(r['company'])} | {_cell(r['title'])} | "
                   f"{_cell(r['location'])} | {work_mode(r['location'], r['jd_text'])} | "
                   f"[posting]({r['url']}) | [open](./{rel}/) | "
                   f"{'⚠️ review' if needs_review else ''} |")
    if not entries:
        out.append("| – | – | (no documents generated) | | | | | | |")

    fit_notes = [f"- **{_cell(r['company'])} — {_cell(r['title'])}** ({r['fit_score']}): {_cell(r['fit_rationale'])}"
                 for r, _, _ in entries if r["fit_rationale"]]
    if fit_notes:
        out += ["", "## Why these fit", *fit_notes]

    skipped = run["skipped_rows"]
    if skipped:
        out += ["", "## Skipped (and why)", ""]
        for reason, n in Counter(s["reason"] for s in skipped).most_common():
            out.append(f"- {n} × {reason}")
        near = sorted((s for s in skipped if s["score"]), key=lambda s: -s["score"])[:15]
        if near:
            out += ["", "Closest misses:", ""]
            out += [f"- {s['score']} — {_cell(s['company'])}: {_cell(s['title'])} ({_cell(s['location'])}) — "
                    f"{s['reason']} — [posting]({s['url']})" for s in near]

    if run.get("errors") or run.get("source_errors"):
        out += ["", "## Errors", ""]
        out += [f"- source **{name}**: {_cell(err)}" for name, err in run.get("source_errors", [])]
        out += [f"- job {e['id']} {_cell(e['company'])} — {_cell(e['title'])}: {_cell(e['error'])[:300]}"
                for e in run.get("errors", [])]

    path = day_dir / "_index.md"
    path.write_text("\n".join(out) + "\n")
    return path


_MULTI_SPLIT = re.compile(r";|\||\s/\s|\bor\b|\n")


def work_mode(location: str, jd: str) -> str:
    """Remote | Hybrid | On-site | Unclear. Location text wins; the JD is fallback evidence."""
    loc, body = (location or "").lower(), (jd or "").lower()[:8000]
    if "hybrid" in loc:
        return "Hybrid"
    if "remote" in loc or "anywhere" in loc:
        return "Remote or Hybrid" if "hybrid" in body else "Remote"
    if re.search(r"\bhybrid\b", body):
        return "Hybrid"
    if re.search(r"\b(on-site|onsite|in-office|in office|in person|in-person)\b", body):
        return "On-site"
    return "Unclear"


def where(location: str, classify) -> str:
    """Boston area | Remote | Elsewhere | Unknown, noting multi-location postings."""
    parts = [p.strip() for p in _MULTI_SPLIT.split(location or "") if p.strip()]
    kinds = [classify(p) for p in parts] or ["unknown"]
    label = {"home": "Boston area", "remote": "Remote", "remote_foreign": "Remote (non-US)",
             "elsewhere": "Elsewhere", "unknown": "Unknown"}
    best = next((k for k in ("home", "remote", "elsewhere", "remote_foreign", "unknown") if k in kinds), "unknown")
    return label[best] + (f" (+{len(parts) - 1} more)" if len(parts) > 1 else "")


def write_master(store: Store, out_root: Path, group_of, classify) -> None:
    """Cross-day views: ALL_JOBS.md (generated docs, by role > title > newest) and all_jobs.csv (every job)."""
    rows = [dict(r) for r in store.db.execute("SELECT * FROM jobs ORDER BY first_seen DESC")]
    for r in rows:
        r["role_group"] = group_of(r["title"] or "")
        r["where"] = where(r["location"], classify)
        r["work_mode"] = work_mode(r["location"], r["jd_text"])

    cols = ["id", "status", "role_group", "title", "company", "location", "where", "work_mode", "salary_min",
            "salary_max", "salary_currency", "fit_score", "rule_score", "first_seen", "processed_at", "url", "output_dir", "skip_reason"]
    with open(out_root / "all_jobs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    done = [r for r in rows if r["status"] == "done"]
    out = ["# All generated jobs", "",
           f"{len(done)} tailored | {sum(r['status'] == 'queued' for r in rows)} queued | "
           f"{len(rows)} tracked in total (see `all_jobs.csv` for every job incl. skipped).", ""]
    for group in sorted({r["role_group"] for r in done}):
        items = sorted((r for r in done if r["role_group"] == group),
                       key=lambda r: (norm(r["title"]), -(datetime.fromisoformat(r["processed_at"]).timestamp())))
        out += [f"## {group} ({len(items)})", "",
                "| Title | Company | Where | Work mode | Fit | Date | Link | Folder |",
                "|-------|---------|-------|-----------|----:|------|------|--------|"]
        for r in items:
            rel = Path(r["output_dir"]).relative_to(out_root).as_posix()
            fit = f"{r['fit_score']:.0f}" if r["fit_score"] is not None else "–"
            out.append(f"| {_cell(r['title'])} | {_cell(r['company'])} | {r['where']} | {r['work_mode']} | {fit} | "
                       f"{r['processed_at'][:10]} | [posting]({r['url']}) | [open](./{rel}/) |")
        out.append("")
    (out_root / "ALL_JOBS.md").write_text("\n".join(out))


def summary_text(run: dict, index_path: Path, top: list) -> str:
    lines = []
    if run.get("gpu_down"):
        lines.append(f"All model endpoints unreachable — {run['still_queued']} job(s) waiting for next run.")
    lines.append(f"Job hunt {index_path.parent.name}: fetched {run['fetched']}, new {run['new']}, "
                 f"skipped {len(run['skipped_rows'])}, generated {run['generated']}, failed {run['failed']}, "
                 f"still queued {run['still_queued']}.")
    for r in top[:5]:
        lines.append(f"  {r['fit_score']:>3} {r['company']} — {r['title']} ({r['location']})")
    if run.get("source_errors"):
        lines.append("Source errors: " + ", ".join(n for n, _ in run["source_errors"]))
    lines.append(f"Index: {index_path}")
    return "\n".join(lines)
