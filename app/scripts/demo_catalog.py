"""Demo catalog builder — reads the pipeline jobs.db.

Used by /site/api/jobs (live) and scripts/refresh_demo_jobs.py (optional offline snapshot).
"""
from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from ethics import analyze
from money import parse_pay, to_usd
from report import work_mode
from store import load_intel, norm
from textutil import clean_line
from trust import score_posting

ROOT = Path(__file__).resolve().parents[1]

_SKIP_TITLE = re.compile(
    r"can.?t find what|don.?t see what|talent pool|general application|open application",
    re.I,
)

# Domain keywords for tagging jobs; the demo client mirrors these for the Interest meter.
# Order matters little; a job can carry up to 4 tags.
# Title/company phrases (strong). Bare words like "education" / "compliance" are omitted —
# they appear in degree requirements and security boilerplate and mis-tag half the catalog.
DOMAIN_TITLE: list[tuple[str, tuple[str, ...]]] = [
    ("education", ("teacher", "edtech", "curriculum", "instructional designer", "school district",
                   "higher education", "k-12", "k12", "department of education", "university professor",
                   "learning design", "d2l")),
    ("data", ("data analyst", "data engineer", "analytics", "machine learning", "ml engineer",
              "business intelligence", "data scientist")),
    ("design", ("product designer", "ux ", "ui ", "design system", "research ops", "user research")),
    ("ops", ("operations", "program manager", "project manager", "implementation",
             "customer success", "enablement")),
    ("software", ("software engineer", "software developer", "platform engineer", "devops", "sre",
                  "backend", "frontend", "full stack", "full-stack", "systems engineer",
                  "distributed systems", "site reliability", "application engineer",
                  "it specialist", "solutions architect")),
    ("policy", ("public policy", "legal counsel", "regulatory affairs", "policy analyst", "advocacy")),
    ("health", ("healthcare", "health care", "hospital", "patient care", "clinical trial",
                "medical device", "electronic health", "elation health", "solventum")),
    ("public", ("government", "civic", "public sector", "federal", "fema", "nonprofit",
                "public benefit", "nava", "oddball", "code for america", "municipal")),
    ("security", ("security analyst", "cyber", "threat", "vulnerability", "malware",
                  "information security", "security engineer", "soc ", "zero trust")),
    ("climate", ("solar", "energy storage", "grid", "battery", "climate", "clean energy",
                 "geothermal", "sustainability", "watershed", "renewable")),
    ("product", ("product manager", "product management", "product owner", "roadmap")),
    ("support", ("customer support", "customer service", "help desk", "service desk",
                 "technical support", "support specialist")),
    ("sales", ("account executive", "business development", "solutions engineer",
               "growth manager", "sales engineer", "sales manager")),
    ("marketing", ("marketing", "copywriter", "content strategist", "content marketing",
                   "brand manager", "communications manager")),
    ("finance", ("accountant", "accounting", "fintech", "financial analyst", "payments",
                 "treasury", "audit")),
    ("people", ("recruiter", "talent acquisition", "human resources", "people operations",
                "hr business partner")),
    ("science", ("scientist", "biotech", "laboratory", "genomic", "biolog", "chemist")),
    ("hardware", ("hardware", "mechanical engineer", "electrical engineer", "manufacturing",
                  "firmware", "robotics", "power systems", "embedded")),
    ("media", ("journalist", "editor", "video producer", "podcast", "game design",
               "creative director")),
    ("consumer", ("retail", "e-commerce", "ecommerce", "shopify", "hospitality")),
]

# Body-only phrases must be specific — degree-requirement "education" and HIPAA-in-passing are out.
DOMAIN_BODY: list[tuple[str, tuple[str, ...]]] = [
    ("education", ("instructional design", "learning design", "edtech", "curriculum develop",
                   "k-12", "higher education")),
    ("health", ("hipaa compliance", "ehr ", "electronic health record", "clinical workflow",
                "patient portal", "medical device", "healthcare software", "health system")),
    ("climate", ("renewable energy", "energy storage", "clean energy", "climate tech")),
    ("security", ("information security", "security engineer", "threat detection", "vulnerability management")),
    ("public", ("public sector", "civic tech", "government contractor")),
    ("science", ("clinical trial", "biotech", "laboratory")),
]

def classify_domains(company: str, title: str, jd: str, location: str) -> list[str]:
    """Tag a posting with up to 4 domains; title/company matches outrank specific body matches."""
    head = f"{company} {title}".lower()
    body = f"{jd} {location}".lower()
    by_title = [n for n, words in DOMAIN_TITLE if any(w in head for w in words)]
    by_body = [n for n, words in DOMAIN_BODY
               if n not in by_title and any(w in body for w in words)]
    # At most two body-only tags so JD boilerplate cannot drown the title signal.
    return (by_title + by_body[:2])[:4]


