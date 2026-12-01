"""Jobicy public API (no key; remote jobs, often with structured pay in several currencies).

Config: {tags: [...], count: N}. Terms: fetch sparingly (the feed updates hourly) and link back,
which we do via each job's own url.  https://jobicy.com/jobs-rss-feed
"""
from __future__ import annotations

from . import api_pay, html_to_text, http_get

API = "https://jobicy.com/api/v2/remote-jobs"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    seen: set[int] = set()
    jobs: list[dict] = []
    for tag in cfg.get("tags") or [None]:
        params = {"count": cfg.get("count", 50), **({"tag": tag} if tag else {})}
        for j in http_get(API, params=params).json().get("jobs", []):
            if j["id"] in seen:
                continue
            seen.add(j["id"])
            jd = html_to_text(j.get("jobDescription"))
            jobs.append({
                "source": "jobicy", "primary_key": f"jobicy:{j['id']}", "url": j.get("url"),
                "company": j.get("companyName"), "title": j.get("jobTitle"),
                "location": f"Remote ({j.get('jobGeo') or 'Anywhere'})",
                "jd_text": jd or None, "posted_at": j.get("pubDate"),
                **api_pay(j.get("salaryMin"), j.get("salaryMax"), j.get("salaryCurrency"),
                          j.get("salaryPeriod"), jd),
            })
    return jobs
