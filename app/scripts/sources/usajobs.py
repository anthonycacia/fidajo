"""USAJOBS Search API (federal public-service jobs). OPTIONAL: active only when a free key is provided
(https://developer.usajobs.gov/apirequest/) as USAJOBS_API_KEY and USAJOBS_EMAIL, either in
secrets.env or as real environment variables. Without them this source is skipped silently.
"""
from __future__ import annotations

import logging

from . import http_get

log = logging.getLogger("jobhunt.sources.usajobs")
API = "https://data.usajobs.gov/api/search"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    key, email = secrets.get("USAJOBS_API_KEY"), secrets.get("USAJOBS_EMAIL")
    if not key or not email:
        log.info("usajobs: no USAJOBS_API_KEY/USAJOBS_EMAIL provided; skipping (optional source)")
        return []
    headers = {"Host": "data.usajobs.gov", "User-Agent": email, "Authorization-Key": key}
    seen, jobs = set(), []
    for kw in cfg.get("keywords") or [""]:
        for loc in cfg.get("locations") or [""]:
            params = {"Keyword": kw, "ResultsPerPage": 100, "DatePosted": cfg.get("date_posted_days", 7)}
            if loc.lower() == "remote":
                params["RemoteIndicator"] = "True"
            elif loc:
                params.update({"LocationName": loc, "Radius": cfg.get("radius_miles", 35)})
            items = http_get(API, params=params, headers=headers).json() \
                .get("SearchResult", {}).get("SearchResultItems", [])
            for it in items:
                d = it.get("MatchedObjectDescriptor", {})
                pid = it.get("MatchedObjectId")
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                pay = (d.get("PositionRemuneration") or [{}])[0]
                annual = pay.get("RateIntervalCode") in ("PA", "Per Year")
                details = (d.get("UserArea") or {}).get("Details") or {}
                duties = details.get("MajorDuties") or []
                jd = "\n\n".join(filter(None, [
                    details.get("JobSummary"), "Duties:\n" + "\n".join(f"- {x}" for x in duties) if duties else "",
                    "Qualifications:\n" + (d.get("QualificationSummary") or ""),
                    f"Agency: {d.get('DepartmentName', '')} / {d.get('OrganizationName', '')}",
                ]))
                jobs.append({
                    "source": "usajobs", "primary_key": f"usajobs:{pid}",
                    "url": d.get("PositionURI"), "company": d.get("OrganizationName") or d.get("DepartmentName"),
                    "title": d.get("PositionTitle"), "location": d.get("PositionLocationDisplay") or "",
                    "jd_text": jd or None, "posted_at": d.get("PublicationStartDate"),
                    "salary_min": float(pay["MinimumRange"]) if annual and pay.get("MinimumRange") else None,
                    "salary_max": float(pay["MaximumRange"]) if annual and pay.get("MaximumRange") else None,
                    "salary_currency": "USD",
                })
    return jobs
