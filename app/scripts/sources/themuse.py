"""The Muse public API (no key; US-centric company jobs, no pay data, so pay is parsed from the JD).

Config: {categories: [...], locations: [...], pages: N, max_age_days: N}. One request per
(category, location, page); the Muse lists old postings, so stale ones are dropped here.
https://www.themuse.com/developers/api/v2
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import html_to_text, http_get, pay_fields

API = "https://www.themuse.com/api/public/jobs"
REMOTE = "Flexible / Remote"


def _location(names: list[str]) -> str:
    """'Remote' when flagged remote-friendly, else the listed cities (keeps classify_location accurate)."""
    if REMOTE in names or not names:
        return "Remote"
    return "; ".join(names[:3])


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=cfg.get("max_age_days", 30))
    seen: set[str] = set()
    jobs: list[dict] = []
    for cat in cfg.get("categories") or [None]:
        for loc in cfg.get("locations") or [REMOTE]:
            for page in range(cfg.get("pages", 2)):
                params = {"page": page, **({"category": cat} if cat else {}), "location": loc}
                data = http_get(API, params=params).json()
                for j in data.get("results", []):
                    jid = str(j.get("id"))
                    posted = j.get("publication_date") or ""
                    if jid in seen or (posted and datetime.fromisoformat(posted.replace("Z", "+00:00")) < cutoff):
                        continue
                    seen.add(jid)
                    jd = html_to_text(j.get("contents"))
                    jobs.append({
                        "source": "themuse", "primary_key": f"muse:{jid}",
                        "url": (j.get("refs") or {}).get("landing_page"),
                        "company": (j.get("company") or {}).get("name"), "title": j.get("name"),
                        "location": _location([x.get("name", "") for x in j.get("locations") or []]),
                        "jd_text": jd or None, "posted_at": posted or None, **pay_fields(jd),
                    })
                if page + 1 >= data.get("page_count", 0):
                    break
    return jobs
