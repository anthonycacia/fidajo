"""We Work Remotely public RSS feeds (no key; remote jobs, HTML descriptions).

Config: {categories: [...]} — category slug (e.g. remote-programming-jobs) or a full
.rss URL. Defaults to programming + devops. Dedupes across feeds on the job link.
Terms: attribute links back to WWR.  https://weworkremotely.com/remote-job-rss-feed
"""
from __future__ import annotations

import logging

from . import html_to_text, pay_fields
from .rssutil import fetch_rss, split_company_colon_title, strip_flag_emoji

log = logging.getLogger("jobhunt.sources.weworkremotely")

BASE = "https://weworkremotely.com/categories"
# Broad tech defaults; override via preferences if you want product/design/etc.
_DEFAULT_CATEGORIES = (
    "remote-programming-jobs",
    "remote-devops-sysadmin-jobs",
)


def _feed_url(entry: str) -> str:
    entry = (entry or "").strip()
    if entry.startswith("http://") or entry.startswith("https://"):
        return entry
    slug = entry.removesuffix(".rss").strip("/")
    return f"{BASE}/{slug}.rss"


def _location(item: dict) -> str:
    # Prefer <country> (employer constraint) over vague <region> ("Anywhere in the World").
    country = strip_flag_emoji(item.get("country") or "")
    if country:
        return f"Remote ({country[:100]})"
    region = (item.get("region") or "").strip()
    return f"Remote ({region})" if region else "Remote"


def fetch(cfg: dict, secrets: dict) -> list[dict]:
    seen: set[str] = set()
    jobs: list[dict] = []
    for entry in cfg.get("categories") or list(_DEFAULT_CATEGORIES):
        url = _feed_url(entry)
        try:
            items = fetch_rss(url)
        except Exception as e:  # one category must not sink the others
            log.warning("weworkremotely feed %r failed: %s", entry, e)
            continue
        for item in items:
            link = (item.get("link") or item.get("guid") or "").strip()
            if not link or link in seen:
                continue
            seen.add(link)
            company, title = split_company_colon_title(item.get("title") or "")
            if not title:
                continue
            jd = html_to_text(item.get("description"))
            jobs.append({
                "source": "weworkremotely",
                "primary_key": f"wwr:{link}",
                "url": link,
                "company": company or None,
                "title": title,
                "location": _location(item),
                "jd_text": jd or None,
                "posted_at": item.get("pubDate") or None,
                **pay_fields(jd),
            })
    return jobs
