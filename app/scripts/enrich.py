#!/usr/bin/env python3
"""Employer intel: a short encyclopedia blurb per company, looked up politely and cached.

It feeds the values analysis (ethics.py) and the "About the employer" panel. One Wikipedia API
request per company (all candidate page titles batched), serial with a delay, maxlag/Retry-After
honoured, and a run stops after 3 consecutive failures. Every outcome, including "no page", is
cached in company_intel and refreshed only when stale (TTL_DAYS). Precision beats recall: a page
counts only if its short description names an organisation and its title is the company's own name,
so homonyms (fruit, films, people, a same-named retailer) are rejected. Nothing else is fetched:
no company sites, no page scraping.

Text from the network is untrusted: it is cleaned and length-capped here, stored with
parameterised SQL and escaped by the UI; the page link is rebuilt from the returned title under a
fixed prefix rather than taken from the response.

Wikimedia User-Agent policy: identify the bot + an operator contact. Spoofing a browser UA is
discouraged and often rate-limited harder than an honest bot string.

Usage: .venv/bin/python scripts/enrich.py [--limit 40]
"""
from __future__ import annotations

import argparse
import logging
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from store import Store, norm, now_iso  # noqa: E402
from textutil import clean_line  # noqa: E402

log = logging.getLogger("jobhunt.enrich")

API = "https://en.wikipedia.org/w/api.php"
PAGE = "https://en.wikipedia.org/wiki/"
DELAY_S = 1.8  # gentle spacing; Wikimedia asks API clients to be serial
MAX_FAILURES = 3  # consecutive failures before a run gives up
MAX_GET_ATTEMPTS = 4  # retries across maxlag / 429 / 503
TTL_DAYS = {"ok": 90, "none": 30, "error": 3}  # "error" is short so one bad name can't starve the queue
EXTRACT_CHARS = 700
# A page is the employer only if Wikipedia's short description names an organisation type.
ORG = re.compile(
    r"\b(company|corporation|conglomerate|non-?profit|organi[sz]ation|agency|university|college|institute|"
    r"foundation|firm|manufacturer|retailer|bank|cooperative|start-?up|laborator(?:y|ies)|hospital|authority|"
    r"charity|publisher|studio|brand|association|consultancy|insurer|airline|utility|department|ministry|"
    r"contractor|supplier|provider|operator|maker|vendor|lender|enterprise)\b",
    re.I)
_SUFFIX = re.compile(r"[,\s]+(inc|llc|ltd|limited|corp|corporation|co|gmbh|plc|pbc)\.?$", re.I)
# Words that may differ between a company's name and its article title without changing who it is.
_GENERIC = {"the", "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "company", "co",
            "gmbh", "plc", "pbc", "united", "states"}
_TITLE_FORBIDDEN = re.compile(r"[#<>\[\]|{}]")  # characters MediaWiki rejects in page titles
_PLACEHOLDERS = {"unknown", "confidential", "stealth", "stealth startup", "various"}


def candidates(company: str) -> list[str]:
    """Page titles to try, in preference order (bare name first, then usual company-page forms)."""
    base = _SUFFIX.sub("", _TITLE_FORBIDDEN.sub(" ", company)).strip()
    return [base, f"{base} Inc.", f"{base}, Inc.", f"{base} (company)", f"{base} Corporation"]


def same_entity(company: str, title: str) -> bool:
    """True when a page title is the company's own name (ignoring legal suffixes, '(company)', 'United States').

    Guards against redirects to a longer or different name: 'Arcadia (company)' -> 'Arcadia Group' (a British
    retailer, not the energy-software firm) and 'Office of Inspector General' -> the generic 'Inspector general'.
    """
    def core(s: str) -> list[str]:
        return [w for w in norm(re.sub(r"\(.*?\)", " ", s)).split() if w not in _GENERIC]
    return bool(core(company)) and core(company) == core(title)


def wiki_user_agent(contact: str | None = None) -> str:
    """Honest bot UA — Wikimedia prefers identity + contact over a spoofed browser string."""
    # Strip controls so a bad preferences value cannot inject User-Agent newlines.
    who = re.sub(r"[\x00-\x1f\x7f]+", "", (contact or "").strip())[:120] or "operator-contact-unset"
    return f"FidajoEmployerIntel/1.1 ({who}) Python/{sys.version_info.major}.{sys.version_info.minor}"


def make_session(contact: str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": wiki_user_agent(contact),
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip",
    })
    return s


def _backoff_seconds(attempt: int, retry_after: str) -> int:
    """Prefer Retry-After; otherwise grow gently (5s, 15s, 45s…) capped at 120s."""
    if retry_after.isdigit():
        return min(int(retry_after), 120)
    return min(5 * (3 ** attempt), 120)


