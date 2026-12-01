"""Ad-hoc job-description → tailored resume + cover letter (private board).

Takes a pasted JD (optionally with title/company/location), runs the same Tailor
+ render path as the nightly pipeline, and writes downloadable files under
output/adhoc/<stamp>-<slug>/. Does not require the job to exist in jobs.db.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from llm import EndpointDown, LLM
from render import render_cover_letter, render_job_md, render_resume
from run_nightly import ROOT, load_config, slugify
from tailor import Tailor, ValidationError

log = logging.getLogger("jobhunt.adhoc_prepare")

ADHOC_ROOT = (ROOT / "output" / "adhoc").resolve()
DOWNLOADABLE = ("resume.docx", "cover_letter.docx", "resume.md", "cover_letter.md", "job.md", "meta.json")


def _infer_fields(jd_text: str, title: str, company: str) -> tuple[str, str]:
    """Best-effort title/company from the first lines when the form left them blank."""
    lines = [ln.strip() for ln in jd_text.splitlines() if ln.strip()]
    if not title and lines:
        # Common paste: first line is the role title.
        cand = re.sub(r"\s+", " ", lines[0])[:120]
        if 3 <= len(cand) <= 120 and not re.search(r"https?://", cand, re.I):
            title = cand
    if not company and len(lines) >= 2:
        cand = re.sub(r"\s+", " ", lines[1])[:120]
        # Skip lines that look like locations or salary.
        if cand and not re.search(r"\$|remote|hybrid|\d{5}|https?://", cand, re.I):
            if len(cand) <= 80:
                company = cand
    return title or "Role", company or "Company"


def build_job(jd_text: str, title: str = "", company: str = "", location: str = "") -> dict:
    jd = (jd_text or "").strip()
    if len(jd) < 80:
        raise ValueError("Paste a fuller job description (at least a short posting).")
    title, company = _infer_fields(jd, (title or "").strip(), (company or "").strip())
    digest = hashlib.sha256(jd.encode("utf-8", errors="replace")).hexdigest()[:12]
    return {
        "id": 0,
        "primary_key": f"adhoc:{digest}",
        "fuzzy_key": digest,
        "source": "adhoc",
        "url": "",
        "company": company,
        "title": title,
        "location": (location or "").strip(),
        "jd_text": jd[:50_000],
        "attempts": 0,
    }


def prepare_documents(
    jd_text: str,
    title: str = "",
    company: str = "",
    location: str = "",
) -> dict:
    """Run Tailor + render. Returns paths and preview text for the UI."""
    prefs, resume, style = load_config()
    job = build_job(jd_text, title, company, location)
    llm = LLM(prefs["model"])
    if not llm.healthy():
        raise EndpointDown("No local model endpoint is reachable. Start the model server and retry.")

    tailor = Tailor(llm, resume, style, prefs.get("candidate_goals", ""))
    t0 = time.time()
    sel, flags, stats = tailor.select_resume(job)
    body, lflags, lstats = tailor.write_letter(job, sel.get("keywords_missing"))
    flags += lflags

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = f"{stamp}-{slugify(job['company'] + '-' + job['title'])}-{job['fuzzy_key'][:6]}"
    final = ADHOC_ROOT / folder
    tmp = ADHOC_ROOT / f".{folder}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    render_resume(resume, sel, tmp)
    render_cover_letter(resume, job, body, tmp)
    render_job_md(job, tmp)
    meta = {
        "kind": "adhoc",
        "company": job["company"],
        "title": job["title"],
        "location": job["location"],
        "fuzzy_key": job["fuzzy_key"],
        "model": llm.model,
        "num_ctx": llm.options["num_ctx"],
        "base_url": llm.base,
        "using_fallback": llm.using_fallback,
        "fit_score": sel.get("fit_score"),
        "fit_rationale": sel.get("fit_rationale"),
        "keywords_matched": sel.get("keywords_matched"),
        "keywords_missing": sel.get("keywords_missing"),
        "flags": flags,
        "calls": stats + lstats,
        "total_s": round(time.time() - t0, 1),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    (tmp / "meta.json").write_text(json.dumps(meta, indent=2))
    shutil.rmtree(final, ignore_errors=True)
    ADHOC_ROOT.mkdir(parents=True, exist_ok=True)
    tmp.rename(final)

    def _read(name: str) -> str:
        p = final / name
        return p.read_text() if p.exists() else ""

    files = [n for n in DOWNLOADABLE if (final / n).exists()]
    return {
        "id": folder,
        "company": job["company"],
        "title": job["title"],
        "location": job["location"],
        "fit_score": meta["fit_score"],
        "fit_rationale": meta["fit_rationale"],
        "flags": flags,
        "secs": meta["total_s"],
        "files": files,
        "docs": [
            {"title": "Cover letter", "text": _read("cover_letter.md")},
            {"title": "Resume", "text": _read("resume.md")},
            {"title": "Job description", "text": _read("job.md")},
        ],
    }


def resolve_adhoc_dir(prep_id: str) -> Path | None:
    """Safe resolve under output/adhoc — rejects path traversal."""
    if not prep_id or "/" in prep_id or "\\" in prep_id or prep_id.startswith("."):
        return None
    if not re.fullmatch(r"[A-Za-z0-9._-]{8,160}", prep_id):
        return None
    d = (ADHOC_ROOT / prep_id).resolve()
    try:
        d.relative_to(ADHOC_ROOT.resolve())
    except ValueError:
        return None
    return d if d.is_dir() else None


__all__ = [
    "DOWNLOADABLE",
    "EndpointDown",
    "ValidationError",
    "prepare_documents",
    "resolve_adhoc_dir",
]
