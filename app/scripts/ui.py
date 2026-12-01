#!/usr/bin/env python3
"""Job-hunt web UI: live filter + one-click triage over state/jobs.db.

Single user, password-protected (session cookie; password = JOBHUNT_UI_PASSWORD in secrets.env).
JSON API + lightweight JS frontend (no build step). Never applies to jobs or contacts employers.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from email.message import EmailMessage
from pathlib import Path

log = logging.getLogger("jobhunt.ui")

import yaml
from flask import Flask, Response, abort, jsonify, make_response, redirect, request, send_file, send_from_directory

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
STATIC = UI_DIR / "static"
SITE_DIR = ROOT / "site"  # VPS hosted marketing pages + mail/check static helpers (no resume PII)
SHARED_DIR = ROOT / "shared"  # board/scoring assets
# Explicit allowlists: nothing else under these directories is ever served.
SHARED_FILES = {"theme.css", "board.css", "board.js", "lib.js", "score.js", "radar.js", "detail.js", "domains.js",
                "geo.js", "values.json", "values-match.js", "bds-targets.json", "mailcheck.js", "market.js",
                "prepare.css", "prepare.js"}
SITE_FILES = {"styles.css", "app.js", "resume.js", "jobs.json", "mail.html", "mail.js", "mail.css", "browse.html",
              "notify.js", "prepare.html", "prepare-boot.js"}
sys.path.insert(0, str(ROOT / "scripts"))

from community import (  # noqa: E402
    DuplicateReport,
    append as append_report,
    append_bds_attempt,
    append_domain as append_domain_report,
    append_mail_evidence,
    flagged_domains,
    hash_ip,
    is_sim_entry,
    list_bds_attempts,
    retract_mail_evidence,
    summaries as report_summaries,
)
from adhoc_prepare import (  # noqa: E402
    DOWNLOADABLE as ADHOC_DOWNLOADABLE,
    EndpointDown as PrepareEndpointDown,
    ValidationError as PrepareValidationError,
    prepare_documents,
    resolve_adhoc_dir,
)
from credentials import load_secrets  # noqa: E402
from demo_catalog import build_from_db_cached, row_to_demo_job, warm_catalog_cache  # noqa: E402
from filters import RuleFilter  # noqa: E402
from money import format_pay, to_usd  # noqa: E402
from prefs_io import load_preferences  # noqa: E402
from report import where, work_mode  # noqa: E402
from store import Store, load_intel, norm  # noqa: E402
from textutil import clean_line  # noqa: E402
from http_ua import BROWSER_UA  # noqa: E402
from trust import company_domain_note, extract_contacts, mail_auth, mail_intel  # noqa: E402

# In-process rate limits for public POSTs (one host, a few workers; fine without Redis).
_RATE_LOCK = threading.Lock()
_RATE: dict[str, list[float]] = defaultdict(list)
_RATE_MAX_KEYS = 4096
_AREA_CACHE: dict[str, str | None] = {}
COOKIE_VID, COOKIE_CSRF = "jh_vid", "jh_csrf"
COOKIE_AUTH = "jobhunt_sess"  # private board session — avoids Basic creds on /shared/ fetches

# Footer defaults shipped in source (no personal legal name). Override on a named host via env.
_DEFAULT_COPYRIGHT = "© 2026 Fidajo. All rights reserved."
_ANON_FOOTER = "© 2026 Fidajo. All rights reserved."


def _anon_branding() -> bool:
    """True when JOBHUNT_ANON_BRANDING is set (share instance without personal branding)."""
    return os.environ.get("JOBHUNT_ANON_BRANDING", "").strip().lower() in {"1", "true", "yes", "on"}


def _public_only() -> bool:
    """VPS / public hosts: serve the product only. Owner board stays on the local machine."""
    return os.environ.get("JOBHUNT_PUBLIC_ONLY", "").strip().lower() in {"1", "true", "yes", "on"}


def _site_copyright() -> str:
    """Footer line for the hosted site. Personal copyright belongs in VPS .env only, not git."""
    if _anon_branding():
        return os.environ.get("JOBHUNT_COPYRIGHT_ANON", "").strip() or _ANON_FOOTER
    return os.environ.get("JOBHUNT_COPYRIGHT", "").strip() or _DEFAULT_COPYRIGHT


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _waitlist_paths() -> list[tuple[str, str, Path]]:
    """(id, label, path) for owner waitlist viewers — share mount is optional/read-only."""
    home = Path.home() / ".config"
    named = os.environ.get("JOBHUNT_WAITLIST_NAMED_LABEL", "named host").strip() or "named host"
    share = os.environ.get("JOBHUNT_WAITLIST_SHARE_LABEL", "share host").strip() or "share host"
    return [
        ("named", named, home / "job-hunt" / "waitlist.jsonl"),
        ("share", share, home / "job-hunt-share" / "waitlist.jsonl"),
    ]


def _load_waitlist_file(path: Path, *, limit: int = 500) -> list[dict]:
    """Newest-first JSONL rows; skip unreadable / missing files."""
    if not path.is_file():
        return []
    rows: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        tried = [t for t in (entry.get("bds_tried") or []) if t in ("off", "prefer")]
        rows.append({
            "email": str(entry.get("email") or "")[:200],
            "note": str(entry.get("note") or "")[:300],
            "at": str(entry.get("at") or "")[:40],
            "source": str(entry.get("source") or "")[:40],
            "voter_id": str(entry.get("voter_id") or "")[:64],
            "bds_tried": tried,
            "sim": is_sim_entry(entry),
        })
        if len(rows) >= limit:
            break
    return rows


def _send_waitlist_notice(entry: dict) -> None:
    """Email the owner via the same Resend/SMTP vars as the portfolio contact form.

    Signup still succeeds if mail is unset or SMTP fails — waitlist.jsonl is canonical.
    Never runs on the anonymous share host (no personal inbox / API key in that container).
    """
    if _anon_branding():
        return
    host = (os.environ.get("EMAIL_HOST") or "").strip()
    password = os.environ.get("EMAIL_HOST_PASSWORD") or ""
    if not host or not password:
        return
    inbox = (os.environ.get("CONTACT_INBOX") or os.environ.get("DEFAULT_FROM_EMAIL") or "").strip()
    from_addr = (os.environ.get("DEFAULT_FROM_EMAIL") or inbox).strip()
    if not inbox or not from_addr:
        return

    note = (entry.get("note") or "").strip() or "(none)"
    source = entry.get("source") or "fidajo-demo"
    email = _header_safe(str(entry.get("email") or ""))
    subject = f"[fidajo] waitlist — {email}"[:200]
    bds = entry.get("bds_tried") or []
    bds_line = ""
    if bds:
        labels = {"off": "turn Avoid off", "prefer": "switch it to Prefer"}
        bds_line = "BDS unlock attempt: " + ", ".join(labels.get(t, t) for t in bds) + "\n"
    body = (
        f"New Fidajo signup\n\n"
        f"Email: {email}\n"
        f"Note: {note}\n"
        f"{bds_line}"
        f"Source: {source}\n"
        f"At: {entry.get('at', '')}\n"
    )
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = inbox
    msg["Reply-To"] = email or from_addr
    msg.set_content(body)

    port = int(os.environ.get("EMAIL_PORT") or "465")
    user = (os.environ.get("EMAIL_HOST_USER") or "").strip()
    use_ssl = _env_bool("EMAIL_USE_SSL", default=True)
    use_tls = _env_bool("EMAIL_USE_TLS", default=False)
    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20) as smtp:
                if user:
                    smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                if use_tls:
                    smtp.starttls(context=ssl.create_default_context())
                if user:
                    smtp.login(user, password)
                smtp.send_message(msg)
    except Exception:
        # Do not fail the public signup UX if Resend/SMTP is briefly down.
        log.exception("waitlist notice email failed")


def _demo_html_response(filename: str) -> Response:
    """Serve a hosted-site HTML file (copyright is applied client-side via /api/public/session)."""
    path = SITE_DIR / filename
    if not path.is_file():
        abort(404)
    body = path.read_text(encoding="utf-8")
    resp = make_response(body)
    resp.mimetype = "text/html; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _session_token(password: str) -> str:
    return hmac.new(b"job-hunt-ui-sess-v1", password.encode(), hashlib.sha256).hexdigest()


def _peer_ip(remote: str, forwarded: str) -> str:
    """Client address for rate limits.

    Caddy appends the real peer to X-Forwarded-For, so a forged prefix is the
    first hop and the last hop is the one to trust. Direct clients cannot set it.
    """
    remote = remote or ""
    if remote in ("127.0.0.1", "::1"):
        parts = [part.strip() for part in (forwarded or "").split(",") if part.strip()]
        if parts:
            return parts[-1][:80]
    return remote


def _client_ip() -> str:
    return _peer_ip(request.remote_addr or "", request.headers.get("X-Forwarded-For") or "")


def _header_safe(value: str) -> str:
    """Drop CR/LF and other controls so a signup cannot add mail headers."""
    return re.sub(r"[\x00-\x1f\x7f]", "", value or "").strip()


def _csrf_ok() -> bool:
    """Same-origin CSRF: cookie must match X-CSRF-Token header."""
    cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
    header_csrf = request.headers.get("X-CSRF-Token") or ""
    return bool(cookie_csrf) and hmac.compare_digest(cookie_csrf, header_csrf)


def _waitlist_answers(raw) -> dict:
    """Keep only Tailor-shaped keys so waitlist JSONL cannot be used as a dump target."""
    if not isinstance(raw, dict):
        return {"values": {"bds": "avoid"}}
    out: dict = {}
    domains = raw.get("domains")
    if isinstance(domains, list):
        out["domains"] = [str(d)[:40] for d in domains[:8] if d is not None]
    for key in ("level", "minPay", "region", "sort"):
        val = raw.get(key)
        if isinstance(val, str):
            out[key] = val[:40]
    if isinstance(raw.get("nearMe"), bool):
        out["nearMe"] = raw["nearMe"]
    values_in = raw.get("values") if isinstance(raw.get("values"), dict) else {}
    values: dict[str, str] = {}
    for key, val in list(values_in.items())[:16]:
        if isinstance(key, str) and val in ("seek", "avoid"):
            values[key[:40]] = val
    values["bds"] = "avoid"
    out["values"] = values
    return out


def _waitlist_geo(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {}
    for key in ("city", "region", "country", "country_code"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()[:80]
    for key in ("lat", "lon"):
        val = raw.get(key)
        if isinstance(val, (int, float)):
            out[key] = float(val)
    return out or None


def _rate_ok(key: str, *, limit: int, window_s: float = 60.0) -> bool:
    now = time.monotonic()
    with _RATE_LOCK:
        if len(_RATE) > _RATE_MAX_KEYS:
            stale = [k for k, hits in _RATE.items() if not hits or now - hits[-1] >= window_s]
            for k in stale:
                del _RATE[k]
            if len(_RATE) > _RATE_MAX_KEYS:
                _RATE.clear()
        bucket = _RATE[key]
        _RATE[key] = bucket = [t for t in bucket if now - t < window_s]
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


def _bds_tried_for(voter_id: str) -> list[str]:
    """Stances this browser already tried to set, newest first, de-duplicated."""
    if not voter_id:
        return []
    tried: list[str] = []
    for row in list_bds_attempts():
        if row.get("voter_id") != voter_id:
            continue
        stance = row.get("tried")
        if stance in ("off", "prefer") and stance not in tried:
            tried.append(stance)
    return tried


def _lookup_geo(ip: str) -> dict | None:
    """City-level geo for Near me (server-side so the browser CSP need not allow third parties)."""
    if not ip or ip in ("127.0.0.1", "::1"):
        return None
    for url in (
        f"https://ipwho.is/{urllib.parse.quote(ip)}",
        f"https://ipapi.co/{urllib.parse.quote(ip)}/json/",
    ):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": BROWSER_UA,
                    "Accept": "application/json",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace")[:4000])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
            continue
        if not isinstance(data, dict) or data.get("error") or data.get("success") is False:
            continue
        city = (data.get("city") or "").strip()
        region = (data.get("region") or data.get("regionName") or "").strip()
        code = (data.get("region_code") or data.get("regionCode") or "").strip()
        if not code and len(region) == 2:
            code = region.upper()
        country = (data.get("country_code") or data.get("country") or "").strip()
        if len(country) > 2 and data.get("country_code"):
            country = str(data.get("country_code")).strip()
        if city or code or region:
            return {
                "city": city or None,
                "region": region or None,
                "code": code or None,
                "country": country[:2].upper() if country else None,
                "via": "server",
            }
    return None


def _coarse_area(ip: str) -> str | None:
    """Best-effort region/country for ops + public aggregate labels. Never returns the IP."""
    if not ip or ip in ("127.0.0.1", "::1"):
        return None
    if ip in _AREA_CACHE:
        return _AREA_CACHE[ip]
    area = None
    try:
        geo = _lookup_geo(ip) or {}
        region = (geo.get("code") or geo.get("region") or "").strip()
        country = (geo.get("country") or "").strip()
        if country and region:
            area = f"{country}-{region}"[:40]
        elif country:
            area = country[:40]
    except Exception:
        area = None
    _AREA_CACHE[ip] = area
    return area


def _merge_reports(*parts: dict | None) -> dict | None:
    merged: dict = {"total": 0, "by_reason": {}, "areas": [], "mail_count": 0, "mail_trust": 0}
    seen_areas: list[str] = []
    for src in parts:
        if not src:
            continue
        merged["total"] += src.get("total", 0)
        merged["mail_count"] += src.get("mail_count", 0)
        merged["mail_trust"] += src.get("mail_trust", 0)
        for k, n in src.get("by_reason", {}).items():
            merged["by_reason"][k] = merged["by_reason"].get(k, 0) + n
        for a in src.get("areas") or []:
            if a and a not in seen_areas:
                seen_areas.append(a)
    merged["areas"] = seen_areas[:5]
    merged["mail_trust"] = max(-15, min(12, merged["mail_trust"]))
    return merged if merged["total"] or merged["mail_count"] else None


OUTPUT = (ROOT / "output").resolve()
DOWNLOADABLE = {"resume.docx", "cover_letter.docx", "resume.md", "cover_letter.md", "job.md", "meta.json"}
# DB values stay stable; the UI labels them Applied / Save for review / Block.
MARKS = {"applied", "interested", "not_interested"}

# Page chrome only: the board itself (filters, table, panels) is rendered by /shared/board.js via static/app.js.
# Local install = one Fidajo at `/`. Hosted .dev sets JOBHUNT_PUBLIC_ONLY=1 for the marketing site.
SHELL = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fidajo</title>
<link rel="stylesheet" href="/shared/theme.css">
<link rel="stylesheet" href="/shared/board.css">
<link rel="stylesheet" href="/static/app.css">
</head><body>
<div class="atmosphere" aria-hidden="true"></div>
<header class="top">
  <a class="brand" href="/">Fidajo</a>
  <nav class="top-nav" aria-label="Primary">
    <a class="nav-link" href="/" aria-current="page">Board</a>
    <a class="nav-link" href="/prepare">Prepare</a>
    <a class="nav-link" href="/mail.html">Email check</a>
  </nav>
  <h1 class="tagline" id="count">Loading…</h1>
</header>
<main><div class="app" id="board"><p class="pane-empty">Loading jobs…</p></div></main>
<div class="toast" id="toast"></div>
<script type="module" src="/static/app.js"></script>
</body></html>
"""