def _get(session, params: dict, sleep=time.sleep) -> dict:
    """One API call; backs off when the servers ask (maxlag / 429 / 503)."""
    for attempt in range(MAX_GET_ATTEMPTS):
        r = session.get(API, params=params, timeout=(5, 25))
        body = r.json() if r.status_code == 200 else {}
        busy = r.status_code in (429, 503) or (body.get("error") or {}).get("code") == "maxlag"
        if not busy:
            r.raise_for_status()
            if "error" in body:
                raise RuntimeError(f"API error: {body['error'].get('code')}")
            return body
        if attempt + 1 >= MAX_GET_ATTEMPTS:
            break
        wait = _backoff_seconds(attempt, r.headers.get("Retry-After", ""))
        log.info("Wikipedia busy (%s) — waiting %ss then retrying", r.status_code or "maxlag", wait)
        sleep(wait)
    raise RuntimeError("Wikipedia asked us to back off")


def lookup(session, company: str, sleep=time.sleep) -> dict:
    """{status: ok, title, description, extract, url} for the employer's page, else {status: none}."""
    titles = candidates(company)
    q = _get(session, {
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1, "maxlag": 5,
        "titles": "|".join(titles), "prop": "extracts|description",
        "exintro": 1, "explaintext": 1, "exchars": EXTRACT_CHARS, "exlimit": "max",
    }, sleep).get("query", {})
    hop = {m["from"]: m["to"] for key in ("normalized", "redirects") for m in q.get(key, [])}
    pages = {p["title"]: p for p in q.get("pages", []) if not p.get("missing") and not p.get("invalid")}
    for t in titles:
        for _ in range(5):  # follow normalisation + redirect chains, bounded
            t = hop.get(t, t)
        page = pages.get(t)
        if (page and page.get("extract") and ORG.search(page.get("description") or "")
                and same_entity(company, page["title"])):
            return {
                "status": "ok",
                "title": clean_line(page["title"])[:120],
                "description": clean_line(page["description"])[:160],
                "extract": clean_line(page["extract"])[:EXTRACT_CHARS],
                "url": PAGE + quote(page["title"].replace(" ", "_"), safe="_(),.'-"),
            }
    return {"status": "none"}


def due(db: sqlite3.Connection, now: datetime | None = None) -> list[tuple[str, str]]:
    """(company_key, name) still worth looking up, most useful first: tailored/queued jobs, then newest."""
    now = now or datetime.now()
    fresh = {r["company_key"] for r in db.execute("SELECT company_key, status, fetched_at FROM company_intel")
             if now - datetime.fromisoformat(r["fetched_at"]) < timedelta(days=TTL_DAYS.get(r["status"], 0))}
    best: dict[str, tuple] = {}
    for r in db.execute("SELECT company, status, first_seen FROM jobs"):
        name = clean_line(r["company"]) or ""
        key = norm(name)
        if len(key) < 3 or key in _PLACEHOLDERS or key in fresh:
            continue
        rank = 0 if r["status"] == "done" else 1 if r["status"] == "queued" else 2
        old = best.get(key)
        best[key] = (min(rank, old[0]) if old else rank, max(r["first_seen"] or "", old[1] if old else ""), key, old[3] if old else name)
    # Stable two-pass sort: newest first, then by usefulness.
    ordered = sorted(sorted(best.values(), key=lambda t: t[1], reverse=True), key=lambda t: t[0])
    return [(t[2], t[3]) for t in ordered]


def save(db: sqlite3.Connection, key: str, res: dict) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO company_intel (company_key, status, title, description, extract, url, fetched_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (key, res["status"], res.get("title"), res.get("description"), res.get("extract"), res.get("url"), now_iso()))


def run(db: sqlite3.Connection, limit: int = 40, *, session=None, contact: str | None = None,
        sleep=time.sleep) -> dict:
    """Look up to `limit` companies. Returns counts {looked_up, found, failed}."""
    session = session or make_session(contact)
    stats = {"looked_up": 0, "found": 0, "failed": 0}
    streak = 0
    for i, (key, name) in enumerate(due(db)[:limit]):
        if i:
            sleep(DELAY_S)
        try:
            res = lookup(session, name, sleep)
            streak = 0
        except Exception as e:  # network or API trouble
            log.warning("intel lookup failed for %r: %s", name, e)
            res, streak = {"status": "error"}, streak + 1
            stats["failed"] += 1
        save(db, key, res)
        stats["looked_up"] += 1
        stats["found"] += res["status"] == "ok"
        if streak >= MAX_FAILURES:
            log.warning("stopping after %d consecutive failures", streak)
            break
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=40, help="max companies to look up this run")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    prefs = yaml.safe_load((ROOT / "profile" / "preferences.yaml").read_text())
    contact = (prefs.get("enrich") or {}).get("contact")
    if not (contact or "").strip():
        log.warning("enrich.contact is empty in preferences.yaml — set an email or URL for Wikimedia etiquette")
    stats = run(Store(str(ROOT / "state" / "jobs.db")).db, args.limit, contact=contact)
    print(stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
