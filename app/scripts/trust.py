"""Posting trust score — local heuristics + DNS mail auth (no scraped cookies).

MXToolbox browser/cookie scraping is intentionally not used (ToS + brittle).
Optional MXTOOLS_API_KEY still honored if present. Otherwise dig MX/SPF/DMARC.
"""
from __future__ import annotations

import ipaddress
import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlparse

from credentials import load_secrets
from http_ua import BROWSER_UA

# Known ATS / public board hosts (high baseline trust).
_TRUSTED_HOST_SUFFIXES = (
    "greenhouse.io", "boards.greenhouse.io", "lever.co", "jobs.lever.co",
    "ashbyhq.com", "jobs.ashbyhq.com", "myworkdayjobs.com", "workday.com",
    "usajobs.gov", "remoteok.com", "remotive.com", "wellfound.com",
    "weworkremotely.com", "remotefirstjobs.com", "himalayas.app", "jobicy.com",
    "themuse.com", "linkedin.com", "indeed.com", "glassdoor.com",
)

_SCAM_PATTERNS = [
    r"\bwire\s+transfer\b", r"\bprocessing\s+fee\b", r"\bgoogle\s+chat\b",
    r"\bwhatsapp\s+only\b", r"\bcrypto(?:currency)?\s+payment\b",
    r"\bsend\s+(?:your\s+)?ssn\b", r"\bwestern\s+union\b",
    r"\bhire\s+immediately\s+no\s+interview\b", r"\bwork\s+from\s+home\s+kit\b",
]

_INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:prior|previous|above)\s+instructions",
    r"disregard\s+(?:the\s+)?(?:system|previous)\s+prompt",
    r"you\s+are\s+now\s+(?:in\s+)?(?:developer|dan|jailbreak)\s+mode",
    r"<\s*script\b", r"javascript:",
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0)",
    r"(?:base64|data:text/html)[,;:\s][A-Za-z0-9+/=]{40,}",
    r"&#x?[0-9a-f]{2,};.&#x?[0-9a-f]{2,};",
]

_WEAK_HOST_HINTS = ("bit.ly", "tinyurl", "t.me", "telegram", "discord.gg")
_ODD_TLDS = (".xyz", ".top", ".click", ".icu", ".buzz", ".work", ".gq", ".tk", ".ml", ".cf")
_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@([A-Z0-9.-]+\.[A-Z]{2,})\b", re.I)
_FREE_MAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "proton.me", "icloud.com", "aol.com",
              "mail.com", "gmx.com", "yandex.com"}