def _is_open_path(path: str, *, public_only: bool) -> bool:
    """Paths that do not require the owner session cookie."""
    if path in ("/login", "/logout", "/shared", "/lib", "/beta", "/demo") or path.startswith(
        ("/shared/", "/lib/", "/login", "/logout", "/beta/", "/demo/")
    ):
        return True
    if public_only:
        # Hosted marketing demo on .dev / share host.
        if path == "/" or path.startswith("/api/public/"):
            return True
        name = path.lstrip("/")
        if name in SITE_FILES or name.split("/", 1)[0] in SITE_FILES:
            return True
    else:
        # Single-user local install: mail helper + board CSRF/APIs.
        if path.startswith("/api/public/"):
            return True
        name = path.lstrip("/")
        if name in {"mail.html", "mail.js", "mail.css"}:
            return True
    return False


def create_app(password: str | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    # Public posts are small JSON. Prepare accepts a job description, still well under this.
    app.config["MAX_CONTENT_LENGTH"] = 512 * 1024
    prefs = load_preferences(ROOT)
    rf = RuleFilter(prefs, [])
    roles = list(prefs["title_targets"]) + ["Other"]
    public_only = _public_only()
    expected_sess = _session_token(password) if (password and not public_only) else ""

    # Prefer session cookie only — never WWW-Authenticate: Basic.
    @app.before_request
    def require_auth():
        # Old dual-mode URL — always fold into the single board at /.
        if request.path in ("/private", "/private/") or request.path.startswith("/private/"):
            return redirect("/", code=308)
        if _is_open_path(request.path, public_only=public_only):
            return None
        if public_only:
            abort(404)
        got = request.cookies.get(COOKIE_AUTH) or ""
        if expected_sess and got and hmac.compare_digest(got, expected_sess):
            return None
        if request.path.startswith("/api/"):
            return jsonify({"error": "auth_required"}), 401
        return redirect("/login")

    if not public_only:
        @app.route("/login", methods=["GET", "POST"])
        def login():
            err = ""
            if request.method == "POST":
                if not _rate_ok(f"login:{_client_ip()}", limit=8, window_s=600):
                    err = "Too many attempts. Try again in a few minutes."
                    pw = ""
                else:
                    pw = request.form.get("password") or ""
                if password and pw and hmac.compare_digest(pw.encode(), password.encode()):
                    resp = redirect("/")
                    secure = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
                    resp.set_cookie(
                        COOKIE_AUTH, expected_sess,
                        max_age=60 * 60 * 24 * 30, httponly=True, samesite="Lax",
                        secure=secure, path="/",
                    )
                    return resp
                if not err:
                    err = "Incorrect password."
            html = f"""<!doctype html><meta charset=utf-8><title>Fidajo login</title>
<style>body{{font-family:system-ui,sans-serif;max-width:22rem;margin:4rem auto;padding:0 1rem}}
input,button{{font:inherit;width:100%;box-sizing:border-box;padding:.6rem;margin:.35rem 0}}
.err{{color:#8a1f1f}}</style>
<h1>Fidajo</h1>
<p>Sign in to your local board.</p>
{"<p class=err>" + err + "</p>" if err else ""}
<form method=post><input type=password name=password placeholder=Password autofocus required>
<button type=submit>Sign in</button></form>"""
            return Response(html, mimetype="text/html")

        @app.get("/logout")
        def logout():
            resp = redirect("/login")
            resp.delete_cookie(COOKIE_AUTH, path="/")
            return resp

    def store() -> Store:
        return Store(str(ROOT / "state" / "jobs.db"))

    def enrich(r, *, with_jd: bool = False) -> dict:
        d = dict(r)
        d["role_group"] = rf.title_group(d.get("title") or "")
        d["where"] = where(d.get("location"), rf.classify_location)
        d["work_mode"] = work_mode(d.get("location"), d.get("jd_text"))
        lo, hi, cur = d.get("salary_min"), d.get("salary_max"), d.get("salary_currency")
        d["salary"] = format_pay(lo, hi, cur) or "–"
        # USD-equivalent (approximate FX) so sorting/filtering works across currencies.
        d["pay_usd_min"], d["pay_usd_max"] = to_usd(lo, cur), to_usd(hi, cur)
        if not with_jd:
            d.pop("jd_text", None)  # list payload stays small (~900 rows)
            d.pop("last_error", None)
            d.pop("fit_rationale", None)
        return d

    # Public-safe inputs for the shared board (topics, place, work mode, values evidence, trust, blurb).
    # Cached per job so the list stays fast.
    shape_cache: dict[int, tuple[tuple[int, int], dict | None]] = {}
    SHAPE_KEYS = ("ck", "domains", "mode", "work_mode", "values", "trust", "blurb", "city", "remote")

    def shape_of(r, intel: dict) -> dict | None:
        about = intel.get(norm(clean_line(r["company"]) or ""))
        stamp = (len(r["jd_text"] or ""), len(about["extract"]) if about else 0)
        hit = shape_cache.get(r["id"])
        if hit and hit[0] == stamp:
            return hit[1]
        item = row_to_demo_job(r, dns_check=False, intel=intel)
        shape = {k: item[k] for k in SHAPE_KEYS} if item else None
        shape_cache[r["id"]] = (stamp, shape)
        return shape

    def job_dir(r) -> Path | None:
        if not r.get("output_dir"):
            return None
        d = Path(r["output_dir"]).resolve()
        return d if d.is_relative_to(OUTPUT) and d.is_dir() else None

    def warm_shapes() -> None:
        """Fill the shape cache in the background so the first page load isn't a ~3s cold start."""
        try:
            db = store().db
            intel = load_intel(db)
            for r in db.execute("SELECT id, company, title, location, url, source, jd_text FROM jobs"):
                shape_of(r, intel)
        except Exception:  # best effort only; requests compute lazily anyway
            pass

    threading.Thread(target=warm_shapes, daemon=True).start()

    @app.get("/")
    def index():
        # Hosted .dev: marketing site. Local install: your one Fidajo board.
        if public_only:
            return _demo_html_response("index.html")
        return Response(SHELL, mimetype="text/html")

    @app.get("/private")
    @app.get("/private/")
    def private_legacy():
        return redirect("/", code=308)

    def _legacy_public_dest(name: str | None = None) -> str:
        if not name or name in ("", "index.html"):
            return "/"
        if name.startswith("api/"):
            return "/api/public/" + name[len("api/"):]
        if name.startswith("lib/"):
            return "/" + name
        return "/" + name

    @app.route("/beta", methods=["GET", "POST", "DELETE"])
    @app.route("/beta/", methods=["GET", "POST", "DELETE"])
    @app.route("/beta/<path:name>", methods=["GET", "POST", "DELETE"])
    @app.route("/demo", methods=["GET", "POST", "DELETE"])
    @app.route("/demo/", methods=["GET", "POST", "DELETE"])
    @app.route("/demo/<path:name>", methods=["GET", "POST", "DELETE"])
    def legacy_public(name: str | None = None):
        dest = _legacy_public_dest(name)
        if request.query_string:
            dest = f"{dest}?{request.query_string.decode()}"
        return redirect(dest, code=308)

    # Public alias for shared assets so the product never depends on /shared/.
    @app.get("/lib/<path:name>")
    def public_lib(name: str):
        if name not in SHARED_FILES:
            abort(404)
        resp = send_from_directory(SHARED_DIR, name)
        resp.headers["Cache-Control"] = "public, max-age=300"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.after_request
    def _security_headers(resp):
        # Never advertise Basic auth on any response (scanners + browsers).
        resp.headers.pop("WWW-Authenticate", None)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        # Share host: don't leak the personal .dev origin via Referer on outbound clicks.
        if _anon_branding():
            resp.headers["Referrer-Policy"] = "no-referrer"
        else:
            resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=()",
        )
        # Self-only assets + inline styles (component style= attrs). Geo/mail APIs stay same-origin.
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'",
        )
        return resp

    @app.get("/api/public/geo")
    def demo_geo():
        """Opt-in Near me lookup — uses the visitor IP server-side (no third-party fetch from the browser)."""
        ip = _client_ip()
        if not _rate_ok(f"geo:{hash_ip(ip)}", limit=20, window_s=60.0):
            return jsonify({"error": "rate_limited"}), 429
        geo = _lookup_geo(ip)
        if not geo:
            return jsonify({"error": "unavailable"}), 503
        return jsonify(geo)

    @app.get("/<name>")
    def public_asset(name: str):
        """Root-level public files (browse.html, app.js, styles.css, …)."""
        if name not in SITE_FILES:
            abort(404)
        if name.endswith(".html"):
            return _demo_html_response(name)
        return send_from_directory(SITE_DIR, name)

    @app.get("/shared/<path:name>")
    def shared_asset(name: str):
        if name not in SHARED_FILES:
            abort(404)
        return send_from_directory(SHARED_DIR, name)

    @app.get("/api/public/session")
    def demo_session():
        """Issue voter + CSRF cookies; footer copyright comes from env (not hardcoded personal name)."""
        vid = request.cookies.get(COOKIE_VID) or secrets.token_urlsafe(18)
        csrf = request.cookies.get(COOKIE_CSRF) or secrets.token_urlsafe(18)
        anon = _anon_branding()
        resp = make_response(jsonify({
            "csrf": csrf,
            "anon": anon,
            "copyright": _site_copyright(),
            "sourceUrl": "" if anon else (os.environ.get("JOBHUNT_SOURCE_URL", "").strip()
                                          or "https://github.com/anthonycacia/fidajo"),
        }))
        secure = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
        for name, val in ((COOKIE_VID, vid), (COOKIE_CSRF, csrf)):
            resp.set_cookie(
                name, val, max_age=60 * 60 * 24 * 180, httponly=True, samesite="Lax",
                secure=secure, path="/",
            )
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/public/jobs")
    def demo_jobs_live():
        """Public catalog from jobs.db when it has real rows, else site/jobs.json snapshot."""
        db_path = ROOT / "state" / "jobs.db"
        snap = SITE_DIR / "jobs.json"
        payload = None
        if db_path.exists():
            payload = build_from_db_cached(db_path, limit=800, dns_check=False)
            # Empty/stub DBs still exist after warm_catalog; prefer shipped snapshot then
            real = [
                j for j in (payload.get("jobs") or [])
                if not str(j.get("id") or "").startswith("probe-")
            ]
            if not real:
                payload = None
        if payload is None:
            try:
                payload = json.loads(snap.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = build_from_db_cached(db_path, limit=800, dns_check=False)
        vid = request.cookies.get(COOKIE_VID) or secrets.token_urlsafe(18)
        csrf = request.cookies.get(COOKIE_CSRF) or secrets.token_urlsafe(18)
        # Shallow copy so cookie fields don't stick in the process cache.
        out = dict(payload)
        out["csrf"] = csrf
        out["flagged_domains"] = flagged_domains()
        # Client must hide Avoid-clashing rows; Show avoided is locked off for the public demo.
        out["policy"] = {"hide_avoided": True, "bds": "avoid"}
        resp = make_response(jsonify(out))
        secure = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
        for name, val in ((COOKIE_VID, vid), (COOKIE_CSRF, csrf)):
            resp.set_cookie(
                name, val, max_age=60 * 60 * 24 * 180, httponly=True, samesite="Lax",
                secure=secure, path="/",
            )
        resp.headers["Cache-Control"] = "private, max-age=120"
        return resp

    @app.post("/api/public/waitlist")
    def demo_waitlist():
        """Public signup — appends JSON lines under ~/.config/job-hunt/waitlist.jsonl."""
        ip = _client_ip()
        if not _rate_ok(f"wait:{ip}", limit=5):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        if not _csrf_ok():
            return jsonify({"ok": False, "error": "csrf"}), 403
        body = request.get_json(silent=True) or {}
        email = _header_safe(body.get("email") or "")
        if not email or "@" not in email or len(email) > 200 or " " in email:
            abort(400)
        voter = (request.cookies.get(COOKIE_VID) or "")[:64]
        entry = {
            "email": email,
            "note": _header_safe(str(body.get("note") or ""))[:300],
            "answers": _waitlist_answers(body.get("answers")),
            "geo": _waitlist_geo(body.get("geo")),
            "at": str(body.get("at") or "")[:40],
            "source": "fidajo-share" if _anon_branding() else "fidajo-demo",
            "voter_id": voter,
            # Stamp now so the owner email and the signup row keep the attempt
            # even if this browser never writes another line.
            "bds_tried": _bds_tried_for(voter),
        }
        line = json.dumps(entry, ensure_ascii=False)
        if len(line) > 4000:
            abort(400)
        dest = Path.home() / ".config" / "job-hunt"
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / "waitlist.jsonl"
        # Append-only; keep the waitlist file owner-private.
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        # Same Resend/SMTP path as the portfolio contact form (optional env).
        _send_waitlist_notice(entry)
        return jsonify({"ok": True})

    @app.post("/api/public/bds-attempt")
    def demo_bds_attempt():
        """Visitor clicked a locked BDS control (Off or Prefer). No message required."""
        ip = _client_ip()
        if not _rate_ok(f"bds:{ip}", limit=12, window_s=3600):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        if not _csrf_ok():
            return jsonify({"ok": False, "error": "csrf"}), 403
        voter = (request.cookies.get(COOKIE_VID) or "")[:64]
        if not voter:
            return jsonify({"ok": False, "error": "no_voter"}), 400
        body = request.get_json(silent=True) or {}
        try:
            entry = append_bds_attempt(
                voter,
                str(body.get("tried") or ""),
                ip_hash=hash_ip(ip),
                area=_coarse_area(ip),
                source="fidajo-share" if _anon_branding() else "fidajo-demo",
            )
        except ValueError:
            abort(400)
        return jsonify({"ok": True, "logged": bool(entry)})

    @app.post("/api/public/activity")
    def demo_activity():
        """Anonymous view/apply pings for the space chart (job id + kind only)."""
        ip = _client_ip()
        if not _rate_ok(f"act:{ip}", limit=60):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
        header_csrf = request.headers.get("X-CSRF-Token") or ""
        if not cookie_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
            return jsonify({"ok": False, "error": "csrf"}), 403
        body = request.get_json(silent=True) or {}
        kind = (body.get("kind") or "").strip()
        job_id = str(body.get("job_id") or "").strip()[:40]
        if kind not in ("view", "apply") or not job_id:
            abort(400)
        dest = Path.home() / ".config" / "job-hunt"
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / "activity.jsonl"
        entry = {"kind": kind, "job_id": job_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source": "fidajo-demo"}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return jsonify({"ok": True})

    @app.post("/api/public/report")
    def demo_report():
        """Public community flag with CSRF, one-vote-per-browser, and IP rate limits."""
        ip = _client_ip()
        if not _rate_ok(f"rep:{ip}", limit=10):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
        header_csrf = request.headers.get("X-CSRF-Token") or ""
        if not cookie_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
            return jsonify({"ok": False, "error": "csrf"}), 403
        voter = request.cookies.get(COOKIE_VID) or ""
        if not voter:
            return jsonify({"ok": False, "error": "no_voter"}), 400
        body = request.get_json(silent=True) or {}
        job_id = str(body.get("job_id") or "")
        if not _rate_ok(f"repjob:{ip}:{job_id}", limit=2, window_s=300):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        try:
            entry = append_report(
                job_id,
                url=body.get("url"),
                reason=str(body.get("reason") or ""),
                source=str(body.get("source") or "fidajo-demo")[:40],
                voter_id=voter,
                ip_hash=hash_ip(ip),
                area=_coarse_area(ip),
            )
        except DuplicateReport:
            return jsonify({"ok": False, "error": "already_reported"}), 409
        except ValueError:
            abort(400)
        return jsonify({"ok": True, "reason": entry["reason"], "area": entry.get("area")})

    @app.post("/api/public/domain-report")
    def demo_domain_report():
        """Community typo-squat domain flag — alerts every visitor when the catalog reloads."""
        ip = _client_ip()
        if not _rate_ok(f"dom:{ip}", limit=8):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
        header_csrf = request.headers.get("X-CSRF-Token") or ""
        if not cookie_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
            return jsonify({"ok": False, "error": "csrf"}), 403
        voter = request.cookies.get(COOKIE_VID) or ""
        if not voter:
            return jsonify({"ok": False, "error": "no_voter"}), 400
        body = request.get_json(silent=True) or {}
        try:
            entry = append_domain_report(
                str(body.get("domain") or ""),
                voter_id=voter,
                expected_company=str(body.get("expected_company") or "")[:120] or None,
                note=str(body.get("note") or "")[:200] or None,
                source=str(body.get("source") or "fidajo-demo")[:40],
                ip_hash=hash_ip(ip),
                area=_coarse_area(ip),
            )
        except DuplicateReport:
            return jsonify({"ok": False, "error": "already_reported"}), 409
        except ValueError:
            return jsonify({"ok": False, "error": "invalid_domain"}), 400
        return jsonify({"ok": True, "domain": entry["domain"], "flagged_domains": flagged_domains()})

    @app.post("/api/public/mail-check")
    def demo_mail_check():
        """DNS-only MX/SPF/DMARC for one domain. Never accepts a message body (PII stays in the browser)."""
        ip = _client_ip()
        if not _rate_ok(f"mail:{ip}", limit=30):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(mail_auth(str(body.get("domain") or "")))
        except ValueError:
            abort(400)

    @app.post("/api/public/mail-intel")
    def demo_mail_intel():
        """Enrich extracted domains/IPs (DNS auth + optional AbuseIPDB). Never accepts a message body."""
        ip = _client_ip()
        if not _rate_ok(f"mailintel:{ip}", limit=20):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        body = request.get_json(silent=True) or {}
        domains = body.get("domains") if isinstance(body.get("domains"), list) else []
        ips = body.get("ips") if isinstance(body.get("ips"), list) else []
        return jsonify(mail_intel(domains, ips))

    @app.post("/api/public/mail-evidence")
    def demo_mail_evidence():
        """Accept only a bounded analysis summary; never receives addresses, headers, or body."""
        ip = _client_ip()
        if not _rate_ok(f"mail-evidence:{ip}", limit=10):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
        header_csrf = request.headers.get("X-CSRF-Token") or ""
        if not cookie_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
            return jsonify({"ok": False, "error": "csrf"}), 403
        voter = request.cookies.get(COOKIE_VID) or ""
        if not voter:
            return jsonify({"ok": False, "error": "no_voter"}), 400
        body = request.get_json(silent=True) or {}
        try:
            job_id = str(body.get("job_id") or "")
            raw_id = job_id[1:] if job_id.startswith("j") else job_id
            if not raw_id.isdigit():
                raise ValueError("mail evidence requires a real job")
            row = store().get(int(raw_id))
            if not row:
                raise ValueError("unknown job")
            domain = str(body.get("domain") or "").strip().lower()
            server_auth = mail_auth(domain)  # also validates domain syntax
            contacts = extract_contacts(row["jd_text"], row["url"])
            domain_match = any(
                domain == d or domain.endswith("." + d) or d.endswith("." + domain)
                for d in contacts.get("domains", [])
            )
            align = company_domain_note(row["company"], domain)
            # Server independently verifies job linkage; client relationship scores are advisory.
            server_relation = 90 if domain_match else 75 if align == "company name aligns with domain" else 0
            if server_relation < 65:
                raise ValueError("sender domain not linked to job")
            weight = int(body.get("weight") or 0)
            security = int(body.get("security") or 0)
            # Positive trust requires server-observed DNS hygiene. Negative evidence remains bounded.
            if weight > 0:
                dns_score = server_auth["score"]
                if dns_score <= 0:
                    raise ValueError("positive evidence lacks server verification")
                weight = min(weight, max(1, min(5, round(dns_score / 3))))
            entry = append_mail_evidence(
                job_id,
                voter_id=voter,
                fingerprint=str(body.get("fingerprint") or ""),
                relation=server_relation,
                security=security,
                weight=weight,
                recommendation=str(body.get("recommendation") or ""),
                ip_hash=hash_ip(ip),
                area=_coarse_area(ip),
            )
        except DuplicateReport:
            return jsonify({"ok": False, "error": "already_counted"}), 409
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "invalid_evidence"}), 400
        return jsonify({"ok": True, "weight": entry["weight"]})

    @app.delete("/api/public/mail-evidence")
    def demo_retract_mail_evidence():
        """Retract evidence previously shared by this browser."""
        ip = _client_ip()
        if not _rate_ok(f"mail-retract:{ip}", limit=10):
            return jsonify({"ok": False, "error": "rate_limited"}), 429
        cookie_csrf = request.cookies.get(COOKIE_CSRF) or ""
        header_csrf = request.headers.get("X-CSRF-Token") or ""
        if not cookie_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
            return jsonify({"ok": False, "error": "csrf"}), 403
        voter = request.cookies.get(COOKIE_VID) or ""
        body = request.get_json(silent=True) or {}
        try:
            retract_mail_evidence(
                str(body.get("job_id") or ""),
                voter_id=voter,
                fingerprint=str(body.get("fingerprint") or ""),
            )
        except ValueError:
            return jsonify({"ok": False, "error": "not_retractable"}), 409
        return jsonify({"ok": True})

    @app.get("/api/jobs")
    def api_jobs():
        db = store().db
        intel = load_intel(db)
        reports = report_summaries()
        rows = []
        for r in db.execute(
            "SELECT id, primary_key, fuzzy_key, source, url, company, title, location, salary_min, salary_max, "
            "salary_currency, "
            "posted_at, first_seen, rule_score, fit_score, status, skip_reason, attempts, output_dir, "
            "processed_at, user_status, user_status_at, viewed_at, jd_text FROM jobs"
        ):
            item = {**enrich(r), "shape": shape_of(r, intel)}
            # Merge demo ("j123") and bare-id tallies so either board's reports count.
            merged = _merge_reports(reports.get(str(r["id"])), reports.get(f"j{r['id']}"))
            item["report_count"] = (merged or {}).get("total", 0)
            item["reports"] = merged
            rows.append(item)
        # Defaults for the board's Tailor card (owner's preferences; served only to the authenticated board).
        profile = {"minPay": prefs["salary"]["target"], "region": "us-northeast", "values": prefs.get("ethics") or {}}
        return jsonify({
            "jobs": rows, "roles": roles, "marks": sorted(MARKS), "profile": profile, "intel": intel,
            "flagged_domains": flagged_domains(),
        })

    @app.get("/api/jobs/<int:job_id>")
    def api_job(job_id: int):
        st = store()
        row = st.get(job_id) or abort(404)
        st.mark_viewed(job_id)
        row = st.get(job_id)
        r = enrich(row, with_jd=True)
        d = job_dir(r)
        meta, docs, files = None, [], []
        if d:
            if (d / "meta.json").exists():
                meta = json.loads((d / "meta.json").read_text())
            for title, name in (("Cover letter", "cover_letter.md"), ("Resume", "resume.md"),
                                ("Job description", "job.md")):
                if (d / name).exists():
                    docs.append({"title": title, "text": (d / name).read_text()})
            files = [n for n in DOWNLOADABLE if (d / n).exists()]
        if not any(x["title"] == "Job description" for x in docs):
            docs.append({"title": "Job description", "text": r.get("jd_text") or "(no description)"})
        r["meta"], r["docs"], r["files"] = meta, docs, files
        return jsonify(r)

    @app.post("/api/jobs/<int:job_id>/mark")
    def api_mark(job_id: int):
        body = request.get_json(silent=True) or {}
        status = body.get("status")
        if status is not None and status not in MARKS:
            abort(400)
        st = store()
        st.get(job_id) or abort(404)
        st.set_user_status(job_id, status)
        row = st.get(job_id)
        return jsonify({"id": job_id, "user_status": row["user_status"], "user_status_at": row["user_status_at"]})

    # Keep form POST for bookmarks / no-JS fallbacks from older links.
    @app.post("/job/<int:job_id>/mark")
    def mark_form(job_id: int):
        s = request.form.get("s") or None
        if s is not None and s not in MARKS:
            abort(400)
        st = store()
        st.get(job_id) or abort(404)
        st.set_user_status(job_id, s)
        return jsonify({"ok": True, "user_status": s})

    @app.get("/job/<int:job_id>/file/<name>")
    def download(job_id: int, name: str):
        if name not in DOWNLOADABLE:
            abort(404)
        row = store().get(job_id) or abort(404)
        d = job_dir(dict(row))
        if not d or not (d / name).exists():
            abort(404)
        return send_file(d / name, as_attachment=name.endswith(".docx"), download_name=f"{d.name}-{name}")

    @app.get("/prepare")
    def prepare_page():
        return send_from_directory(STATIC, "prepare.html")

    @app.get("/waitlist")
    def waitlist_page():
        """Owner-only signup inbox (named + mounted share/.cloud lists)."""
        return send_from_directory(STATIC, "waitlist.html")

    @app.get("/api/waitlist")
    def api_waitlist():
        """JSON for the private Waitlist page — never exposed on the public site.."""
        include_sim = request.args.get("sim", "").strip().lower() in {"1", "true", "yes"}
        lists = []
        for lid, label, path in _waitlist_paths():
            entries = _load_waitlist_file(path)
            if not include_sim:
                entries = [e for e in entries if not e.get("sim")]
            attempts = list_bds_attempts(path.parent / "bds-attempts.jsonl")
            by_voter: dict[str, list[str]] = {}
            attempt_meta: dict[str, dict] = {}
            for row in attempts:
                vid = str(row.get("voter_id") or "")
                stance = row.get("tried")
                if not vid or stance not in ("off", "prefer"):
                    continue
                got = by_voter.setdefault(vid, [])
                if stance not in got:
                    got.append(stance)
                attempt_meta.setdefault(vid, row)
            matched: set[str] = set()
            public_entries = []
            for entry in entries:
                vid = entry.pop("voter_id", "")
                tried = list(entry.get("bds_tried") or [])
                for stance in by_voter.get(vid, []):
                    if stance not in tried:
                        tried.append(stance)
                if tried:
                    entry["bds_tried"] = tried
                    if vid:
                        matched.add(vid)
                else:
                    entry.pop("bds_tried", None)
                public_entries.append(entry)
            # Clicks from browsers that never left an email. Area only — no raw IP.
            bds_only = []
            for vid, tried in by_voter.items():
                if vid in matched:
                    continue
                meta = attempt_meta[vid]
                bds_only.append({
                    "tried": tried,
                    "at": str(meta.get("at") or "")[:40],
                    "area": str(meta.get("area") or "")[:40],
                    "visitor": vid[:8],
                })
                if len(bds_only) >= 50:
                    break
            lists.append({
                "id": lid,
                "label": label,
                "path": str(path),
                "available": path.is_file() or path.parent.is_dir(),
                "count": len(public_entries),
                "entries": public_entries,
                "bds_only": bds_only,
            })
        return jsonify({"ok": True, "lists": lists})

    @app.post("/api/prepare")
    def api_prepare():
        body = request.get_json(silent=True) or {}
        jd = body.get("jd_text") or body.get("jd") or ""
        try:
            result = prepare_documents(
                jd_text=jd,
                title=str(body.get("title") or ""),
                company=str(body.get("company") or ""),
                location=str(body.get("location") or ""),
            )
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        except PrepareEndpointDown as e:
            return jsonify({"ok": False, "error": str(e)}), 503
        except PrepareValidationError as e:
            return jsonify({"ok": False, "error": f"Model output failed validation: {e}"}), 422
        except Exception:
            # Keep stack traces in server logs; visitors get a short message.
            log.exception("adhoc prepare failed")
            return jsonify({"ok": False, "error": "Prepare failed unexpectedly."}), 500
        return jsonify(result)

    @app.get("/api/prepare/<prep_id>/file/<name>")
    def api_prepare_file(prep_id: str, name: str):
        if name not in ADHOC_DOWNLOADABLE:
            abort(404)
        d = resolve_adhoc_dir(prep_id) or abort(404)
        path = d / name
        if not path.is_file():
            abort(404)
        return send_file(path, as_attachment=name.endswith(".docx"), download_name=f"{prep_id}-{name}")

    return app


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    public_only = _public_only()
    password = load_secrets().get("JOBHUNT_UI_PASSWORD") or os.environ.get("JOBHUNT_UI_PASSWORD")
    # Public VPS containers never enable /private; local OpenClaw still needs a password.
    if not public_only and (not password or len(password) < 8):
        print("JOBHUNT_UI_PASSWORD (8+ chars) missing in ~/.config/job-hunt/secrets.env; refusing to start.",
              file=sys.stderr)
        return 3
    # Warm catalog in the background so the first /api/public/jobs hit is not a cold rebuild.
    threading.Thread(
        target=lambda: warm_catalog_cache(ROOT / "state" / "jobs.db", limit=800),
        name="catalog-warm",
        daemon=True,
    ).start()
    from waitress import serve
    mode = "hosted-demo" if public_only else "single-user"
    print(f"Fidajo UI ({mode}) on http://{args.host}:{args.port}/", flush=True)
    serve(
        create_app(None if public_only else password),
        host=args.host,
        port=args.port,
        threads=4,
        max_request_body_size=512 * 1024,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
