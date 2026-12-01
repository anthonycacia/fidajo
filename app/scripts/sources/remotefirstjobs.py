"""Remote First Jobs public RSS feeds (no key; remote jobs by skill/category slug).

Config: {feeds: [...]} — slug under /rss/jobs/<slug>.rss (e.g. software-development,
devops, python) or a full .rss URL. Dedupes across feeds on the job link.
Terms: credit RFJ and link back; do not resubmit to other aggregators.
https://remotefirstjobs.com/rss
"""
from __future__ import annotations

import logging

from . import html_to_text, pay_fields
from .rssutil import fetch_rss, split_title_at_company

log = logging.getLogger("jobhunt.sources.remotefirstjobs")

BASE = "https://remotefirstjobs.com/rss/jobs"
_DEFAULT_FEEDS = (
    "software-development",
    "devops",
    "cybersecurity",
)


def _feed_url(entry: str) -> str:
    entry = (entry or "").strip()
    if entry.startswith("http://") or entry.startswith("https://"):
        return entry
    slug = entry.removesuffix(".rss").strip("/")
    return f"{BASE}/{slug}.rss"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    seen: set[str] = set()
    jobs: list[dict] = []
    for entry in cfg.get("feeds") or list(_DEFAULT_FEEDS):
        url = _feed_url(entry)
        try:
            items = fetch_rss(url)
        except Exception as e:
            log.warning("remotefirstjobs feed %r failed: %s", entry, e)
            continue
        for item in items:
            link = (item.get("link") or "").strip()
            if not link or link in seen:
                continue
            seen.add(link)
            company, title = split_title_at_company(item.get("title") or "")
            if not title:
                continue
            jd = html_to_text(item.get("description"))
            # guid is often a short slug; prefer the absolute link for stable keys
            key = item.get("guid") or link
            jobs.append({
                "source": "remotefirstjobs",
                "primary_key": f"rfj:{key}",
                "url": link,
                "company": company or None,
                "title": title,
                "location": "Remote",
                "jd_text": jd or None,
                "posted_at": item.get("pubDate") or None,
                **pay_fields(jd),
            })
    return jobs