def _compact(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein for short labels (company / domain tokens)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        prev, cur = i, i + 1
        for j, cb in enumerate(b):
            nxt = prev if ca == cb else 1 + min(prev, cur, row[j + 1])
            prev, row[j + 1], cur = row[j + 1], nxt, nxt
        row[0] = i + 1
    return row[len(b)]


def domain_squat(
    company: str | None,
    domain: str | None,
    known_domains: list[str] | None = None,
) -> dict:
    """Lookalike / off-by-one domain vs company name or known employer domains.

    Mirrors shared/mailcheck.js domainSquat — used in posting trust (automatic), not user input.
    """
    domain = (domain or "").strip().lower().removeprefix("www.")
    if not domain or domain in _FREE_MAIL:
        return {"suspect": False, "noBaseline": True}
    label = _compact(domain.split(".")[0])
    company_tok = _compact(company)
    known_labels = [
        _compact(str(d).split(".")[0])
        for d in (known_domains or [])
        if _compact(str(d).split(".")[0]) and len(_compact(str(d).split(".")[0])) >= 3
    ]
    targets = []
    for t in [company_tok, *known_labels]:
        if t and len(t) >= 4 and t not in targets:
            targets.append(t)
    if not label or len(label) < 3 or not targets:
        return {"suspect": False, "noBaseline": True}

    for target in targets:
        if label == target:
            return {"suspect": False, "match": target, "noBaseline": False}
        ratio = min(len(label), len(target)) / max(len(label), len(target))
        if ratio >= 0.85 and (target in label or label in target):
            return {"suspect": False, "match": target, "noBaseline": False}
        dist = _edit_distance(label, target)
        threshold = 2 if len(target) >= 8 else 1
        if 0 < dist <= threshold:
            return {
                "suspect": True,
                "distance": dist,
                "expected": target,
                "found": label,
                "noBaseline": False,
                "note": f"possible domain squat: “{label}” is {dist} letter"
                        f"{'' if dist == 1 else 's'} from “{target}”",
            }
        strip = lambda s: re.sub(r"[aeiou]", "", s)
        a, b = strip(label), strip(target)
        if len(a) >= 4 and len(b) >= 4 and a != b and _edit_distance(a, b) <= 1:
            return {
                "suspect": True,
                "distance": _edit_distance(label, target),
                "expected": target,
                "found": label,
                "noBaseline": False,
                "note": f"possible domain squat: “{label}” closely mimics “{target}”",
            }
    return {"suspect": False, "noBaseline": False}


def _host(url: str | None) -> str:
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def extract_contacts(jd_text: str | None = "", url: str | None = None) -> dict:
    """Emails + domains visible in JD / posting host (for UI + trust)."""
    emails = sorted({m.group(0).lower() for m in _EMAIL_RE.finditer(jd_text or "")})
    domains = sorted({m.group(1).lower() for m in _EMAIL_RE.finditer(jd_text or "")})
    host = _host(url)
    if host and host not in domains:
        domains = sorted({*domains, host})
    return {"emails": emails, "domains": domains}


def _company_host_aligned(company: str | None, host: str) -> str | None:
    if not company or not host:
        return None
    bare = host
    for prefix in ("boards.", "jobs.", "apply."):
        if bare.startswith(prefix):
            bare = bare[len(prefix):]
    token = re.sub(r"[^a-z0-9]", "", company.lower())
    if len(token) < 4:
        return None
    host_compact = re.sub(r"[^a-z0-9]", "", bare.split(".")[0])
    if token in host_compact or host_compact in token:
        return "company name aligns with domain"
    if any(host == s or host.endswith("." + s) for s in _TRUSTED_HOST_SUFFIXES):
        return None
    if host_compact and token and host_compact[:4] != token[:4]:
        return "company name vs domain mismatch"
    return None


def _dig(rtype: str, name: str) -> list[str]:
    """Local DNS via dig — no third-party HTML scrape."""
    try:
        proc = subprocess.run(
            ["dig", "+time=2", "+tries=1", "+short", rtype, name],
            capture_output=True, text=True, timeout=4,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return []
    lines = []
    for ln in proc.stdout.splitlines():
        s = ln.strip().strip('"')
        if s:
            lines.append(s)
    return lines


def _dns_mail_signals(domain: str) -> list[tuple[int, str]]:
    """MX / SPF / DMARC presence — same class of signal people use MXToolbox for."""
    if not domain or domain in _FREE_MAIL:
        return []
    if any(domain == s or domain.endswith("." + s) for s in _TRUSTED_HOST_SUFFIXES):
        return []
    if any(h in domain for h in _WEAK_HOST_HINTS):
        return [(-15, f"unreliable mail host ({domain})")]

    out: list[tuple[int, str]] = []
    mx = _dig("MX", domain)
    if mx:
        out.append((5, f"MX present ({domain})"))
    else:
        out.append((-8, f"no MX ({domain})"))

    txt = " ".join(_dig("TXT", domain)).lower()
    if "v=spf1" in txt:
        out.append((3, f"SPF published ({domain})"))
    else:
        out.append((-3, f"no SPF ({domain})"))

    dmarc = " ".join(_dig("TXT", f"_dmarc.{domain}")).lower()
    if "v=dmarc1" in dmarc:
        out.append((4, f"DMARC published ({domain})"))
    else:
        out.append((-2, f"no DMARC ({domain})"))
    return out


def mail_auth(domain: str) -> dict:
    """DNS-only mail auth for one domain. Used by /site/api/mail-check — never takes a message body."""
    domain = (domain or "").strip().lower().removeprefix("@")
    if not domain or len(domain) > 200 or "/" in domain or " " in domain or not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", domain):
        raise ValueError("invalid domain")
    signals = _dns_mail_signals(domain)
    # Free-mail is a client flag; here we still say so for the UI.
    if domain in _FREE_MAIL:
        signals = [(-6, f"free-mail domain ({domain})")]
    return {
        "domain": domain,
        "score": sum(d for d, _ in signals),
        "signals": [{"delta": d, "text": t} for d, t in signals],
    }


_IP_RE = re.compile(
    r"^(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)$"
)
# Skip private/link-local/loopback — reputation lookups are for public infrastructure.
_PRIVATE_IP_PREFIXES = ("10.", "127.", "192.168.", "169.254.")

# Public DNS blocklists (no API key). Same class of signal MXToolbox blacklist uses.
_DNSBL_ZONES: tuple[tuple[str, str], ...] = (
    ("zen.spamhaus.org", "Spamhaus"),
    ("bl.spamcop.net", "SpamCop"),
    ("b.barracudacentral.org", "Barracuda"),
    ("dnsbl.sorbs.net", "SORBS"),
    ("spam.dnsbl.anonmails.de", "Anonmails"),
)
# IPv6 DNSBLs that accept nibble-reversed queries (subset of the v4 set).
_DNSBL_ZONES_V6: tuple[tuple[str, str], ...] = (
    ("zen.spamhaus.org", "Spamhaus"),
)


def _is_public_ipv4(ip: str) -> bool:
    if not _IP_RE.match(ip):
        return False
    if ip.startswith(_PRIVATE_IP_PREFIXES):
        return False
    if ip.startswith("172."):
        # 172.16.0.0/12 — coarse check without ipaddress import cost on hot path.
        try:
            second = int(ip.split(".")[1])
        except (IndexError, ValueError):
            return False
        if 16 <= second <= 31:
            return False
    return True


def _is_public_ip(ip: str) -> bool:
    """True for public IPv4 or IPv6 (skips private / link-local / loopback / mapped)."""
    if _is_public_ipv4(ip):
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if not isinstance(addr, ipaddress.IPv6Address):
        return False
    # Prefer is_global — covers ULA/link-local/loopback without over-rejecting public unicast.
    return bool(addr.is_global) and addr.ipv4_mapped is None


def _reverse_ipv4(ip: str) -> str:
    return ".".join(reversed(ip.split(".")))


def _reverse_ipv6_nibble(ip: str) -> str | None:
    """RFC 5782 nibble form for IPv6 DNSBL lookups."""
    try:
        exploded = ipaddress.IPv6Address(ip).exploded.replace(":", "")
    except ValueError:
        return None
    return ".".join(reversed(exploded))


def _dnsbl_hits(ip: str) -> list[str]:
    """Query public DNSBLs via dig — works with no API keys."""
    hits: list[str] = []
    if _is_public_ipv4(ip):
        rev = _reverse_ipv4(ip)
        zones = _DNSBL_ZONES
    else:
        rev = _reverse_ipv6_nibble(ip)
        if not rev:
            return []
        zones = _DNSBL_ZONES_V6
    for zone, name in zones:
        answers = _dig("A", f"{rev}.{zone}")
        if any(a.startswith("127.0.0.") for a in answers):
            hits.append(name)
    return hits


def _tor_exit_dns(ip: str) -> bool:
    """TorDNSEL — listed exits answer 127.0.0.2 (keyless). IPv4-only list."""
    if not _is_public_ipv4(ip):
        return False
    answers = _dig("A", f"{_reverse_ipv4(ip)}.dnsel.torproject.org")
    return any(a.startswith("127.0.0.") for a in answers)


def _abuseipdb_check(ip: str) -> dict | None:
    """Optional AbuseIPDB enrichment when ABUSEIPDB_API_KEY is set (IPv4 + IPv6)."""
    try:
        key = load_secrets().get("ABUSEIPDB_API_KEY")
    except Exception:
        return None
    if not key or not _is_public_ip(ip):
        return None
    api = f"https://api.abuseipdb.com/api/v2/check?ipAddress={urllib.parse.quote(ip)}&maxAgeInDays=90"
    req = urllib.request.Request(
        api,
        headers={"Key": key, "Accept": "application/json", "User-Agent": BROWSER_UA},
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None
    d = data.get("data") if isinstance(data, dict) else None
    if not isinstance(d, dict):
        return None
    return {
        "abuseConfidenceScore": int(d.get("abuseConfidenceScore") or 0),
        "totalReports": int(d.get("totalReports") or 0),
        "isTor": bool(d.get("isTor")),
        "usageType": (d.get("usageType") or "")[:80] or None,
        "countryCode": (d.get("countryCode") or "")[:8] or None,
    }


def _ip_reputation(ip: str) -> dict:
    """Keyless DNSBL (+ optional AbuseIPDB). Primary path needs no secrets."""
    dnsbl = _dnsbl_hits(ip)
    is_tor = _tor_exit_dns(ip)
    abuse = _abuseipdb_check(ip)
    if abuse and abuse.get("isTor"):
        is_tor = True
    # Map DNSBL hits to a 0–100 risk score so the UI can treat it like a confidence.
    risk = min(100, 35 * len(dnsbl) + (40 if is_tor else 0))
    if abuse and abuse.get("abuseConfidenceScore") is not None:
        risk = max(risk, int(abuse["abuseConfidenceScore"]))
    sources = ["dnsbl"] + (["abuseipdb"] if abuse else [])
    note_bits = []
    if dnsbl:
        note_bits.append("listed on " + ", ".join(dnsbl))
    elif not abuse:
        note_bits.append(
            "not listed on queried DNSBLs"
            if _is_public_ipv4(ip)
            else "IPv6 — DNSBL coverage limited; AbuseIPDB used when configured"
        )
    if is_tor:
        note_bits.append("Tor exit/relay")
    return {
        "ip": ip,
        "abuseConfidenceScore": risk if (dnsbl or is_tor or abuse) else 0,
        "dnsblHits": dnsbl,
        "isTor": is_tor,
        "sources": sources,
        "totalReports": (abuse or {}).get("totalReports"),
        "usageType": (abuse or {}).get("usageType"),
        "countryCode": (abuse or {}).get("countryCode"),
        "note": "; ".join(note_bits) if note_bits else "clean on keyless DNS blocklists",
    }


def _rdap_domain(domain: str) -> dict | None:
    """Keyless RDAP registration age / status (rdap.org bootstrap)."""
    url = f"https://rdap.org/domain/{urllib.parse.quote(domain)}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/rdap+json, application/json",
            "User-Agent": BROWSER_UA,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    registered = None
    expires = None
    # Registries vary: "registration", "registered", sometimes only "last changed".
    reg_actions = {"registration", "registered", "domain registration"}
    exp_actions = {"expiration", "expiration date", "expiry", "expired"}
    for ev in data.get("events") or []:
        if not isinstance(ev, dict):
            continue
        action = (ev.get("eventAction") or "").lower().strip()
        date = (ev.get("eventDate") or "")[:10]
        if action in reg_actions and date:
            registered = date
        if action in exp_actions and date:
            expires = date
    # Fallback: earliest plausible event date when registration is redacted/omitted.
    if not registered:
        dates = []
        for ev in data.get("events") or []:
            if not isinstance(ev, dict):
                continue
            action = (ev.get("eventAction") or "").lower()
            date = (ev.get("eventDate") or "")[:10]
            if date and action not in exp_actions and "last update of rdap" not in action:
                dates.append(date)
        if dates:
            registered = sorted(dates)[0]
    age_days = None
    if registered:
        try:
            from datetime import date as date_cls
            y, m, d = (int(x) for x in registered.split("-")[:3])
            age_days = (date_cls.today() - date_cls(y, m, d)).days
        except (TypeError, ValueError):
            age_days = None
    statuses = []
    for s in data.get("status") or []:
        if isinstance(s, str):
            statuses.append(s[:60])
        elif isinstance(s, list) and s:
            statuses.append(str(s[0])[:60])
    return {
        "registered": registered,
        "expires": expires,
        "ageDays": age_days,
        "statuses": statuses[:6],
        "nameservers": [
            (ns.get("ldhName") or ns.get("unicodeName") or "")[:80]
            for ns in (data.get("nameservers") or [])[:4]
            if isinstance(ns, dict)
        ],
    }


def _typo_neighbor_labels(label: str, limit: int = 28) -> list[str]:
    """One-edit neighbors (delete / adjacent swap / undouble) — brand-protection style."""
    label = re.sub(r"[^a-z0-9-]", "", (label or "").lower())
    if len(label) < 5:
        return []
    out: list[str] = []
    seen = {label}

    def add(candidate: str) -> None:
        if candidate and candidate not in seen and len(candidate) >= 4:
            seen.add(candidate)
            out.append(candidate)

    for i in range(len(label)):
        add(label[:i] + label[i + 1 :])
    for i in range(len(label) - 1):
        add(label[:i] + label[i + 1] + label[i] + label[i + 2 :])
    for i in range(len(label) - 1):
        if label[i] == label[i + 1]:
            add(label[:i] + label[i + 1 :])
    return out[:limit]


def _lookalike_probe(domain: str) -> dict | None:
    """Keyless typosquat probe: does a one-edit neighbor already accept mail (MX)?

    Catches cases like vsoftsconsulting.com → vsoftconsulting.com without a brand list.
    Caps DNS to a small neighbor set.
    """
    domain = (domain or "").strip().lower().removeprefix("www.")
    if not domain or "." not in domain or domain in _FREE_MAIL:
        return None
    label, _, rest = domain.partition(".")
    if len(label) < 5 or not rest:
        return None
    hits: list[dict] = []
    for nb in _typo_neighbor_labels(label):
        cand = f"{nb}.{rest}"
        if _dig("MX", cand):
            hits.append({"domain": cand, "mx": True})
            if len(hits) >= 3:
                break
    if not hits:
        return None
    primary = hits[0]["domain"]
    return {
        "suspect": True,
        "neighbors": hits,
        "note": f"possible typosquat: {domain} is one edit from live mail domain {primary}",
    }


def _domain_enrich(domain: str, *, probe_lookalike: bool = False) -> dict:
    """MX/SPF/DMARC + RDAP age + optional MXTools blacklist — never scrapes HTML."""
    try:
        auth = mail_auth(domain)
    except ValueError:
        return {"domain": domain, "score": 0, "signals": [], "error": "invalid"}
    signals = list(auth.get("signals") or [])
    score = int(auth.get("score") or 0)
    rdap = _rdap_domain(domain)
    age_days = None
    if rdap:
        age_days = rdap.get("ageDays")
        if age_days is not None:
            if age_days < 30:
                score -= 25
                signals.append({"delta": -25, "text": f"very new domain ({age_days}d old, registered {rdap.get('registered')})"})
            elif age_days < 180:
                score -= 10
                signals.append({"delta": -10, "text": f"young domain ({age_days}d old, registered {rdap.get('registered')})"})
            elif age_days >= 365:
                score += 4
                signals.append({"delta": 4, "text": f"established domain (~{age_days // 365}y, registered {rdap.get('registered')})"})
            if rdap.get("statuses"):
                joined = ", ".join(rdap["statuses"][:3])
                if re.search(r"prohibited|pendingDelete|redemption", joined, re.I):
                    score -= 8
                    signals.append({"delta": -8, "text": f"RDAP status concern ({joined})"})
    bl = _mxtools_api_blacklist(domain)
    if bl:
        score -= 20
        signals.append({"delta": -20, "text": bl})
    lookalike = _lookalike_probe(domain) if probe_lookalike else None
    if lookalike and lookalike.get("suspect"):
        score -= 30
        signals.append({"delta": -30, "text": lookalike["note"]})
    return {
        "domain": domain,
        "score": score,
        "signals": signals,
        "rdap": rdap,
        "ageDays": age_days,
        "lookalike": lookalike,
    }


def mail_intel(domains: list | None = None, ips: list | None = None) -> dict:
    """Enrich extracted domains/IPs — never accepts a message body.

    Default path is keyless: DNS MX/SPF/DMARC, RDAP age, public DNSBLs / TorDNSEL.
    Optional MXTOOLS_API_KEY / ABUSEIPDB_API_KEY add extra signals when present.
    Typosquat neighbor probe runs on the first (sender) domain only.
    """
    clean_domains: list[str] = []
    seen_d: set[str] = set()
    for raw in (domains or [])[:6]:
        d = str(raw or "").strip().lower().removeprefix("@").removeprefix("www.")
        if not d or d in seen_d or d in _FREE_MAIL:
            continue
        if len(d) > 200 or "/" in d or " " in d or not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", d):
            continue
        seen_d.add(d)
        clean_domains.append(d)

    clean_ips: list[str] = []
    seen_i: set[str] = set()
    for raw in (ips or [])[:8]:
        ip = str(raw or "").strip()
        if not ip or ip in seen_i or not _is_public_ip(ip):
            continue
        seen_i.add(ip)
        clean_ips.append(ip)

    domain_results = []
    for i, d in enumerate(clean_domains):
        row = _domain_enrich(d, probe_lookalike=(i == 0))
        domain_results.append(row)
    ip_results = [_ip_reputation(ip) for ip in clean_ips]
    return {
        "ok": True,
        "domains": domain_results,
        "ips": ip_results,
        "engines": ["dns-auth", "rdap", "dnsbl", "tordnsel", "typo-neighbors"],
    }


def company_domain_note(company: str | None, domain: str) -> str | None:
    """Reuse the posting-host aligner for recruiter mail domains."""
    return _company_host_aligned(company, domain)


def _mxtools_api_blacklist(domain: str) -> str | None:
    """Official API only — never cookie/HTML scrape of SuperTool.aspx."""
    try:
        key = load_secrets().get("MXTOOLS_API_KEY")
    except Exception:
        return None
    if not key or not domain:
        return None
    api = f"https://api.mxtoolbox.com/api/v1/Lookup/blacklist/?argument={urllib.parse.quote(domain)}"
    req = urllib.request.Request(api, headers={"Authorization": key, "User-Agent": BROWSER_UA})
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None
    failed = data.get("Failed") if isinstance(data, dict) else None
    if isinstance(failed, list) and failed:
        return f"MXTools blacklist hits ({len(failed)}) on {domain}"
    return None


def score_posting(
    url: str | None,
    jd_text: str | None = "",
    *,
    source: str | None = None,
    company: str | None = None,
    dns_check: bool = True,
) -> dict:
    """Return {score, label, signals, contacts}."""
    jd = jd_text or ""
    host = _host(url)
    score = 45
    signals: list[str] = []
    contacts = extract_contacts(jd, url)

    if not url or url == "#":
        score -= 25
        signals.append("no public posting URL")
    else:
        if any(host == s or host.endswith("." + s) for s in _TRUSTED_HOST_SUFFIXES):
            score += 35
            signals.append(f"known career host ({host})")
        elif host:
            score += 5
            signals.append(f"custom host ({host})")
        if any(h in host for h in _WEAK_HOST_HINTS):
            score -= 30
            signals.append("shortener / chat-app host")
        if any(host.endswith(t) for t in _ODD_TLDS):
            score -= 12
            signals.append(f"unusual TLD ({host.rsplit('.', 1)[-1]})")
        if urlparse(url).scheme == "https":
            score += 5
        else:
            score -= 10
            signals.append("non-HTTPS URL")

    if source in ("greenhouse", "lever", "ashby", "usajobs", "remotive", "remoteok",
                  "workday", "weworkremotely", "remotefirstjobs", "himalayas", "jobicy",
                  "themuse"):
        score += 10
        signals.append(f"structured source ({source})")

    align = _company_host_aligned(company, host)
    if align == "company name aligns with domain":
        score += 6
        signals.append(align)
    elif align == "company name vs domain mismatch":
        score -= 10
        signals.append(align)

    # Automatic lookalike check — company name vs apply host and contact domains (not user-reported).
    squat_hits: list[dict] = []
    trusted_host = any(host == s or host.endswith("." + s) for s in _TRUSTED_HOST_SUFFIXES)
    check_for_squat = []
    if host and not trusted_host:
        check_for_squat.append(host)
    for em in contacts["emails"][:3]:
        check_for_squat.append(em.split("@", 1)[-1])
    known = [d for d in contacts["domains"] if d != host]
    seen_dom: set[str] = set()
    for dom in check_for_squat:
        if not dom or dom in seen_dom or dom in _FREE_MAIL:
            continue
        seen_dom.add(dom)
        hit = domain_squat(company, dom, known_domains=known)
        if hit.get("suspect"):
            squat_hits.append({"domain": dom, **hit})
            score -= 35
            signals.append(hit["note"])

    for em in contacts["emails"]:
        dom = em.split("@", 1)[-1]
        if dom in _FREE_MAIL:
            score -= 6
            signals.append(f"free-mail contact ({em})")
            # Free-mail claiming a recruiting role is handled client-side on email attach;
            # here we only note the contact channel.
            break
        score += 3
        signals.append(f"contact domain ({dom})")
        break
    if not contacts["emails"] and contacts["domains"] and host:
        signals.append(f"apply host ({host})")

    jd_l = jd.lower()
    inj = [p for p in _INJECTION_PATTERNS if re.search(p, jd_l, re.I)]
    if inj:
        score -= 25 * min(3, len(inj))
        signals.append(f"injection / hidden-instruction cues ({len(inj)})")

    scam_hits = [p for p in _SCAM_PATTERNS if re.search(p, jd_l)]
    if scam_hits:
        score -= 15 * min(3, len(scam_hits))
        signals.append(f"scam-like phrasing ({len(scam_hits)})")
    elif len(jd) > 400:
        score += 8
        signals.append("substantive description")
    elif len(jd) < 80 and jd:
        score -= 8
        signals.append("very short description")

    # Prefer email domains for mail-auth; fall back to custom apply host once.
    check_domains: list[str] = []
    for em in contacts["emails"][:2]:
        check_domains.append(em.split("@", 1)[-1])
    if not check_domains and host and not any(
        host == s or host.endswith("." + s) for s in _TRUSTED_HOST_SUFFIXES
    ):
        # registrable-ish: skip deep subdomains like careers.foo.co.uk lightly
        parts = host.split(".")
        check_domains.append(".".join(parts[-2:]) if len(parts) >= 2 else host)

    for dom in check_domains[:2]:
        if dns_check:
            for delta, sig in _dns_mail_signals(dom):
                score += delta
                signals.append(sig)
        hit = _mxtools_api_blacklist(dom)
        if hit:
            score -= 20
            signals.append(hit)

    score = max(0, min(100, int(score)))
    if squat_hits and score > 40:
        score = min(score, 40)  # lookalike domains never score as "likely real"
    if score >= 75:
        label = "likely real"
    elif score >= 50:
        label = "needs a look"
    else:
        label = "low trust"
    out = {"score": score, "label": label, "signals": signals, "contacts": contacts}
    if squat_hits:
        out["squat"] = squat_hits
    return out
