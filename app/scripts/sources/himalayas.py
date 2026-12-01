"""Himalayas public jobs API (no key; remote jobs with structured pay and country restrictions).

Config: {queries: [...]}. One search request per query (most recent ~20). Terms: modest request
volume and link back to the posting (each job's applicationLink).  https://himalayas.app/api
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import api_pay, html_to_text, http_get

API = "https://himalayas.app/jobs/api/search"


def _location(restrictions: list[str]) -> str:
    return f"Remote ({', '.join(restrictions[:3])})" if restrictions else "Remote (Anywhere)"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    seen: set[str] = set()
    jobs: list[dict] = []
    for q in cfg.get("queries") or []:
        for j in http_get(API, params={"q": q, "sort": "recent"}).json().get("jobs", []):
            url = j.get("applicationLink") or j.get("guid")
            if not url or url in seen:
                continue
            seen.add(url)
            jd = html_to_text(j.get("description"))
            posted = j.get("pubDate")  # epoch seconds
            jobs.append({
                "source": "himalayas", "primary_key": f"himalayas:{j.get('guid') or url}", "url": url,
                "company": j.get("companyName"), "title": j.get("title"),
                "location": _location(j.get("locationRestrictions") or []),
                "jd_text": jd or None,
                "posted_at": datetime.fromtimestamp(posted, timezone.utc).isoformat() if posted else None,
                **api_pay(j.get("minSalary"), j.get("maxSalary"), j.get("currency"), j.get("salaryPeriod"), jd),
            })
    return jobs
