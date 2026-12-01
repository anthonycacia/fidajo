"""Job sources. Each module exposes `fetch(cfg: dict, secrets: dict) -> list[dict]`.

Normalized job dict:
  {source, primary_key, url, company, title, location, jd_text|None,
   posted_at|None, salary_min|None, salary_max|None, salary_currency|None (None = USD)}
Pay is annual base pay in the stated currency; see money.py.
"""
from __future__ import annotations

import html
import re
import time

import requests

from money import FX_TO_USD, MAX_ANNUAL_USD, MIN_ANNUAL_USD, annualize, parse_pay, to_usd
from textutil import fix_text

from http_ua import BROWSER_UA  # noqa: E402

USER_AGENT = BROWSER_UA
_session = requests.Session()
_session.headers.update({
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
})


def http_get(url: str, *, params: dict | None = None, headers: dict | None = None,
             timeout: tuple = (10, 60), polite_delay: float = 1.0) -> requests.Response:
    time.sleep(polite_delay)
    r = _session.get(url, params=params, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r


def html_to_text(s: str | None) -> str:
    """Cheap HTML -> readable text (keeps list items and paragraph breaks)."""
    if not s:
        return ""
    s = html.unescape(s)  # some APIs double-escape their HTML
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"(?i)<(br|/p|/div|/h\d|/li|/ul|/ol|/tr)[^>]*>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", s)
    return fix_text(s).strip()  # repair mojibake/invisible chars some feeds ship with


def pay_fields(*texts: str | None) -> dict:
    """Pay columns from the first text that states a currency-marked range (e.g. structured summary, then JD)."""
    for t in texts:
        lo, hi, cur = parse_pay(t)
        if lo is not None:
            return {"salary_min": lo, "salary_max": hi, "salary_currency": cur}
    return {"salary_min": None, "salary_max": None, "salary_currency": None}


def api_pay(lo: float | None, hi: float | None, currency: str | None, period: str | None,
            *fallback_texts: str | None) -> dict:
    """Pay columns from an API's structured fields (annualised, sanity-checked), else parsed from text.

    Unknown currencies are rejected rather than guessed, since they could not be compared fairly.
    """
    cur = (currency or "").upper()
    lo, hi = annualize(lo or None, period), annualize(hi or None, period)
    lo, hi = lo or hi, hi or lo
    if lo and cur in FX_TO_USD and MIN_ANNUAL_USD <= to_usd(lo, cur) and to_usd(hi, cur) <= MAX_ANNUAL_USD:
        return {"salary_min": lo, "salary_max": hi, "salary_currency": cur}
    return pay_fields(*fallback_texts)