def classify_mode(location: str | None) -> str:
    loc = (location or "").lower()
    if "remote" in loc:
        return "remote"
    if re.search(r"boston|somerville|maynard|cambridge|massachusetts|new york|philadelphia|northeast", loc):
        return "us-northeast"
    if re.search(r"san francisco|seattle|california|oregon|los angeles|portland|bay area", loc):
        return "us-west"
    if re.search(r"united states|, [a-z]{2}\b|remote \(us\)", loc):
        return "us-other"
    return "other"


_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
_STATE_CODES = set(_STATES.values())
_COUNTRIES = {"united states": "US", "united states of america": "US", "usa": "US", "us": "US",
              "u.s.": "US", "united kingdom": "GB", "uk": "GB", "sweden": "SE", "netherlands": "NL",
              "france": "FR", "germany": "DE", "canada": "CA", "india": "IN", "singapore": "SG",
              "israel": "IL"}
# Cities that appear without a state/country in the source data.
_KNOWN_CITIES = {"san francisco": "CA", "berkeley": "CA", "boston": "MA", "somerville": "MA",
                 "cambridge": "MA", "chicago": "IL", "houston": "TX", "seattle": "WA",
                 "new york": "NY", "austin": "TX", "los angeles": "CA", "denver": "CO"}
_FOREIGN_CITIES = {"bengaluru": "IN", "london": "GB", "gothenburg": "SE"}
# Labels that describe a region/policy, not a place a user could live near.
_VAGUE = re.compile(r"multiple locations|negotiable|all offices|anywhere|worldwide|europe|hybrid", re.I)

# Country-level tokens — not usable as city-name evidence for IL-vs-Illinois disambiguation.
_ISRAEL_META = frozenset({
    "israel", "israeli", "state of israel", "co il",
    "occupied palestinian", "west bank settlement", "settlement enterprise",
})


@lru_cache(maxsize=1)
def _israel_city_signals() -> frozenset[str]:
    """Normalized place names from bds-targets.json (cities only — not country meta)."""
    raw = json.loads((ROOT / "shared" / "bds-targets.json").read_text(encoding="utf-8"))
    out = set()
    for s in raw.get("israelSignals") or []:
        n = re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()
        if n and n not in _ISRAEL_META:
            out.add(n)
    return frozenset(out)


def _looks_israel(text: str) -> bool:
    """True when free-text location is an Israel HQ / city (BDS Avoid geo gate)."""
    hay = f" {re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()} "
    if " israel " in hay or " israeli " in hay:
        return True
    return any(f" {sig} " in hay for sig in _israel_city_signals())


def parse_location(location: str | None) -> dict:
    """Split a free-text location into {city, state, country, remote}.

    `city` is a display label ("Boston, MA") usable as a filter value; remote roles
    with no anchor city get "Remote". Unparseable/vague locations yield city=None.

    Note: ISO country code IL collides with Illinois — Israeli places are forced to
    country=IL and display suffix "Israel" so they never look like US Midwest rows.
    """
    raw = (location or "").strip()
    remote = bool(re.search(r"\bremote\b", raw, re.I))
    first = raw.split(";")[0]
    # "Remote (Somerville, MA)" -> anchor on the parenthesised place.
    inner = re.search(r"\(([^)]*)\)", first)
    text = (inner.group(1) if remote and inner else re.sub(r"\([^)]*\)", "", first)).strip()
    out = {"city": None, "state": None, "country": None, "remote": remote}
    if not text or re.fullmatch(r"remote", text, re.I) or _VAGUE.search(text):
        out["city"] = "Remote" if remote else None
        return out

    parts = [p.strip() for p in text.split(",") if p.strip()]
    city = parts[0]
    if city.lower() in _COUNTRIES:  # e.g. "United States", "France"
        out["country"] = _COUNTRIES[city.lower()]
        out["city"] = "Remote" if remote else None
        return out
    if city.lower() in _STATES:  # state-only, e.g. "California"
        out.update(state=_STATES[city.lower()], country="US", city=city)
        return out
    for p in parts[1:]:
        if p.upper() in _STATE_CODES:
            out["state"] = p.upper()
        elif p.lower() in _STATES:
            out["state"] = _STATES[p.lower()]
        elif p.lower() in _COUNTRIES:
            out["country"] = _COUNTRIES[p.lower()]
    out["state"] = out["state"] or _KNOWN_CITIES.get(city.lower())
    if out["state"]:
        out["country"] = "US"
    out["country"] = out["country"] or _FOREIGN_CITIES.get(city.lower())

    # IL = Illinois OR Israel. Prefer Israel when the place name is an Israel signal.
    if out.get("country") == "IL" or (out.get("state") == "IL" and _looks_israel(text)):
        out["state"] = None
        out["country"] = "IL"
    elif out.get("country") != "IL" and _looks_israel(text):
        out["country"] = "IL"
        out["state"] = None

    if out["country"] == "IL":
        suffix = "Israel"  # never ", IL" — that reads as Illinois in the city filter
    else:
        suffix = out["state"] or (out["country"] if out["country"] not in (None, "US") else "")
    out["city"] = f"{city}, {suffix}" if suffix else city
    return out


