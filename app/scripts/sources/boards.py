"""Company career boards with public JSON: Greenhouse, Lever, Ashby.

Config: {greenhouse: {token: "Display Name"}, lever: {...}, ashby: {...}} (a plain list of tokens also works).
Each board fails independently (a renamed/removed board is logged, not fatal).
"""
from __future__ import annotations

import logging

from . import api_pay, html_to_text, http_get, pay_fields

log = logging.getLogger("jobhunt.sources.boards")
_LEVER_PERIODS = {"per-year-salary": "yearly", "per-month-salary": "monthly", "per-week-salary": "weekly",
                  "per-hour-wage": "hourly"}


def _greenhouse(token: str, display: str) -> list[dict]:
    data = http_get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"}).json()
    company = display
    out = []
    for j in data.get("jobs", []):
        jd = html_to_text(j.get("content"))
        out.append({
            "source": "greenhouse", "primary_key": f"gh:{token}:{j['id']}",
            "url": j.get("absolute_url"), "company": company, "title": j.get("title"),
            "location": (j.get("location") or {}).get("name") or "",
            "jd_text": jd or None, "posted_at": j.get("updated_at"), **pay_fields(jd),
        })
    return out


def _lever(company: str, display: str) -> list[dict]:
    data = http_get(f"https://api.lever.co/v0/postings/{company}", params={"mode": "json"}).json()
    out = []
    for j in data:
        parts = [j.get("descriptionPlain") or ""]
        for lst in j.get("lists") or []:
            parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content'))}")
        parts.append(j.get("additionalPlain") or "")
        jd = "\n\n".join(p for p in parts if p).strip()
        rng = j.get("salaryRange") or {}
        period = _LEVER_PERIODS.get(rng.get("interval") or "per-year-salary")
        pay = api_pay(rng.get("min"), rng.get("max"), rng.get("currency"), period, jd)
        cats = j.get("categories") or {}
        loc = cats.get("location") or ""
        if (j.get("workplaceType") or "") == "remote" and "remote" not in loc.lower():
            loc = f"Remote ({loc})" if loc else "Remote"
        out.append({
            "source": "lever", "primary_key": f"lever:{company}:{j['id']}",
            "url": j.get("hostedUrl"), "company": display, "title": j.get("text"), "location": loc,
            "jd_text": jd or None, "posted_at": None, **pay,
        })
    return out


def _ashby(board: str, display: str) -> list[dict]:
    data = http_get(f"https://api.ashbyhq.com/posting-api/job-board/{board}",
                    params={"includeCompensation": "true"}).json()
    out = []
    for j in data.get("jobs", []):
        if not j.get("isListed", True):
            continue
        jd = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml"))
        pay = pay_fields((j.get("compensation") or {}).get("compensationTierSummary"), jd)
        loc = j.get("location") or ""
        if j.get("isRemote") and "remote" not in loc.lower():
            loc = f"Remote ({loc})" if loc else "Remote"
        out.append({
            "source": "ashby", "primary_key": f"ashby:{board}:{j.get('id')}",
            "url": j.get("jobUrl"), "company": display, "title": j.get("title"), "location": loc,
            "jd_text": jd or None, "posted_at": j.get("publishedAt"), **pay,
        })
    return out


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    jobs = []
    for kind, fn in (("greenhouse", _greenhouse), ("lever", _lever), ("ashby", _ashby)):
        boards = cfg.get(kind) or {}
        if isinstance(boards, list):
            boards = {b: b for b in boards}
        for token, display in boards.items():
            try:
                jobs += fn(token, display or token)
            except Exception as e:  # one board must not sink the others
                log.warning("%s board %r failed: %s", kind, token, e)
    return jobs
