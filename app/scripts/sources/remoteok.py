"""RemoteOK public API. First array element is a legal notice, not a job."""
from __future__ import annotations

from . import api_pay, html_to_text, http_get

API = "https://remoteok.com/api"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    jobs = []
    for j in http_get(API).json()[1:]:
        if not j.get("id") or not j.get("position"):
            continue
        jd = html_to_text(j.get("description"))
        pay = api_pay(j.get("salary_min"), j.get("salary_max"), "USD", None, jd)  # RemoteOK quotes USD/yr
        jobs.append({
            "source": "remoteok",
            "primary_key": f"remoteok:{j['id']}",
            "url": j.get("url") or f"https://remoteok.com/remote-jobs/{j['id']}",
            "company": j.get("company"),
            "title": j.get("position"),
            "location": f"Remote ({j.get('location') or 'Anywhere'})",
            "jd_text": jd or None,
            "posted_at": j.get("date"),
            **pay,
        })
    return jobs
