"""Remotive public API (remote jobs). Terms: low request volume, link back to the posting."""
from __future__ import annotations

from . import html_to_text, http_get, pay_fields

API = "https://remotive.com/api/remote-jobs"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    jobs = []
    for cat in cfg.get("categories") or [None]:
        data = http_get(API, params={"category": cat} if cat else None).json()
        for j in data.get("jobs", []):
            jd = html_to_text(j.get("description"))
            jobs.append({
                "source": "remotive",
                "primary_key": f"remotive:{j['id']}",
                "url": j.get("url"),
                "company": j.get("company_name"),
                "title": j.get("title"),
                "location": f"Remote ({j.get('candidate_required_location') or 'Anywhere'})",
                "jd_text": jd or None,
                "posted_at": j.get("publication_date"),
                **pay_fields(j.get("salary"), jd),
            })
    return jobs