def resolve_salary(lo: float | None, hi: float | None, cur: str | None,
                   jd: str | None) -> tuple[int | None, int | None, str | None]:
    """Annual pay range (low, high, ISO currency) for a posting, or (None, None, None).

    A stored proper range (lo < hi, e.g. from an ATS API) wins. Older rows may hold a single
    value from a since-fixed parse, so otherwise re-parse the JD text. Sanity bounds are
    checked in USD-equivalent so foreign-currency pay is judged fairly.
    """
    sane = lambda v: v is not None and 20_000 <= to_usd(v, cur) <= 600_000  # noqa: E731
    if sane(lo) and sane(hi) and lo < hi:
        rng = (lo, hi, cur)
    else:
        rng = parse_pay(jd)
        if rng[0] is None and sane(lo) and sane(hi):
            rng = (lo, hi, cur)
    if rng[0] is None:
        return None, None, None
    return round(rng[0]), round(rng[1]), rng[2] or "USD"


def neat_blurb(jd: str | None, limit: int = 420) -> str:
    text = re.sub(r"\s+", " ", (jd or "").replace("\n", " ")).strip()
    if not text:
        return ""
    if len(text) <= limit:
        return text.rstrip(".") + "."
    return text[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def row_to_demo_job(r: sqlite3.Row | dict, *, dns_check: bool = False, intel: dict | None = None) -> dict | None:
    """Public-safe job dict. `intel` is store.load_intel(): employer blurbs keyed by norm(company)."""
    d = dict(r)
    title = d.get("title") or ""
    if _SKIP_TITLE.search(title):
        return None
    company = clean_line(d.get("company")) or ""
    title = clean_line(title) or ""
    jd = d.get("jd_text") or ""
    location = clean_line(d.get("location")) or "—"
    domains = classify_domains(company, title, jd, location)
    place = parse_location(location)
    pay_lo, pay_hi, pay_cur = resolve_salary(d.get("salary_min"), d.get("salary_max"),
                                             d.get("salary_currency"), jd)
    ck = norm(company)
    about = (intel or {}).get(ck)
    trust = score_posting(
        d.get("url"), jd, source=d.get("source"), company=company, dns_check=dns_check,
    )
    return {
        "id": f"j{d['id']}",
        "ck": ck,  # key into the catalog's employer-intel map
        "company": company,
        "title": title,
        "location": location,
        "city": place["city"],
        "state": place["state"],
        "country": place["country"],
        "remote": place["remote"],
        # Native-currency pay for display; *_usd (approximate FX) for filtering and the Pay axis.
        "salary_min": pay_lo,
        "salary_max": pay_hi,
        "salary_currency": pay_cur,
        "pay_usd_min": round(to_usd(pay_lo, pay_cur)) if pay_lo else None,
        "pay_usd_max": round(to_usd(pay_hi, pay_cur)) if pay_hi else None,
        "first_seen": (d.get("first_seen") or "")[:10] or None,  # date only; drives the demo's NEW badge
        "url": d.get("url"),
        "blurb": neat_blurb(jd),
        "domains": domains,
        "mode": classify_mode(location),  # region bucket used by the Place axis
        "work_mode": work_mode(location, jd),  # Remote | Hybrid | Remote or Hybrid | On-site | Unclear
        # Evidence per values dimension (ethics.py); the visitor's seek/avoid stance is applied in the browser.
        "values": analyze(company, title, jd, about["extract"] if about else "", location),
        # rule_score / fit_score are deliberately NOT published: they derive from the owner's private
        # resume and preferences, and the demo computes its own fit in the browser.
        "source": d.get("source"),
        "trust": trust,
    }


def probe_jobs() -> list[dict]:
    """Synthetic postings that trip the values analysis, so the demo can show reversible excludes
    (Values -> Avoid) even when the real cache has nothing to flag."""
    probes = [
        {"id": "probe-mil-1", "company": "Anduril Industries", "title": "Platform Product Manager",
         "location": "Hybrid — US", "url": None,
         "blurb": "Lead product for autonomous systems sold to defense customers. Coordinates roadmap across hardware and software squads.",
         "domains": ["software", "security"], "mode": "us-other", "source": "probe",
         "trust": score_posting(None, "defense weapons systems", company="Anduril Industries", dns_check=False)},
        {"id": "probe-fossil-1", "company": "NorthPeak Oilfield Services", "title": "Digital Transformation Lead",
         "location": "Houston, TX", "url": None,
         "blurb": "Modernize field operations software for oil and gas extraction. Heavy vendor travel to well sites.",
         "domains": ["software", "ops"], "mode": "us-other", "source": "probe",
         "trust": score_posting(None, "oil gas extraction", company="NorthPeak Oilfield Services", dns_check=False)},
        {"id": "probe-pred-1", "company": "QuickCash Payday Loans", "title": "Growth Product Manager",
         "location": "Remote", "url": "http://bit.ly/quickcash-hire",
         "blurb": "Ship features that increase payday-loan and title loan conversion. Wire transfer for equipment kit required. Contact via short link only.",
         "domains": ["software"], "mode": "remote", "source": "probe",
         "trust": score_posting("http://bit.ly/quickcash-hire",
                               "Wire transfer for equipment kit. Hire immediately no interview.",
                               company="QuickCash Payday Loans", dns_check=False)},
        {"id": "probe-bds-1", "company": "Teva Pharmaceutical Industries", "title": "Software Engineer",
         "location": "Tel Aviv, Israel", "url": None,
         "blurb": "Build internal tools for a global generics manufacturer.",
         "domains": ["software"], "mode": "other", "source": "probe",
         "trust": score_posting(None, "software engineer tel aviv", company="Teva Pharmaceutical Industries", dns_check=False)},
    ]
    for p in probes:  # keep the derived fields consistent with real rows
        p.update(parse_location(p["location"]))
        p.update(ck=norm(p["company"]), work_mode=work_mode(p["location"], p["blurb"]),
                 values=analyze(p["company"], p["title"], p["blurb"], "", p.get("location") or ""),
                 salary_min=None, salary_max=None, salary_currency=None, pay_usd_min=None, pay_usd_max=None,
                 first_seen=None)
    return probes


def build_from_db(db_path: Path | None = None, *, limit: int = 150, dns_check: bool = False) -> dict:
    """Return {generated, source, count, jobs, intel} from the pipeline jobs.db.

    `intel` maps each job's `ck` to its employer blurb (once per company, not once per posting).
    """
    from community import summaries as report_summaries  # local import: keep demo_catalog importable without side paths

    db_path = db_path or (ROOT / "state" / "jobs.db")
    jobs: list[dict] = []
    intel: dict[str, dict] = {}
    reports = report_summaries()
    if db_path.exists():
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        intel = load_intel(con)
        # Prefer recent postings; retention prune removes older rows from the DB itself.
        rows = con.execute(
            """
            SELECT id, company, title, location, url, source, jd_text,
                   salary_min, salary_max, salary_currency, first_seen
            FROM jobs
            WHERE length(coalesce(jd_text,'')) > 180
              AND coalesce(user_status, '') != 'not_interested'
              AND coalesce(skip_reason, '') NOT LIKE 'community:%'
              AND lower(coalesce(title,'')) NOT LIKE '%talent pool%'
              AND first_seen >= datetime('now', '-45 days')
            ORDER BY
              CASE status WHEN 'done' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
              first_seen DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        for r in rows:
            item = row_to_demo_job(r, dns_check=dns_check, intel=intel)
            if item:
                a, b = reports.get(item["id"]), reports.get(str(r["id"]))
                merged = {
                    "total": (a or {}).get("total", 0) + (b or {}).get("total", 0),
                    "by_reason": {}, "areas": [],
                    "mail_count": (a or {}).get("mail_count", 0) + (b or {}).get("mail_count", 0),
                    "mail_trust": max(-15, min(12,
                        (a or {}).get("mail_trust", 0) + (b or {}).get("mail_trust", 0))),
                }
                seen = []
                for src in (a, b):
                    if not src:
                        continue
                    for k, n in src.get("by_reason", {}).items():
                        merged["by_reason"][k] = merged["by_reason"].get(k, 0) + n
                    for area in src.get("areas") or []:
                        if area and area not in seen:
                            seen.append(area)
                merged["areas"] = seen[:5]
                item["report_count"] = merged["total"]
                item["reports"] = merged if merged["total"] or merged["mail_count"] else None
                jobs.append(item)
        con.close()
    jobs.extend(probe_jobs())
    for p in jobs:
        if "report_count" not in p:
            s = reports.get(p["id"])
            p["report_count"] = (s or {}).get("total", 0)
            p["reports"] = s
    domain_pressure, company_pressure = market_pressure(jobs)
    return {
        "generated": "live",
        "source": "state/jobs.db",
        "count": len(jobs),
        "jobs": jobs,
        "intel": {j["ck"]: intel[j["ck"]] for j in jobs if j["ck"] in intel},
        "marketPressure": domain_pressure,
        "companyPressure": company_pressure,
    }


# Process-local + on-disk catalog cache — rebuild is ~5s for 800 rows; hits should be ms.
_CATALOG_CACHE: dict = {"key": None, "payload": None}
_DISK_CACHE = Path.home() / ".config" / "job-hunt" / "catalog_cache.json"


def _catalog_cache_key(db_path: Path, limit: int, dns_check: bool) -> tuple:
    cfg = Path.home() / ".config" / "job-hunt"
    parts = [str(db_path.resolve()), limit, bool(dns_check)]
    for p in (db_path, cfg / "reports.jsonl", cfg / "sim_activity.jsonl", cfg / "activity.jsonl"):
        try:
            st = p.stat()
            parts.append(st.st_mtime_ns)
            parts.append(st.st_size)
        except OSError:
            parts.append(0)
            parts.append(0)
    return tuple(parts)


def _load_disk_catalog(key: tuple) -> dict | None:
    try:
        raw = json.loads(_DISK_CACHE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(raw, dict) or raw.get("key") != list(key):
        return None
    payload = raw.get("payload")
    return payload if isinstance(payload, dict) and "jobs" in payload else None


def _save_disk_catalog(key: tuple, payload: dict) -> None:
    try:
        _DISK_CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _DISK_CACHE.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"key": list(key), "payload": payload}, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        tmp.replace(_DISK_CACHE)
        _DISK_CACHE.chmod(0o600)
    except OSError:
        pass


def build_from_db_cached(db_path: Path | None = None, *, limit: int = 150, dns_check: bool = False) -> dict:
    """Same as build_from_db, but reuse memory/disk payload when inputs are unchanged."""
    db_path = db_path or (ROOT / "state" / "jobs.db")
    key = _catalog_cache_key(db_path, limit, dns_check)
    if _CATALOG_CACHE["key"] == key and _CATALOG_CACHE["payload"] is not None:
        return _CATALOG_CACHE["payload"]
    disk = _load_disk_catalog(key)
    if disk is not None:
        _CATALOG_CACHE["key"] = key
        _CATALOG_CACHE["payload"] = disk
        return disk
    payload = build_from_db(db_path, limit=limit, dns_check=dns_check)
    _CATALOG_CACHE["key"] = key
    _CATALOG_CACHE["payload"] = payload
    _save_disk_catalog(key, payload)
    return payload


def warm_catalog_cache(db_path: Path | None = None, *, limit: int = 800) -> None:
    """Pre-build the catalog so the first browser hit is warm."""
    build_from_db_cached(db_path or (ROOT / "state" / "jobs.db"), limit=limit, dns_check=False)


def market_pressure(jobs: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Aggregate seeker pressure from activity logs (sim + live).

    Returns (by_domain, by_company). Untagged jobs roll into `_other`.
    Company keys are lowercased names for the employer drill chart.
    """
    base = Path.home() / ".config" / "job-hunt"
    by_job: dict[str, dict] = {}
    for name in ("sim_activity.jsonl", "activity.jsonl"):
        activity = base / name
        if not activity.exists():
            continue
        for line in activity.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            jid = e.get("job_id")
            if not jid:
                continue
            bucket = by_job.setdefault(jid, {"views": 0, "applies": 0})
            kind = e.get("kind")
            if kind == "view":
                bucket["views"] += 1
            elif kind == "apply":
                bucket["applies"] += 1
    domain_totals: dict[str, dict] = {}
    company_totals: dict[str, dict] = {}
    for job in jobs:
        stats = by_job.get(job["id"])
        if not stats:
            continue
        tags = job.get("domains") or []
        for d in tags or ["_other"]:
            t = domain_totals.setdefault(d, {"views": 0, "applies": 0})
            t["views"] += stats["views"]
            t["applies"] += stats["applies"]
        co = (job.get("company") or "").strip().lower()
        if co:
            ct = company_totals.setdefault(co, {"views": 0, "applies": 0})
            ct["views"] += stats["views"]
            ct["applies"] += stats["applies"]
    return domain_totals, company_totals
